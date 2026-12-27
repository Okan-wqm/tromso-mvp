"""One broker user name, one side (MON-4): a gateway's credential never takes the ingest service's own name, nor a
connection a gateway's, by the page, past it, or when a deleted one comes back (sensors 0023); a clash from before is
kept and said by the migration, and `sensor_broker_sync` writes no file while a credential has a connection's name or
one of the operations' own lines."""
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase
from farm.models import Site
from sensors import credentials
from sensors.models import Connection, Credential

from . import SensorsCase, make_connection
from .test_pages import PagesCase, url

RULE = 'trg_sensors_broker_user_once'


class OnePageTests(PagesCase):
    def test_a_credential_with_the_ingests_name_is_refused_in_words(self):
        for name in ('ingest', 'Ingest'):                       # one name whatever its case, as between two credentials
            answer = self.client.post(url('credential', 'create'), {'username': name, 'is_enabled': 'on'})
            self.assertContains(answer, 'The ingest service signs in to the broker with this name')
        self.assertFalse(Credential.objects.exists())

    def test_a_connection_with_a_gateways_name_is_refused_in_words(self):
        Credential.objects.create(username='gateway-1')
        answer = self.client.post(url('connection', 'edit', self.connection.pk),
                                  self.posted('connection', self.connection, username='gateway-1'))
        self.assertContains(answer, 'A gateway signs in to the broker with this name')
        self.connection.refresh_from_db()
        self.assertEqual(self.connection.username, 'ingest')


class OneDatabaseTests(SensorsCase):
    def test_the_database_refuses_it_on_either_side(self):
        self.refused(RULE, lambda: Credential.objects.create(username='INGEST'))
        gateway = Credential.objects.create(username='gateway-1')
        self.refused(RULE, lambda: Credential.objects.filter(pk=gateway.pk).update(username='ingest'))
        self.refused(RULE, lambda: Connection.objects.filter(pk=self.connection.pk).update(username='gateway-1'))

    def test_a_deleted_one_does_not_come_back_onto_a_name_taken_since(self):
        gateway = Credential.objects.create(username='gateway-1')
        Credential.objects.filter(pk=gateway.pk).update(is_deleted=True)
        Connection.objects.filter(pk=self.connection.pk).update(username='gateway-1')
        self.refused(RULE, lambda: Credential.all_objects.filter(pk=gateway.pk).update(is_deleted=False))

    def test_two_connections_may_share_a_sign_in_and_names_stay_free_otherwise(self):
        make_connection('Second broker')                                  # the case's own user name, `ingest`
        self.assertEqual(Connection.objects.filter(username='ingest').count(), 2)
        for name in ('second', 'third'):
            Connection.objects.create(name=name, host='h', client_id=name)     # no user name: nothing to share
        Credential.objects.create(username='gateway-1')


class OneCommandTests(SensorsCase):
    def sync(self, *extra):
        folder = Path(tempfile.mkdtemp())
        call_command('sensor_broker_sync', '--passwd', str(folder / 'passwd'), '--acl', str(folder / 'acl'), *extra,
                     stdout=StringIO())
        return folder

    def test_a_credential_with_a_name_of_the_operations_own_lines_stops_the_files_and_is_named(self):
        Credential.objects.create(username='watchdog', password_hash=credentials.hash_secret('s1'))
        extra = Path(tempfile.mkdtemp()) / 'ops'
        extra.write_text(f'ingest:{credentials.hash_secret("a")}\nwatchdog:{credentials.hash_secret("b")}\n')
        with self.assertRaisesMessage(CommandError, 'credential "watchdog"'):
            self.sync('--extra', str(extra))
        Credential.objects.update(is_enabled=False)                       # it is written nowhere: no clash
        self.assertEqual((self.sync('--extra', str(extra)) / 'passwd').read_text().count('watchdog:'), 1)

    def test_a_clash_from_before_the_rule_stops_the_files_and_is_named(self):
        with connection.cursor() as cursor:
            cursor.execute(f'ALTER TABLE sensors_credential DISABLE TRIGGER {RULE}')
        Credential.objects.create(username='ingest', password_hash=credentials.hash_secret('s1'))
        with self.assertRaisesMessage(CommandError, 'credential "ingest"'):
            self.sync()


class ClashSaidByTheMigrationTests(MigrationTestCase):
    """sensors 0023 on rows: a clash already there is named and kept, and the rows of both sides stay as they were."""

    def test_a_clash_already_there_is_kept_and_said(self):
        executor = MigrationExecutor(connection)
        executor.migrate([('sensors', '0022_kept_loss_acks')])
        Site.objects.create(name='Bergen', code='BG')
        make_connection()
        for name in ('ingest', 'gateway-1'):
            Credential.objects.create(username=name, password_hash=credentials.hash_secret(name))
        before = (list(Credential.objects.values()), list(Connection.objects.values()))
        executor = MigrationExecutor(connection)
        said = StringIO()
        with redirect_stdout(said):
            executor.migrate(executor.loader.graph.leaf_nodes())
        self.assertIn('The sensor credential "ingest" has the user name of the connection "Hall broker"', said.getvalue())
        self.assertNotIn('gateway-1', said.getvalue())
        self.assertEqual((list(Credential.objects.values()), list(Connection.objects.values())), before)
        Credential.objects.filter(username='ingest').update(is_enabled=False)      # anything but the name goes on
        Credential.objects.filter(username='ingest').update(username='gateway-2')
        with self.assertRaisesMessage(Exception, 'already in use'):
            Credential.objects.filter(username='gateway-1').update(username='ingest')
