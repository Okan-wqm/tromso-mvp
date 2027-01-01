"""The contract with the ingest service (sensors/CONTRACT.md): the configuration view and its columns, the contract row,
the quality flags, the epoch a configuration change moves (and the notification it sends), the dead-letter and runtime
tables and the role the service signs in with. Any change here is a change of the contract and fails these tests."""
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone as tz
from pathlib import Path

import psycopg
from django.conf import settings
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from sensors import quality
from sensors.models import (Calibration, Channel, ChannelState, Contract, DeadLetter, Device, DeviceListening, DeviceState,
                            IngestStatus, QualityFlag)
from sensors.models.runtime import LATE_LIMIT_DAYS, MAX_MESSAGE, MAX_PAYLOAD

from . import SensorsCase, make_channel, make_connection, make_device, make_format, one, rows

VIEW_COLUMNS = [
    'connection_id', 'host', 'port', 'use_tls', 'username', 'secret_file', 'client_id', 'keepalive_s',
    'device_id', 'device_code', 'topic', 'expected_interval_s',
    'encoding', 'shape', 'time_path', 'time_unit', 'seq_path', 'items_path', 'name_key', 'value_key',
    'channel_no', 'channel_code', 'quantity', 'value_path', 'item_name', 'reduction', 'deadband', 'heartbeat_s',
    'range_min', 'range_max', 'channel_state', 'valid_from', 'valid_to', 'a', 'b', 'is_simulated', 'listen_until',
]
RUNTIME_TABLES = ('sensors_channel_state', 'sensors_device_state', 'sensors_ingest_status', 'sensors_dead_letter')
CONFIG_TABLES = ('sensors_connection', 'sensors_payload_format', 'sensors_device', 'sensors_channel',
                 'sensors_calibration')
LISTENING = 'sensors_device_listening'         # Django writes until when, the ingest the message
ROLE = 'sensors_ingest'
INGEST = Path(settings.BASE_DIR) / 'sensors-ingest'
# The files of sensors-ingest/ that make a channel in SQL of their own (the fixture of its tests, the seeds of its
# bench, multi-source and end-to-end runs): the scan below must have read them, or it has gone blind.
CHANNEL_FIXTURES = {'tests/common/mod.rs', 'bench/seed.sql', 'bench/multisource_setup.py', 'e2e/seed.sql'}
INSERT = re.compile(r'INSERT\s+INTO\s+(\w+)\s*\(([^()]*)\)', re.IGNORECASE)
# A statement written over several lines of a Rust string (a backslash ends the line) or as Python strings side by
# side is one statement.
CONTINUED = re.compile(r'''\\\r?\n\s*|["']\s*\r?\n\s*["']''')


def ingest_inserts():
    """[(file, table, columns)] of every `INSERT INTO table (columns)` in the ingest's sources, tests, seeds, scripts
    and notes (not its build output)."""
    found = []
    for folder, folders, names in os.walk(INGEST):
        folders[:] = sorted(name for name in folders if name != 'target' and not name.startswith('.'))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix not in ('.rs', '.sql', '.py', '.sh', '.md'):
                continue
            text = path.read_text(encoding='utf-8')
            if path.suffix in ('.rs', '.py'):
                text = CONTINUED.sub('', text)
            for table, columns in INSERT.findall(text):
                found.append((path.relative_to(INGEST).as_posix(), table.lower(),
                              [column.strip().strip('\\"') for column in columns.split(',')]))
    return found


def view(channel_no=None):
    sql = 'SELECT * FROM sensors_ingest_config'
    with connection.cursor() as cursor:
        if channel_no is None:
            cursor.execute(sql + ' ORDER BY channel_no, valid_from NULLS FIRST')
        else:
            cursor.execute(sql + ' WHERE channel_no = %s ORDER BY valid_from NULLS FIRST', [channel_no])
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


class ViewTests(SensorsCase):
    def test_the_columns_are_the_contract(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT * FROM sensors_ingest_config LIMIT 0')
            self.assertEqual([column.name for column in cursor.description], VIEW_COLUMNS)

    def test_an_uncalibrated_channel_has_one_epoch_from_the_beginning_with_its_unit_conversion(self):
        Channel.objects.filter(pk=self.channel.pk).update(unit_factor=0.1, unit_offset=-2)
        [row] = view(self.channel.channel_no)
        self.assertIsNone(row['valid_from'])                  # from the beginning
        self.assertIsNone(row['valid_to'])
        self.assertAlmostEqual(row['a'], 0.1)
        self.assertAlmostEqual(row['b'], -2)
        self.assertEqual((row['device_id'], row['connection_id'], row['topic'], row['time_unit']),
                         (self.device.pk, self.connection.pk, 'farm/hall/probe-1', 'epoch_ms'))

    def test_calibration_epochs_compose_with_the_unit_conversion_the_first_covering_the_time_before_it(self):
        Channel.objects.filter(pk=self.channel.pk).update(unit_factor=2, unit_offset=1)
        first, second = datetime(2026, 10, 1, tzinfo=tz.utc), datetime(2026, 11, 1, tzinfo=tz.utc)
        Calibration.objects.create(channel=self.channel, valid_from=second, gain=0.5, offset=3)
        Calibration.objects.create(channel=self.channel, valid_from=first, gain=1.1, offset=-0.2)
        rows_ = view(self.channel.channel_no)
        self.assertEqual(len(rows_), 2)
        early, late = rows_
        self.assertEqual((early['valid_from'], early['valid_to']), (None, second))
        self.assertEqual((late['valid_from'], late['valid_to']), (second, None))
        # value = unit_factor * (gain * raw + offset) + unit_offset
        self.assertAlmostEqual(early['a'], 2 * 1.1)
        self.assertAlmostEqual(early['b'], 2 * -0.2 + 1)
        self.assertAlmostEqual(late['a'], 2 * 0.5)
        self.assertAlmostEqual(late['b'], 2 * 3 + 1)

    def test_only_live_active_configuration_reaches_the_service(self):
        maintenance = make_channel(self.device, 'ph', state='maintenance')
        retired = make_channel(self.device, 'salinity_ppt', state='retired')
        deleted = make_channel(self.device, 'tgp_pct')
        deleted.soft_delete(self.user)
        self.assertEqual({row['channel_no'] for row in view()}, {self.channel.channel_no, maintenance.channel_no})
        self.assertEqual(view(maintenance.channel_no)[0]['channel_state'], 'maintenance')
        self.assertFalse(view(retired.channel_no))
        Device.objects.filter(pk=self.device.pk).update(is_active=False)
        self.assertEqual(view(), [])
        Device.objects.filter(pk=self.device.pk).update(is_active=True)
        self.connection.is_active = False
        self.connection.save()
        self.assertEqual(view(), [])
        self.connection.is_active = True
        self.connection.save()
        self.device.soft_delete(self.user)
        self.assertEqual(view(), [])

    def test_a_simulated_device_is_said_so_to_the_ingest(self):
        self.assertEqual({row['is_simulated'] for row in view()}, {False})
        Device.objects.filter(pk=self.device.pk).update(is_simulated=True)
        self.assertEqual({row['is_simulated'] for row in view()}, {True})

    def test_until_when_somebody_listens_to_a_device_reaches_the_ingest(self):
        make_channel(self.device, 'ph')
        other = make_device(self.connection, self.format, self.site, code='PROBE-2')
        make_channel(other)
        until = timezone.now()
        DeviceListening.objects.create(device_id=self.device.pk, until=until)
        self.assertEqual([(row['device_id'], row['listen_until']) for row in view()],
                         [(self.device.pk, until), (self.device.pk, until), (other.pk, None)])

    def test_no_credential_reaches_the_view(self):
        self.assertFalse({'password_hash', 'credential_id', 'credential'} & set(VIEW_COLUMNS))


class ContractRowTests(TestCase):
    def test_one_row_with_the_version_and_the_defaults(self):
        contract = Contract.objects.get()
        self.assertEqual((contract.pk, contract.schema_version, contract.future_skew_s, contract.late_limit_days),
                         (1, 4, 60, 60))       # 4: the newest message while somebody listens (sensors 0031)

    def test_no_retention_is_promised_and_the_late_limit_stays_inside_the_refresh_window(self):
        # Nothing deletes readings by age (sensors 0017): the contract has no retention. The late limit is the owner's 60
        # days (sensors 0020), held from 1 to 73: a day inside the rollups' 75-day refresh window (L + 1 < W).
        self.assertNotIn('retention_days', [field.name for field in Contract._meta.get_fields()])
        self.assertNotIn('retention_days', [column.name for column in connection.introspection.get_table_description(
            connection.cursor(), 'sensors_contract')])
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            Contract.objects.update(late_limit_days=74)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Contract.objects.update(late_limit_days=0)
        Contract.objects.update(late_limit_days=73)
        self.assertEqual(Contract.objects.get().late_limit_days, 73)

    def unapplied_0020(self, late_limit_days):
        """The release's pre-flight on sensors 0020 as if it were not applied yet, the contract's limit as before it."""
        from django.db.migrations.loader import MigrationLoader

        from core.management.commands.check_pending_constraints import pending_checks, refused
        migration = MigrationLoader(connection).graph.nodes[('sensors', '0020_late_limit_60')]
        with connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')         # no pending trigger events on an altered table
            cursor.execute('ALTER TABLE sensors_contract DROP CONSTRAINT chk_sensors_contract_late_limit')
            cursor.execute('UPDATE sensors_contract SET late_limit_days = %s', [late_limit_days])
        found = pending_checks(connection, [(migration, False)])
        return {name: count for _migration, name, count in found}, refused(found)

    def test_the_pre_flight_lets_0020_correct_the_late_limit_it_narrows(self):
        """The review of 2026-11-29, G3: sensors 0020 sets the contract's 728 days to 60 before it adds the CHECK of 1
        to 73, and says so (`corrects`): the release's pre-flight counts the row and does not stop for it."""
        found, stops = self.unapplied_0020(728)
        self.assertEqual(found, {'chk_sensors_contract_late_limit': 1, 'chk_sensors_dead_letter_payload': 0})
        self.assertEqual(stops, [])

    def test_the_pre_flight_sees_a_check_inside_separate_database_and_state_and_stops_for_its_rows(self):
        """A CHECK added among a SeparateDatabaseAndState's database operations is tried like any other, and stops the
        release when the migration does not say it corrects the rows itself."""
        from django.db import migrations, models
        from django.db.migrations.loader import MigrationLoader

        from core.management.commands.check_pending_constraints import pending_checks, refused
        real = MigrationLoader(connection).graph.nodes[('sensors', '0020_late_limit_60')]
        check = models.CheckConstraint(condition=models.Q(late_limit_days__lte=73), name='chk_tried_inside')
        hidden = type('Migration', (migrations.Migration,), {'operations': [migrations.SeparateDatabaseAndState(
            database_operations=[migrations.AddConstraint(model_name='contract', constraint=check)])]})(
            real.name, real.app_label)
        with connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')         # no pending trigger events on an altered table
            cursor.execute('ALTER TABLE sensors_contract DROP CONSTRAINT chk_sensors_contract_late_limit')
            cursor.execute('UPDATE sensors_contract SET late_limit_days = 728')
        found = pending_checks(connection, [(hidden, False)])
        self.assertEqual([(name, count) for _migration, name, count in found], [('chk_tried_inside', 1)])
        self.assertEqual([(name, count) for _migration, name, count in refused(found)], [('chk_tried_inside', 1)])

    def test_every_declared_correction_is_a_check_its_own_migration_adds_after_a_step_that_changes_rows(self):
        """REVIEW-impl-3 H5: `corrects` lets a release go on past rows a CHECK refuses now, so in every app's migrations
        it names only a CHECK the same migration adds (an AddConstraint, also inside a SeparateDatabaseAndState), after
        a step of its own that can put rows right (RunSQL or RunPython). Whether that step corrects every row the CHECK
        refuses is the migration's own test (0020: test_0020_keeps_a_late_limit_already_60_or_smaller)."""
        from django.db import migrations
        from django.db.migrations.loader import MigrationLoader

        from core.management.commands.check_pending_constraints import added_checks

        def database_operations(operations):
            for operation in operations:
                if isinstance(operation, migrations.SeparateDatabaseAndState):
                    yield from database_operations(operation.database_operations)
                else:
                    yield operation

        declared = []
        for (app, name), migration in sorted(MigrationLoader(None, ignore_no_migrations=True).disk_migrations.items()):
            corrects = set(getattr(migration, 'corrects', ()))
            if not corrects:
                continue
            steps = list(database_operations(migration.operations))
            added = {operation.constraint.name: steps.index(operation)
                     for operation in added_checks(migration.operations)}
            for check in sorted(corrects):
                declared.append(f'{app}.{name} {check}')
                with self.subTest(migration=f'{app}.{name}', check=check):
                    self.assertIn(check, added, 'not a CHECK this migration adds')
                    self.assertTrue(any(isinstance(step, (migrations.RunSQL, migrations.RunPython))
                                        for step in steps[:added[check]]), 'no step before it can correct a row')
        self.assertEqual(declared, ['sensors.0020_late_limit_60 chk_sensors_contract_late_limit'])

    def test_0020_keeps_a_late_limit_already_60_or_smaller(self):
        """Its UPDATE sets 60 only where the limit is above it: one the farm chose smaller stays (G3)."""
        from django.db.migrations.loader import MigrationLoader
        migration = MigrationLoader(connection).graph.nodes[('sensors', '0020_late_limit_60')]
        update = next(operation.sql for operation in migration.operations if hasattr(operation, 'sql'))
        wrong = {}
        with connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
            cursor.execute('ALTER TABLE sensors_contract DROP CONSTRAINT chk_sensors_contract_late_limit')
            for before in range(1, 729):                             # every limit the CHECK before 0020 allowed
                cursor.execute('UPDATE sensors_contract SET late_limit_days = %s', [before])
                cursor.execute(update)
                cursor.execute('SELECT late_limit_days FROM sensors_contract')
                after, = cursor.fetchone()
                if after != min(before, LATE_LIMIT_DAYS):
                    wrong[before] = after
        self.assertEqual(wrong, {})                                  # each inside the new CHECK, 1 to 73, after it

    def test_a_second_row_is_refused(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            Contract.objects.create(id=2, schema_version=1)


class QualityFlagTests(TestCase):
    def test_the_table_equals_the_python_constants(self):
        stored = [(flag.bit, flag.name, flag.is_bad) for flag in QualityFlag.objects.order_by('bit')]
        self.assertEqual(stored, [(bit, name, bad) for bit, name, bad, _text in quality.FLAGS])

    def test_the_bad_mask_is_240_and_the_bits_are_powers_of_two(self):
        self.assertEqual(quality.BAD_MASK, 240)
        self.assertEqual(quality.ALL_BITS, 255)
        self.assertEqual([bit for bit, *_rest in quality.FLAGS], [1 << number for number in range(8)])
        self.assertTrue((quality.OUT_OF_RANGE | quality.HEARTBEAT) & quality.BAD_MASK)
        self.assertFalse((quality.LATE | quality.HEARTBEAT | quality.RECEIVE_TIME | quality.CLOCK_SUSPECT) & quality.BAD_MASK)
        self.assertEqual(quality.names(9), ['heartbeat', 'late'])


class EpochTests(SensorsCase):
    def epoch(self):
        return Contract.objects.get().config_epoch

    def test_every_change_of_a_table_the_view_reads_moves_the_epoch(self):
        steps = [
            lambda: make_connection('Sea broker'),
            lambda: make_format('Array format', shape='array', name_key='n', value_key='v'),
            lambda: make_device(self.connection, self.format, self.site, code='PROBE-2'),
            lambda: make_channel(self.device, 'ph'),
            lambda: Calibration.objects.create(channel=self.channel, valid_from=timezone.now()),
            lambda: Channel.objects.filter(pk=self.channel.pk).update(deadband=0.2),
            lambda: Calibration.objects.filter(channel=self.channel).delete(),
        ]
        for step in steps:
            before = self.epoch()
            step()
            self.assertGreater(self.epoch(), before)

    def test_a_statement_moves_it_once_whatever_the_rows(self):
        make_channel(self.device, 'ph')
        before = self.epoch()
        Channel.objects.filter(device=self.device).update(note='x')
        self.assertEqual(self.epoch(), before + 1)

    def test_runtime_writes_do_not_move_it(self):
        before = self.epoch()
        ChannelState.objects.create(channel_no=self.channel.channel_no)
        self.assertEqual(self.epoch(), before)

    def test_listening_to_a_device_moves_it_and_the_message_the_ingest_keeps_does_not(self):
        before, now = self.epoch(), timezone.now()
        listening = DeviceListening.objects.create(device_id=self.device.pk, until=now + timedelta(minutes=1))
        self.assertEqual(self.epoch(), before + 1)
        listening.until = now + timedelta(minutes=2)
        listening.save()
        self.assertEqual(self.epoch(), before + 2)
        DeviceListening.objects.update(payload=b'{}', payload_len=2, received_at=now)
        listening.delete()                                    # over long ago: nothing the ingest has to learn
        self.assertEqual(self.epoch(), before + 2)

    def test_triggers_are_on_every_configuration_table(self):
        found = {name for name, in rows("SELECT event_object_table FROM information_schema.triggers "
                                       "WHERE trigger_name = 'trg_sensors_config_changed'")}
        self.assertEqual(found, {*CONFIG_TABLES, LISTENING})


class NotificationTests(TransactionTestCase):
    """A committed configuration change notifies channel `sensors_config` with the new epoch: what the service LISTENs
    on (it also polls every 30 s, so a lost notification only delays it)."""
    serialized_rollback = True

    def test_a_committed_change_notifies_the_new_epoch(self):
        params = connection.get_connection_params()
        params.pop('cursor_factory', None)
        params.pop('context', None)
        listener = psycopg.connect(**{key: value for key, value in params.items()
                                      if key in ('dbname', 'user', 'password', 'host', 'port')}, autocommit=True)
        self.addCleanup(listener.close)
        listener.execute('LISTEN sensors_config')
        make_connection('Notified broker')
        epoch = Contract.objects.get().config_epoch
        received = [notify.payload for notify in listener.notifies(timeout=5, stop_after=1)]
        self.assertEqual(received, [str(epoch)])


class RuntimeTableTests(SensorsCase):
    def test_dead_letters_are_one_row_per_message_counted_and_bounded(self):
        now = timezone.now()
        payload = b'{"t": 1'
        digest = hashlib.sha256(payload).hexdigest()
        fields = dict(connection_id=self.connection.pk, topic='farm/x', reason='not_json', payload_sha256=digest,
                      payload=payload, payload_len=len(payload), first_at=now, last_at=now)
        letter = DeadLetter.objects.create(**fields)
        letter.refresh_from_db()
        self.assertEqual(letter.count, 1)
        self.refused('uq_sensors_dead_letter_message', lambda: DeadLetter.objects.create(**fields))
        self.refused('chk_sensors_dead_letter_reason', lambda: DeadLetter.objects.create(**{**fields, 'reason': 'odd'}))
        self.refused('chk_sensors_dead_letter_hash', lambda: DeadLetter.objects.create(**{**fields, 'payload_sha256': 'x'}))
        self.refused('chk_sensors_dead_letter_payload', lambda: DeadLetter.objects.create(
            **{**fields, 'payload_sha256': 'f' * 64, 'payload': b'x' * 4097, 'payload_len': 4097}))
        self.refused('chk_sensors_dead_letter_times', lambda: DeadLetter.objects.create(
            **{**fields, 'payload_sha256': 'e' * 64, 'last_at': now - timedelta(seconds=1)}))
        DeadLetter.objects.create(**{**fields, 'payload_sha256': 'overflow', 'payload': b''})

    def test_a_dead_letter_refused_as_too_old_keeps_its_whole_message(self):
        """It holds readings (no reading is ever lost, the owner's rule): up to the largest message the ingest takes
        (MAX_MESSAGE, its decode::MAX_PAYLOAD), where every other reason keeps 4096 bytes (sensors 0020)."""
        now = timezone.now()
        whole = b'x' * MAX_MESSAGE
        fields = dict(connection_id=self.connection.pk, topic='farm/x', reason='too_old', first_at=now, last_at=now,
                      payload_sha256=hashlib.sha256(whole).hexdigest(), payload=whole, payload_len=len(whole))
        DeadLetter.objects.create(**fields)
        self.assertEqual(len(bytes(DeadLetter.objects.get(reason='too_old').payload)), MAX_MESSAGE)
        self.refused('chk_sensors_dead_letter_payload', lambda: DeadLetter.objects.create(
            **{**fields, 'payload_sha256': 'f' * 64, 'payload': whole + b'x', 'payload_len': MAX_MESSAGE + 1}))
        self.refused('chk_sensors_dead_letter_payload', lambda: DeadLetter.objects.create(
            **{**fields, 'reason': 'bad_value', 'payload_sha256': 'e' * 64, 'payload': b'x' * (MAX_PAYLOAD + 1),
               'payload_len': MAX_PAYLOAD + 1}))
        self.assertEqual(MAX_MESSAGE, 64 * 1024)          # the ingest's decode::MAX_PAYLOAD
        ingest = (Path(settings.BASE_DIR) / 'sensors-ingest' / 'src' / 'decode.rs').read_text(encoding='utf-8')
        self.assertIn('pub const MAX_PAYLOAD: usize = 64 * 1024;', ingest)

    def test_the_ingest_without_a_configuration_holds_the_contracts_own_limits(self):
        """timerule::DEFAULT_LIMITS (the /decode preview with no configuration loaded) is the contract's defaults: the
        late limit of 60 days (LATE_LIMIT_DAYS) and the future skew (the review of 2026-11-29, G8)."""
        contract = Contract.objects.get()
        self.assertEqual((contract.future_skew_s, contract.late_limit_days), (60, LATE_LIMIT_DAYS))
        timerule = (Path(settings.BASE_DIR) / 'sensors-ingest' / 'src' / 'timerule.rs').read_text(encoding='utf-8')
        self.assertIn('pub const DEFAULT_LIMITS: Limits = Limits { future_skew_s: '
                      f'{contract.future_skew_s}, late_limit_days: {LATE_LIMIT_DAYS} }};', timerule)

    def test_the_message_kept_while_somebody_listens_is_whole_bounded_and_of_that_time(self):
        now = timezone.now()
        fields = dict(device_id=self.device.pk, until=now, payload=b'x' * MAX_PAYLOAD, payload_len=9000,
                      received_at=now - timedelta(seconds=1))
        for check, wrong in (('payload', {'payload': b'x' * (MAX_PAYLOAD + 1)}), ('len', {'payload_len': 4095}),
                             ('message', {'received_at': now}), ('message', {'received_at': None}),
                             ('message', {'payload_len': None})):
            self.refused(f'chk_sensors_device_listening_{check}',
                         lambda wrong=wrong: DeviceListening.objects.create(**{**fields, **wrong}))
        DeviceListening.objects.create(**fields)

    def test_the_writer_gets_its_defaults_from_the_database(self):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO sensors_channel_state (channel_no) VALUES (%s)', [self.channel.channel_no])
            cursor.execute('INSERT INTO sensors_device_state (device_id) VALUES (%s)', [self.device.pk])
            cursor.execute('INSERT INTO sensors_ingest_status (connection_id, heartbeat_at) VALUES (%s, now())',
                           [self.connection.pk])
        self.assertEqual(ChannelState.objects.get().run_n, 0)
        state = DeviceState.objects.get()
        self.assertEqual((state.accepted_total, state.late_total, state.dead_total, state.ignored_total), (0, 0, 0, 0))
        status = IngestStatus.objects.get()
        self.assertEqual((status.connected, status.queue_depth, status.version), (False, 0, ''))
        self.assertEqual((status.kept_unwritten, status.kept_lost, status.kept_lost_at), (0, 0, None))

    def test_the_state_table_is_tuned_for_updates_in_place(self):
        options = one("SELECT reloptions FROM pg_class WHERE relname = 'sensors_channel_state'")
        self.assertIn('fillfactor=70', options)
        self.assertIn('autovacuum_vacuum_scale_factor=0.01', options)
        indexes = {name for name, in rows("SELECT indexname FROM pg_indexes WHERE tablename = 'sensors_channel_state'")}
        self.assertEqual(indexes, {'sensors_channel_state_pkey'})


class RoleTests(TestCase):
    def privilege(self, table, kind):
        return one('SELECT has_table_privilege(%s, %s, %s)', [ROLE, table, kind])

    def test_the_migration_makes_the_role_unable_to_sign_in(self):
        # A role belongs to the whole PostgreSQL cluster, not to one database: where an ingest already runs
        # (`manage.py sensors_ingest_role` gave it a password), the live role can sign in, and that is right. So the
        # migration's own statement is tried on a fresh role name inside this test's transaction.
        from importlib import import_module
        statement = import_module('sensors.migrations.0001_config').GRANTS[0].replace(ROLE, 'sensors_ingest_probe')
        with connection.cursor() as cursor:
            cursor.execute(statement)
        self.assertEqual(one('SELECT rolcanlogin FROM pg_roles WHERE rolname = %s', ['sensors_ingest_probe']), False)

    def test_it_reads_the_contract_and_writes_only_the_runtime_tables(self):
        for table in ('sensors_ingest_config', 'sensors_contract', 'sensors_quality_flag'):
            self.assertTrue(self.privilege(table, 'SELECT'), table)
            self.assertFalse(self.privilege(table, 'INSERT'), table)
            self.assertFalse(self.privilege(table, 'UPDATE'), table)
        for table in RUNTIME_TABLES:
            for kind in ('SELECT', 'INSERT', 'UPDATE'):
                self.assertTrue(self.privilege(table, kind), f'{table} {kind}')
            self.assertFalse(self.privilege(table, 'DELETE'), table)
        for table in (*CONFIG_TABLES, 'sensors_credential', 'auth_user', 'audit_log'):
            self.assertFalse(self.privilege(table, 'SELECT'), table)

    def test_of_who_listens_it_reads_until_when_and_writes_the_message_alone(self):
        held = {kind: {name for name, in rows(
            'SELECT column_name FROM information_schema.columns WHERE table_name = %s AND '
            'has_column_privilege(%s, table_name::regclass, column_name, %s)', [LISTENING, ROLE, kind])}
            for kind in ('SELECT', 'INSERT', 'UPDATE')}
        self.assertEqual(held, {'SELECT': {'device_id', 'until'}, 'INSERT': set(),
                                'UPDATE': {'payload', 'payload_len', 'received_at'}})
        self.assertFalse(self.privilege(LISTENING, 'DELETE'))

    def test_it_holds_no_right_on_any_other_relation(self):
        """Every table and view of the schema, not a list (the data-layering audit, L-14): the role holds exactly the
        rights its migrations grant (sensors 0001, 0002, 0006) and nothing on anything else, so a new table is never
        readable or writable by the ingest unless a migration says so."""
        granted = {'sensors_ingest_config': {'SELECT'}, 'sensors_contract': {'SELECT'},
                   'sensors_quality_flag': {'SELECT'}, 'sensors_reading': {'INSERT'},
                   **{table: {'SELECT', 'INSERT', 'UPDATE'} for table in RUNTIME_TABLES}}
        kinds = ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER')
        relations = [name for name, in rows("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = "
                                            "c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN "
                                            "('r', 'v', 'm', 'p')")]
        held = {name: {kind for kind in kinds if self.privilege(name, kind)} for name in relations}
        self.assertEqual({name: rights for name, rights in held.items() if rights}, granted)


class IngestSqlTests(TestCase):
    """The ingest's tests, bench and end-to-end runs make their configuration in SQL of their own, on the schema these
    migrations make. A column added here that the database does not fill (NOT NULL without a database default: a
    model's `default` is Python's) breaks every such INSERT, and only the ingest's own run would say so (as
    `fresh_heartbeats` of sensors 0010 did). So this suite reads those statements against the schema."""

    def test_every_insert_of_the_ingest_names_the_columns_the_database_does_not_fill(self):
        inserts = ingest_inserts()
        self.assertLessEqual(CHANNEL_FIXTURES, {file for file, table, _columns in inserts if table == 'sensors_channel'})
        tables = {}
        for table in sorted({table for _file, table, _columns in inserts}):
            tables[table] = dict(rows(
                "SELECT column_name, is_nullable = 'NO' AND column_default IS NULL AND is_generated = 'NEVER' "
                "AND is_identity = 'NO' FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s", [table]))
        self.assertLessEqual({'sites', *CONFIG_TABLES, *RUNTIME_TABLES, 'sensors_reading'},
                             {table for table, columns in tables.items() if columns})
        wrong = []
        for file, table, given in inserts:
            columns = tables[table]
            if not columns:                                   # a table of the run's own (a temporary one), not ours
                continue
            left_out = sorted(name for name, needed in columns.items() if needed and name not in given)
            unknown = sorted(name for name in given if name not in columns)
            if left_out:
                wrong.append(f'{file}: INSERT INTO {table} leaves out {", ".join(left_out)} '
                             f'(NOT NULL, no database default)')
            if unknown:
                wrong.append(f'{file}: INSERT INTO {table} names {", ".join(unknown)}, not a column of it')
        self.assertEqual(wrong, [], 'sensors-ingest/ writes these in SQL of its own: change them with the migration, '
                                    'and run sensors-ingest/tests/run.sh')
