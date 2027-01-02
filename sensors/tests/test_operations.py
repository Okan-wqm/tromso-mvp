"""Running the sensors: the broker's passwd and acl files written from the rows (manage.py sensor_broker_sync), the ingest
role made able to sign in from a secret file (manage.py sensors_ingest_role), the dead letters page (the payload shown
escaped, as text and hex; a person resolves one, logged), the old dead letters pruned (manage.py sensors_housekeeping),
those refused as too old kept, and the overview's tiles from the runtime tables (the ingest alive or not, devices online,
channels stale, dead letters of the last day), each for the right that may read it."""
import hashlib
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from uuid import UUID

import psycopg
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from farm.tests.helpers import role

from sensors import credentials
from sensors.models import ChannelState, Credential, DeadLetter, Device, DeviceListening, DeviceState, IngestStatus

from . import SensorsCase, make_connection, make_device


class BrokerSyncTests(SensorsCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.gateway = Credential.objects.create(username='gateway-1', password_hash=credentials.hash_secret('s1'))
        Device.objects.filter(pk=self.device.pk).update(credential=self.gateway)
        Credential.objects.create(username='disabled', password_hash=credentials.hash_secret('s2'), is_enabled=False)
        Credential.objects.create(username='never-had-a-secret')

    def run_sync(self, *extra):
        out = StringIO()
        call_command('sensor_broker_sync', '--passwd', str(self.folder / 'passwd'), '--acl', str(self.folder / 'acl'),
                     *extra, stdout=out)
        return out.getvalue()

    def test_an_extra_file_that_is_not_there_is_named_in_a_line_and_nothing_is_written(self):
        with self.assertRaisesMessage(CommandError, '/nowhere/extra cannot be read (No such file or directory): nothing was done.'):
            self.run_sync('--extra', '/nowhere/extra')
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_files_hold_the_enabled_credentials_and_each_devices_topic(self):
        self.run_sync()
        passwd = (self.folder / 'passwd').read_text()
        self.assertEqual(passwd.splitlines(), [f'gateway-1:{self.gateway.password_hash}'])
        acl = (self.folder / 'acl').read_text()
        self.assertIn('user ingest\ntopic read farm/hall/probe-1\n', acl)
        self.assertIn('user gateway-1\ntopic write farm/hall/probe-1\n', acl)
        self.assertNotIn('disabled', acl + passwd)

    def test_an_inactive_or_deleted_device_loses_its_topic(self):
        self.device.soft_delete(self.user)
        self.run_sync()
        self.assertNotIn('farm/hall/probe-1', (self.folder / 'acl').read_text())

    def test_the_ops_lines_are_kept_first_and_checked(self):
        extra = self.folder / 'ops'
        extra.write_text(f'ingest:{credentials.hash_secret("ingest-secret")}\n')
        self.run_sync('--extra', str(extra))
        self.assertTrue((self.folder / 'passwd').read_text().startswith('ingest:$7$'))
        extra.write_text('not a passwd line\n')
        with self.assertRaises(CommandError):
            self.run_sync('--extra', str(extra))

    def test_check_says_whether_the_files_are_current(self):
        self.run_sync()
        self.run_sync('--check')
        Credential.objects.create(username='gateway-2', password_hash=credentials.hash_secret('s3'))
        with self.assertRaises(CommandError):
            self.run_sync('--check')


class IngestRoleTests(TransactionTestCase):
    """On a role of its own, so the shared `sensors_ingest` of the cluster is never touched by a test."""
    serialized_rollback = True

    def setUp(self):
        # a role is the server's, not the database's: each parallel worker's its own, as its database is (run 52438105294)
        self.ROLE = f'probe_{connection.settings_dict["NAME"]}'[-63:].lower()
        with connection.cursor() as cursor:
            cursor.execute(f'DROP ROLE IF EXISTS {self.ROLE}')
            cursor.execute(f'CREATE ROLE {self.ROLE} NOLOGIN')
        self.addCleanup(self.drop)

    def drop(self):
        with connection.cursor() as cursor:
            cursor.execute(f'DROP ROLE IF EXISTS {self.ROLE}')

    def can_login(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT rolcanlogin FROM pg_roles WHERE rolname = %s', [self.ROLE])
            return cursor.fetchone()[0]

    def test_the_role_signs_in_with_the_files_password_and_is_closed_again(self):
        secret = Path(tempfile.mkdtemp()) / 'pw'
        secret.write_text("it's a s3cret; DROP TABLE x\n")
        call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', str(secret), stdout=StringIO())
        self.assertTrue(self.can_login())
        params = connection.get_connection_params()
        with psycopg.connect(dbname=params['dbname'], host=params['host'], port=params['port'], user=self.ROLE,
                             password="it's a s3cret; DROP TABLE x") as signed_in:
            self.assertEqual(signed_in.execute('SELECT current_user').fetchone()[0], self.ROLE)
        call_command('sensors_ingest_role', '--role', self.ROLE, '--disable', stdout=StringIO())
        self.assertFalse(self.can_login())

    def test_the_password_never_reaches_the_server_as_text(self):
        """The data-layering audit, L-15: the statement carries libpq's SCRAM-SHA-256 verifier of the password, never the
        password, so a server that logs DDL logs no secret."""
        from unittest import mock
        secret = Path(tempfile.mkdtemp()) / 'pw'
        secret.write_text('plain-s3cret-never-logged\n')
        sent = []
        real = psycopg.Connection.execute

        def seen(conn, statement, *args, **kwargs):
            sent.append(statement.as_string(conn) if hasattr(statement, 'as_string') else str(statement))
            return real(conn, statement, *args, **kwargs)
        with mock.patch.object(psycopg.Connection, 'execute', seen):
            call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', str(secret), stdout=StringIO())
        alter = [text for text in sent if 'ALTER ROLE' in text]
        self.assertEqual(len(alter), 1)
        self.assertNotIn('plain-s3cret-never-logged', alter[0])
        self.assertIn('SCRAM-SHA-256$', alter[0])
        self.assertTrue(self.can_login())

    def test_a_privileged_role_is_never_opened(self):
        """--role names the role to open; a superuser, a role that may create roles or databases, or one that owns
        tables is refused (L-15): the command opens a least-privilege service role, never the database's owner. Tried on
        probe roles of the test's own (never the connection's role: were the refusal ever gone, the command would give
        that role a new password and cut the run's own connections)."""
        secret = Path(tempfile.mkdtemp()) / 'pw'
        secret.write_text('x\n')
        for grant in ('SUPERUSER', 'CREATEDB', 'CREATEROLE'):
            with self.subTest(grant=grant):
                with connection.cursor() as cursor:
                    cursor.execute(f'ALTER ROLE {self.ROLE} NOLOGIN {grant}')
                with self.assertRaisesMessage(CommandError, 'least-privilege'):
                    call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', str(secret),
                                 stdout=StringIO())
                self.assertFalse(self.can_login())
                with connection.cursor() as cursor:
                    cursor.execute(f'ALTER ROLE {self.ROLE} NO{grant}')

    def test_a_role_that_may_not_change_roles_is_told_before_anything_and_where_a_farm_does_it(self):
        secret = Path(tempfile.mkdtemp()) / 'pw'
        secret.write_text('x\n')
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE {self.ROLE}')
            try:
                with self.assertRaisesMessage(CommandError, f'{self.ROLE} may not change roles: nothing was done. On a farm'):
                    call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', str(secret), stdout=StringIO())
            finally:
                cursor.execute('RESET ROLE')
        self.assertFalse(self.can_login())

    def test_a_password_file_that_is_not_there_is_named(self):
        with self.assertRaisesMessage(CommandError, '/nowhere/pw cannot be read (No such file or directory)'):
            call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', '/nowhere/pw', stdout=StringIO())

    def test_an_empty_password_file_is_refused(self):
        secret = Path(tempfile.mkdtemp()) / 'pw'
        secret.write_text('\n')
        with self.assertRaises(CommandError):
            call_command('sensors_ingest_role', '--role', self.ROLE, '--password-file', str(secret), stdout=StringIO())
        self.assertFalse(self.can_login())


class DeadLetterTests(SensorsCase):
    def setUp(self):
        self.keeper = get_user_model().objects.create_user('keeper', 'keeper@example.com', 'x')
        self.keeper.groups.add(role('Dead letters', 'view_deadletter', 'change_deadletter'))
        self.client.force_login(self.keeper)
        now = timezone.now()
        self.letter = DeadLetter.objects.create(
            connection_id=self.connection.pk, topic='farm/x', reason='not_json', payload_sha256='a' * 64,
            payload=b'<script>alert(1)</script>\xff', payload_len=27, first_at=now, last_at=now, count=3)

    def test_the_page_shows_the_payload_escaped_as_text_and_hex(self):
        page = self.client.get(reverse('sensors:dead_letters'))
        self.assertNotContains(page, '<script>alert(1)</script>')
        self.assertContains(page, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertContains(page, '3c736372697074')
        self.assertContains(page, 'Not JSON')

    def test_the_reason_filter(self):
        self.assertNotContains(self.client.get(reverse('sensors:dead_letters'), {'reason': 'bad_time'}), 'farm/x')

    def test_a_whole_message_kept_as_too_old_is_cut_in_the_list_and_downloaded_whole(self):
        """The review of 2026-11-29, G7: a too_old letter keeps its whole message (up to 64 KiB, its readings); the list
        shows its first 4096 bytes (a page of a hundred stays small) and links its download, the bytes as stored."""
        now = timezone.now()
        whole = bytes(range(256)) * 256                                    # 65,536 bytes
        letter = DeadLetter.objects.create(
            connection_id=self.connection.pk, topic='farm/old', reason='too_old',
            payload_sha256=hashlib.sha256(whole).hexdigest(), payload=whole, payload_len=len(whole), first_at=now,
            last_at=now)
        download = reverse('sensors:dead_letter_payload', args=[letter.pk])
        for next_ui in (False, True):
            with self.subTest(next_ui=next_ui):
                page = self.client.get(reverse('sensors:dead_letters'), {'ui': 'next'} if next_ui else {})
                self.assertContains(page, download)
                self.assertContains(page, 'the first 4096 shown')
                self.assertContains(page, whole[:4096].hex())
                self.assertNotContains(page, whole[:4097].hex())
                self.assertLess(len(page.content), 200_000)
                self.assertContains(page, 'the whole message is kept for ever, on a row of its own' if next_ui else
                                    'never one refused as too old')
                self.assertContains(page, 'All but the ones refused as too old are deleted 90 days after they last came.')
        got = self.client.get(download)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(b''.join(got.streaming_content) if got.streaming else got.content, whole)
        self.assertEqual((got['Content-Type'], got['X-Content-Type-Options']), ('application/octet-stream', 'nosniff'))
        self.assertEqual(got['Content-Disposition'], f'attachment; filename="dead-letter-{letter.pk}.bin"')
        short = reverse('sensors:dead_letter_payload', args=[self.letter.pk])
        self.assertEqual(self.client.get(short).content, b'<script>alert(1)</script>\xff')
        self.assertNotContains(self.client.get(reverse('sensors:dead_letters')), short)      # nothing cut: no link

    def test_the_list_fetches_only_the_bytes_it_shows(self):
        """REVIEW-impl-4 I6: a page of a hundred too-old letters would fetch up to 6.4 MB if each came whole; the list
        asks the database for the first 4096 bytes and the stored length only."""
        from django.test.utils import CaptureQueriesContext
        whole = bytes(range(256)) * 256
        now = timezone.now()
        DeadLetter.objects.create(
            connection_id=self.connection.pk, topic='farm/old', reason='too_old',
            payload_sha256=hashlib.sha256(whole).hexdigest(), payload=whole, payload_len=len(whole), first_at=now,
            last_at=now)
        with CaptureQueriesContext(connection) as seen:
            self.assertContains(self.client.get(reverse('sensors:dead_letters')), whole[:4096].hex())
        listed = [query['sql'] for query in seen.captured_queries
                  if 'FROM "sensors_dead_letter"' in query['sql'] and 'COUNT(' not in query['sql'].upper()]
        self.assertTrue(listed)
        for sql in listed:
            rest = sql.replace('SUBSTRING("sensors_dead_letter"."payload", 1, 4096)', '').replace(
                'LENGTH("sensors_dead_letter"."payload")', '')
            self.assertNotIn('"payload"', rest, sql)

    def test_the_whole_message_needs_the_right_to_read_dead_letters(self):
        stranger = get_user_model().objects.create_user('stranger', 'stranger@example.com', 'x')
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse('sensors:dead_letter_payload', args=[self.letter.pk])).status_code, 403)

    def test_a_person_resolves_one_and_it_is_logged(self):
        response = self.client.post(reverse('sensors:dead_letter_resolve', args=[self.letter.pk]))
        self.assertEqual(response.status_code, 302)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.resolved_by, self.keeper)
        self.assertIsNotNone(self.letter.resolved_at)
        self.assertTrue(AuditLog.objects.filter(entity_id=str(self.letter.pk), action='update').exists())

    def test_reading_without_the_right_to_resolve(self):
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Reader', 'view_deadletter'))
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse('sensors:dead_letters')).status_code, 200)
        self.assertEqual(self.client.post(reverse('sensors:dead_letter_resolve', args=[self.letter.pk])).status_code, 403)

    def test_housekeeping_prunes_the_old_ones_only(self):
        old = timezone.now() - timedelta(days=91)
        DeadLetter.objects.create(connection_id=self.connection.pk, topic='farm/y', reason='bad_time',
                                  payload_sha256='b' * 64, payload=b'x', payload_len=1, first_at=old, last_at=old)
        call_command('sensors_housekeeping', stdout=StringIO())
        self.assertEqual(list(DeadLetter.objects.values_list('topic', flat=True)), ['farm/x'])

    def test_housekeeping_removes_the_message_listened_for_a_day_after(self):
        now = timezone.now()
        for hours in (1, 23, 25):
            until = now - timedelta(hours=hours)
            DeviceListening.objects.create(device_id=UUID(int=hours), until=until, payload=b'{}', payload_len=2,
                                           received_at=until - timedelta(minutes=1))
        call_command('sensors_housekeeping', stdout=StringIO())
        self.assertEqual(sorted(row.device_id.int for row in DeviceListening.objects.all()), [1, 23])

    def test_housekeeping_keeps_every_message_refused_as_too_old_whatever_its_age(self):
        """A `too_old` dead letter holds a real reading (older than the late limit): sensor data is never deleted by age
        (the sensor-tiers consensus, B.6), resolved or not. Every other reason past 90 days goes, as before."""
        ancient = timezone.now() - timedelta(days=3650)
        for topic, reason, resolved in (('farm/old', 'too_old', None), ('farm/old-done', 'too_old', ancient),
                                        ('farm/value', 'bad_value', None), ('farm/route', 'no_route', ancient)):
            DeadLetter.objects.create(connection_id=self.connection.pk, topic=topic, reason=reason,
                                      payload_sha256=hashlib.sha256(topic.encode()).hexdigest(), payload=b'{}',
                                      payload_len=2, first_at=ancient, last_at=ancient, resolved_at=resolved)
        out = StringIO()
        call_command('sensors_housekeeping', stdout=out)
        self.assertEqual(sorted(DeadLetter.objects.values_list('topic', flat=True)),
                         ['farm/old', 'farm/old-done', 'farm/x'])
        self.assertIn('2 dead letters older than 90 days deleted', out.getvalue())


class OverviewTests(SensorsCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(self.admin)

    def tiles(self):
        page = self.client.get(reverse('sensors:home'))
        return {str(tile['label']): tile for tile in page.context['state_tiles']}

    def test_an_ingest_without_a_heartbeat_is_said_to_be_down(self):
        self.assertEqual(self.tiles()['Sensor service']['text'], 'Not heard yet')
        IngestStatus.objects.create(connection_id=self.connection.pk, heartbeat_at=timezone.now(), connected=True)
        self.assertEqual(self.tiles()['Sensor service']['text'], 'Alive')
        IngestStatus.objects.filter(pk=self.connection.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self.tiles()['Sensor service']['text'], 'Down')

    def test_devices_online_channels_stale_and_dead_letters(self):
        now = timezone.now()
        make_device(self.connection, self.format, self.site, code='PROBE-2')
        DeviceState.objects.create(device_id=self.device.pk, last_message_at=now)
        ChannelState.objects.create(channel_no=self.channel.channel_no, last_value=1, last_value_ts=now - timedelta(hours=1),
                                    last_good_at=now - timedelta(hours=1))
        DeadLetter.objects.create(connection_id=self.connection.pk, topic='farm/x', reason='not_json',
                                  payload_sha256='c' * 64, payload=b'x', payload_len=1, first_at=now, last_at=now)
        tiles = self.tiles()
        self.assertEqual(tiles['Devices online']['count'], '1 / 2')
        self.assertEqual(tiles['Channels without a fresh value']['count'], 1)
        self.assertEqual(tiles['Dead letters, last 24 hours']['count'], 1)

    def test_a_person_without_rights_sees_no_state(self):
        self.client.force_login(get_user_model().objects.create_user('nobody', 'n@example.com', 'x'))
        self.assertEqual(self.client.get(reverse('sensors:home')).context['state_tiles'], [])


class BrokerAuthDirTests(SensorsCase):
    setUp = BrokerSyncTests.setUp

    def test_without_paths_the_files_go_to_the_configured_folder(self):
        with self.settings(SENSORS_BROKER_AUTH_DIR=str(self.folder / 'auth')):
            call_command('sensor_broker_sync', stdout=StringIO())
        self.assertTrue((self.folder / 'auth' / 'passwd').read_text().startswith('gateway-1:$7$'))
        self.assertIn('topic write farm/hall/probe-1', (self.folder / 'auth' / 'acl').read_text())


class IngestCounterTests(SensorsCase):
    def test_the_overview_shows_what_the_ingest_dropped_and_what_the_database_refused(self):
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        IngestStatus.objects.create(connection_id=self.connection.pk, heartbeat_at=timezone.now(), connected=True,
                                    qos0_dropped=3, poison_total=2)
        tiles = {str(tile['label']): tile for tile in self.client.get(reverse('sensors:home')).context['state_tiles']}
        self.assertEqual(tiles['Messages lost when too many came at once']['count'], 3)
        self.assertEqual(tiles['Messages the database refused']['count'], 2)

    def test_every_status_row_carries_the_one_ingest_wide_figure_read_once(self):
        # REVIEW-followups-2 F2-5: the ingest writes the same totals on every connection's row; two connections showed
        # them twice
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        other = make_connection(name='Broker 2')
        for connection_id in (self.connection.pk, other.pk):
            IngestStatus.objects.create(connection_id=connection_id, heartbeat_at=timezone.now(), connected=True,
                                        qos0_dropped=3, poison_total=2, kept_lost=4)
        tiles = {str(tile['label']): tile for tile in self.client.get(reverse('sensors:home')).context['state_tiles']}
        self.assertEqual((tiles['Messages lost when too many came at once']['count'],
                          tiles['Messages the database refused']['count'],
                          tiles['Messages lost before they were stored']['count']), (3, 2, 4))


    def test_the_writer_gets_zero_counters_by_default(self):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO sensors_ingest_status (connection_id, heartbeat_at) VALUES (%s, now())',
                           [self.connection.pk])
        status = IngestStatus.objects.get()
        self.assertEqual((status.qos0_dropped, status.poison_total), (0, 0))

class KeptLossAckTests(SensorsCase):
    """REVIEW-followups-2 F2-1: the messages lost while only the ingest held them are acknowledged by a person (who, which
    total, when: sensors.KeptLossAck, logged), on the page the overview's tile leads to or with manage.py
    ack_kept_loss; the heartbeat fails, and the tile is critical, while the ingest's total is above the last
    acknowledged one. Never cleared by time or by a restart. Acknowledging needs Connections: Edit."""

    LABEL = 'Messages lost before they were stored'

    def setUp(self):
        super().setUp()
        self.status = IngestStatus.objects.create(connection_id=self.connection.pk, heartbeat_at=timezone.now(),
                                                  connected=True, kept_lost=4, kept_lost_at=timezone.now())
        self.admin = get_user_model().objects.create_user('admin', 'admin@example.com', 'x')
        self.admin.groups.add(role('Sensors admin', 'view_connection', 'change_connection'))
        self.viewer = get_user_model().objects.create_user('viewer', 'viewer@example.com', 'x')
        self.viewer.groups.add(role('Sensors viewer', 'view_connection'))

    def tile(self, user):
        from sensors import pages
        self.client.force_login(user)
        tiles = {str(tile['label']): tile for tile in self.client.get(reverse('sensors:home')).context['state_tiles']}
        return pages.state_tile(tiles[self.LABEL], timezone.now())

    def test_a_loss_not_acknowledged_is_critical_whatever_its_age_and_leads_to_the_page_that_acknowledges_it(self):
        self.status.kept_lost_at = timezone.now() - timedelta(days=30)
        self.status.save()
        tile = self.tile(self.admin)
        self.assertEqual((tile['figure'], tile['status'], tile['href']), ('4', 'critical', reverse('sensors:kept_loss')))
        page = self.client.get(reverse('sensors:kept_loss'))
        self.assertContains(page, 'name="total" value="4"')
        self.assertContains(page, reverse('sensors:kept_loss_ack'))
        self.client.force_login(self.viewer)
        page = self.client.get(reverse('sensors:kept_loss'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, reverse('sensors:kept_loss_ack'))     # no button without Connections: Edit

    def test_the_page_acknowledges_the_total_seen_logged_and_the_tile_is_quiet_until_the_next_loss(self):
        from sensors.models import KeptLossAck
        self.client.force_login(self.admin)
        answer = self.client.post(reverse('sensors:kept_loss_ack'), {'total': '4'})
        self.assertRedirects(answer, reverse('sensors:kept_loss'), fetch_redirect_response=False)
        ack = KeptLossAck.objects.get()
        self.assertEqual((ack.total, ack.acknowledged_by), (4, self.admin))
        logged = AuditLog.objects.get(entity_id=str(ack.pk), user=self.admin)
        self.assertEqual(logged.changes['Through'], [None, 'the Sensors page'])      # REVIEW-followups-3 F3-6
        self.assertIsNone(self.tile(self.admin)['status'])
        self.status.kept_lost = 6
        self.status.save()
        self.assertEqual(self.tile(self.admin)['status'], 'critical')    # a growth past it: critical again

    def test_a_total_not_seen_or_already_acknowledged_is_refused_and_a_viewer_may_not(self):
        from sensors.models import KeptLossAck
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse('sensors:kept_loss_ack'), {'total': '4'}).status_code, 403)
        self.client.force_login(self.admin)
        for total in ('5', '0', 'x'):                  # more than the ingest lost, nothing, nonsense
            with self.subTest(total=total):
                self.client.post(reverse('sensors:kept_loss_ack'), {'total': total})
                self.assertFalse(KeptLossAck.objects.exists())
        self.client.post(reverse('sensors:kept_loss_ack'), {'total': '4'})
        self.client.post(reverse('sensors:kept_loss_ack'), {'total': '4'})        # again: nothing new
        self.assertEqual(KeptLossAck.objects.count(), 1)

    def test_the_command_acknowledges_the_total_now_by_a_named_person(self):
        from sensors.models import KeptLossAck
        out = StringIO()
        call_command('ack_kept_loss', '--by', 'admin', stdout=out)
        ack = KeptLossAck.objects.get()
        self.assertEqual((ack.total, ack.acknowledged_by), (4, self.admin))
        self.assertIn('Acknowledged 4 messages lost', out.getvalue())
        self.assertEqual(AuditLog.objects.get(entity_id=str(ack.pk)).changes['Through'],
                         [None, 'manage.py ack_kept_loss'])        # REVIEW-followups-3 F3-6: not a click on the page
        with self.assertRaisesMessage(CommandError, 'nothing new to acknowledge'):
            call_command('ack_kept_loss', '--by', 'admin', stdout=StringIO())
        self.status.kept_lost = 5
        self.status.save()
        with self.assertRaisesMessage(CommandError, 'Connections: Edit'):
            call_command('ack_kept_loss', '--by', 'viewer', stdout=StringIO())
        with self.assertRaisesMessage(CommandError, 'nobody'):
            call_command('ack_kept_loss', '--by', 'nobody', stdout=StringIO())

    def test_the_page_in_the_new_look_is_drawn_as_plates(self):
        # REVIEW-followups-3 F3-5: no new classic page; the figures and the one button as plates
        self.client.force_login(self.admin)
        page = self.client.get(reverse('sensors:kept_loss'), {'ui': 'next'})
        self.assertContains(page, 'class="ui-plates"')
        self.assertContains(page, 'name="total" value="4"')
        self.assertContains(page, 'class="ui-btn" data-variant="primary"')
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(reverse('sensors:kept_loss'), {'ui': 'next'}),
                               reverse('sensors:kept_loss_ack'))
