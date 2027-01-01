"""The sensor data's storage (sensors/storage.py; the owner's rule of 2026-11-29 and the sensor-tiers consensus, B.1, B.2,
B.5): no job deletes sensor data by age, the readings and every rollup compressed per channel, set explicitly; the
database check `sensors.W002` and `manage.py sensors_storage --check` say each way it is not, and the week-1
measurement (`manage.py sensors_storage`) counts the stored readings per channel and day, reading only. An installation
made before sensors 0017 to 0019 is put right by them: its retention policy removed with its readings kept, its hour
rollup's chunks compressed unsegmented compressed per channel again."""
from datetime import datetime, timedelta, timezone as tz
from io import StringIO

from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from core.testing import MigrationTestCase
from django.utils import timezone

from sensors import checks, quality, storage

from . import SensorsCase, make_channel, one, rows


def execute(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


# Every column of the hour rollup: its values compared whole (the review of 2026-11-29, F4).
HOUR_COLUMNS = ('SELECT channel_no, bucket, n, sum_v, vmin, vmax, vlast, first_ts, last_ts, rows '
                'FROM sensors_rollup_1h ')


def insert(rows_):
    """(channel_no, ts, value, quality) rows, one statement each (the ingest's rule)."""
    for row in rows_:
        execute('INSERT INTO sensors_reading (channel_no, ts, value, quality) VALUES (%s, %s, %s, %s)', row)


class StorageTests(TestCase):
    def test_a_migrated_database_is_as_it_must_be_and_the_check_is_quiet(self):
        self.assertEqual(storage.problems(), [])
        self.assertEqual(checks.storage(None), [])
        out = StringIO()
        call_command('sensors_storage', '--check', stdout=out)
        self.assertIn('ok    no job deletes sensor data by age', out.getvalue())

    def test_the_rollups_are_the_codes_and_each_is_compressed_per_channel_in_time_order(self):
        found = storage.rollups()
        self.assertEqual(sorted(found), sorted(storage.ROLLUPS))
        self.assertEqual(sorted(storage.ROLLUPS), ['sensors_rollup_1h', 'sensors_rollup_5m'])
        for view, (_schema, materialized) in found.items():
            with self.subTest(view=view):
                self.assertEqual(storage.compression(materialized),
                                 [('bucket', None, 1, True), ('channel_no', 1, None, None)])
        self.assertEqual(storage.compression('sensors_reading'), [('channel_no', 1, None, None), ('ts', None, 1, False)])

    def test_a_retention_job_on_the_readings_or_a_rollup_is_named_by_the_check_and_the_command(self):
        for name in ('sensors_reading', 'sensors_rollup_1h'):
            with self.subTest(name=name):
                job = one("SELECT add_retention_policy(%s, INTERVAL '730 days')", [name])
                found = storage.problems()
                self.assertEqual(found, [f'a retention job (job {job}) deletes {name} by age: sensor data is never '
                                         f'deleted by age'])
                self.assertEqual([(warning.id, warning.msg) for warning in checks.storage(None)],
                                 [('sensors.W002', f"The sensor data's storage: {found[0]}.")])
                out = StringIO()
                with self.assertRaisesMessage(CommandError, "1 problem(s) with the sensor data's storage"):
                    call_command('sensors_storage', '--check', stdout=out)
                self.assertEqual(out.getvalue(), f'FAIL  {found[0]}\n')
                one('SELECT remove_retention_policy(%s)', [name])

    def test_a_rollup_compressed_unsegmented_is_named(self):
        """As TimescaleDB 2.25 and later make a rollup whose compression has no settings of its own (sensors 0018)."""
        execute("ALTER MATERIALIZED VIEW sensors_rollup_5m SET (timescaledb.compress = true, "
                "timescaledb.compress_segmentby = '', timescaledb.compress_orderby = 'bucket, channel_no')")
        found = storage.problems()
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith('sensors_rollup_5m is not compressed per channel (channel_no) in time '
                                            'order (bucket): '), found)

    def test_any_job_that_calls_drop_chunks_is_named(self):
        """A job of the farm's own making that drops chunks (a refresh over the dropped region would also empty the
        rollups there), whatever it drops: the review of 2026-11-29, F5."""
        execute("CREATE PROCEDURE sweep_old(job_id integer, config jsonb) LANGUAGE plpgsql AS $$ BEGIN "
                "PERFORM drop_chunks('sensors_reading', older_than => INTERVAL '1000 days'); END $$")
        job = one("SELECT add_job('sweep_old', INTERVAL '1 day')")
        self.assertEqual(storage.problems(), [f'job {job} (sweep_old) calls drop_chunks: no job may drop readings or '
                                              f'their rollups'])

    def test_the_jobs_that_keep_the_rollups_whole_must_be_there(self):
        """A rollup without its refresh policy is still read in real time, but slower and slower, silently; without the
        daily job a reading written before the window reaches neither rollup; without compression the disk fills."""
        one("SELECT remove_continuous_aggregate_policy('sensors_rollup_5m')")
        one("SELECT remove_compression_policy('sensors_reading')")
        one("SELECT count(delete_job(job_id)) FROM timescaledb_information.jobs WHERE proc_name = 'sensors_refresh_late'")
        self.assertEqual(storage.problems(), [
            'sensors_reading has no policy_compression job',
            'sensors_rollup_5m has no policy_refresh_continuous_aggregate job',
            'the daily job sensors_refresh_late is missing: readings written before the refresh window would not reach '
            'the rollups'])

    def test_a_job_switched_off_or_run_less_often_than_it_was_made_is_named(self):
        """A job that is there and never runs is no better than one that is missing (FBK-2): each of the six the migrations
        make, switched off and then set to once a year, is named with the way back; one run more often is the farm's own."""
        made = rows("SELECT job_id, proc_name, schedule_interval FROM timescaledb_information.jobs WHERE job_id >= 1000 "
                    'ORDER BY job_id')
        self.assertEqual(len(made), 6, made)
        self.assertEqual(len(storage.EVERY), 6)
        for job, proc, every in made:
            with self.subTest(job=job, proc=proc):
                one('SELECT count(*) FROM alter_job(%s, scheduled => false)', [job])
                off = storage.problems()
                self.assertEqual(len(off), 1, off)
                self.assertRegex(off[0], rf'^job {job} \({proc}( of sensors_\w+)?\) is switched off: .*'
                                         rf'alter_job\({job}, scheduled => true\)$')
                one("SELECT count(*) FROM alter_job(%s, scheduled => true, schedule_interval => INTERVAL '365 days')", [job])
                seldom = storage.problems()
                self.assertEqual(len(seldom), 1, seldom)
                self.assertRegex(seldom[0], rf'^job {job} \({proc}( of sensors_\w+)?\) runs every 365 days, 0:00:00, not '
                                            rf'every {every} as it was made: ')
                one(seldom[0].split('SELECT ', 1)[1].join(('SELECT count(*) FROM ', '')))        # what it says to type
                self.assertEqual(storage.problems(), [])
                one("SELECT count(*) FROM alter_job(%s, schedule_interval => INTERVAL '1 minute')", [job])
                self.assertEqual(storage.problems(), [])

    def test_the_late_limit_must_end_a_day_inside_the_rollups_refresh_window(self):
        """L + 1 < W (the consensus' hard CHECK L < W), checked against the policies as they stand: here as if their
        window were 60 days, against the late limit of 60 (the hour's policy is the older job, listed first)."""
        from unittest import mock
        with mock.patch.object(storage, 'REFRESH_WINDOW_DAYS', 60):
            self.assertEqual(storage.problems(), [
                'sensors_rollup_1h refreshes over 75 days, not the 60 days the late limit is held inside',
                'sensors_rollup_5m refreshes over 75 days, not the 60 days the late limit is held inside',
                "the late limit (60 days) does not end a day inside the rollups' refresh window (60 days): a late "
                'reading could miss them'])

    def test_a_check_that_cannot_ask_the_database_is_silent_and_the_command_fails(self):
        """The database check stays quiet when the catalogue cannot be read (as `sensors.W001`: `migrate` runs it on a
        database not made yet); the heartbeat's command fails loudly instead."""
        from unittest import mock
        with mock.patch.object(storage, 'rollups', side_effect=DatabaseError('no catalogue')):
            self.assertEqual(checks.storage(None), [])
            with self.assertRaises(DatabaseError):
                call_command('sensors_storage', '--check', stdout=StringIO())


class MeasurementTests(SensorsCase):
    """The pilot's week-1 measurement (docs/ops/GO-LIVE-CHECKLIST.md): every stored row, good or bad, per channel and UTC
    day, each channel's mean a day, the sizes on disk."""

    def test_rows_per_channel_and_day_with_the_means_and_sizes(self):
        deadband = make_channel(self.device, 'ph', code='PH-DB', reduction='deadband', deadband=0.05, heartbeat_s=600)
        midnight = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        day1, day2 = midnight - timedelta(days=2), midnight - timedelta(days=1)
        every = [(self.channel.channel_no, day1 + timedelta(minutes=minute), 9.0, 0) for minute in range(0, 2880, 10)]
        every += [(self.channel.channel_no, day + timedelta(seconds=30), 99.0, quality.OUT_OF_RANGE)     # bad: stored
                  for day in (day1, day2)]
        insert(every + [(deadband.channel_no, day2 + timedelta(hours=hour), 7.0, 0) for hour in range(6)]
               + [(deadband.channel_no, midnight + timedelta(minutes=1), 7.1, 0),                     # today: not counted
                  (deadband.channel_no, day1 - timedelta(minutes=1), 7.2, 0)])                        # before: not counted
        out = StringIO()
        call_command('sensors_storage', '--days', '2', stdout=out)
        lines = out.getvalue().splitlines()
        stored = f'every value, heartbeat {self.channel.heartbeat_s} s'
        self.assertEqual(lines[0], f'Stored readings per channel and UTC day, {day1:%Y-%m-%d} to {day2:%Y-%m-%d}')
        self.assertEqual(lines[2:5], [
            f'{day1:%Y-%m-%d}\t{self.channel.channel_no}\t{self.channel.code}\ttemperature_c\t{stored}\t145',
            f'{day2:%Y-%m-%d}\t{self.channel.channel_no}\t{self.channel.code}\ttemperature_c\t{stored}\t145',
            f'{day2:%Y-%m-%d}\t{deadband.channel_no}\tPH-DB\tph\tdeadband 0.05, heartbeat 600 s\t6'])
        self.assertIn(f'{self.channel.channel_no}\t{self.channel.code}\ttemperature_c\t{stored}\t145', lines)
        self.assertIn(f'{deadband.channel_no}\tPH-DB\tph\tdeadband 0.05, heartbeat 600 s\t3', lines)
        self.assertIn('All channels: 148 rows a day, 2 channel(s)', lines)
        tables = [line.split('\t')[0] for line in lines[lines.index('table\tbytes\trows\tbytes a row') + 1:]]
        self.assertEqual((tables[0], sorted(tables[1:-1]), tables[-1]),
                         ('sensors_reading', sorted(storage.ROLLUPS), 'database'))

    def test_the_days_are_one_to_a_year(self):
        for days in ('0', '367'):
            with self.subTest(days=days), self.assertRaisesMessage(CommandError, '--days is 1 to 366.'):
                call_command('sensors_storage', '--days', days, stdout=StringIO())

    def test_messages_refused_as_too_old_are_named_by_device_for_the_heartbeat(self):
        """The review of 2026-11-29, G2: readings refused as too old are kept whole, but not stored: the heartbeat's line
        (`--too-old MINUTES`) fails naming each device and topic with recent ones, and says ok when none came lately."""
        from sensors.models import DeadLetter
        now = timezone.now()
        out = StringIO()
        call_command('sensors_storage', '--too-old', '60', stdout=out)
        self.assertEqual(out.getvalue(), 'ok    no message refused as too old in the last 60 min\n')
        for minutes, digest, count in ((5, 'a', 7), (30, 'b', 1), (90, 'c', 1)):            # the third: too long ago
            DeadLetter.objects.create(connection_id=self.connection.pk, device_id=self.device.pk,
                                      topic=self.device.topic, reason='too_old', payload_sha256=digest * 64,
                                      payload=b'{}', payload_len=2, count=count, first_at=now - timedelta(days=1),
                                      last_at=now - timedelta(minutes=minutes))
        DeadLetter.objects.create(connection_id=self.connection.pk, topic='farm/x', reason='not_json',
                                  payload_sha256='d' * 64, payload=b'x', payload_len=1, first_at=now, last_at=now)
        out = StringIO()
        with self.assertRaisesMessage(CommandError, '1 device(s) or topic(s) send readings older than the late limit'):
            call_command('sensors_storage', '--too-old', '60', stdout=out)
        line, = out.getvalue().splitlines()           # the two letters, not their 7 + 1 receipts since a day ago (H4)
        self.assertTrue(line.startswith(f'FAIL  {self.device.code} on {self.device.topic}: 2 different message(s) refused '
                                        f'as too old received in the last 60 min (each kept whole as a dead letter, '
                                        f'the newest '), line)
        with self.assertRaisesMessage(CommandError, '--too-old is a number of minutes, at least 1.'):
            call_command('sensors_storage', '--too-old', '0', stdout=StringIO())

    def test_a_job_that_failed_its_last_run_is_named(self):
        """G5: a job that is there but fails (job_stats) leaves the rollups behind as silently as a missing one."""
        from unittest import mock
        late = one("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = 'sensors_refresh_late'")
        at = timezone.now().replace(microsecond=0)
        with mock.patch.object(storage, 'failed_jobs', return_value=[(late, at)]) as failed:
            self.assertEqual(storage.problems(), [
                f'job {late} (sensors_refresh_late) failed its last run ({at:%Y-%m-%d %H:%M} UTC): '
                'timescaledb_information.job_errors says why'])
        self.assertIn(late, failed.call_args.args[0])
        self.assertEqual(len(failed.call_args.args[0]), 6)        # the late job, both refresh and three compressions
        self.assertEqual(storage.failed_jobs([late]), [])          # the real read: no run has failed here


class ReadOnlyTests(TransactionTestCase):
    """The command reads in a read-only transaction of its own: a write slipped into it is refused by the database."""
    serialized_rollback = True

    def test_a_write_inside_the_measurement_is_refused(self):
        from unittest import mock

        def writes(start, end):
            execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (424243, now(), 1)')
            return []

        with mock.patch.object(storage, 'rows_per_channel_day', side_effect=writes), \
                self.assertRaisesRegex(DatabaseError, 'read-only transaction'):
            call_command('sensors_storage', stdout=StringIO())
        self.assertEqual(one('SELECT count(*) FROM sensors_reading WHERE channel_no = 424243'), 0)


class StorageMigrationTests(MigrationTestCase):
    """What sensors 0017 and 0018 do to an installation made before them (the go-live stack proves a new one)."""
    serialized_rollback = True
    OLD = datetime(2015, 6, 1, tzinfo=tz.utc)          # far before anything else a test writes or refreshes

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_the_retention_policy_of_an_older_installation_goes_and_its_readings_stay(self):
        self.migrate([('sensors', '0016_broker_lines_plain')])
        self.assertEqual(one('SELECT schema_version FROM sensors_contract'), 1)
        one("SELECT add_retention_policy('sensors_reading', INTERVAL '730 days')")          # as sensors 0002 left it
        insert([(424244, self.OLD, 7.0, 0)])
        self.assertIn('a retention job', ' '.join(storage.problems()))
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        self.assertEqual(rows("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = 'policy_retention' "
                              "AND hypertable_name = 'sensors_reading'"), [])
        self.assertEqual(storage.problems(), [])
        # 0017 made the contract 2; the latest migration's is 4 (sensors 0031: the message listened for)
        self.assertEqual(one('SELECT schema_version FROM sensors_contract'), 4)
        self.assertEqual(one('SELECT count(*) FROM sensors_reading WHERE channel_no = 424244'), 1)

    def test_going_back_never_puts_the_retention_policy_back(self):
        self.migrate([('sensors', '0016_broker_lines_plain')])
        self.assertEqual(rows("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = 'policy_retention'"), [])
        self.assertEqual(one('SELECT retention_days FROM sensors_contract'), 730)

    def test_hour_chunks_compressed_unsegmented_are_compressed_per_channel_again_with_their_values(self):
        self.migrate([('sensors', '0017_readings_kept')])
        execute("ALTER MATERIALIZED VIEW sensors_rollup_1h SET (timescaledb.compress = true, "
                "timescaledb.compress_segmentby = '', timescaledb.compress_orderby = 'bucket, channel_no')")
        insert([(channel, self.OLD + timedelta(minutes=minute), channel + minute / 100, 0)
                for channel in (424245, 424246) for minute in range(0, 180, 7)])
        execute("CALL refresh_continuous_aggregate('sensors_rollup_1h', %s, %s)",
                [self.OLD - timedelta(days=1), self.OLD + timedelta(days=1)])
        before = rows(HOUR_COLUMNS + 'WHERE channel_no IN (424245, 424246) ORDER BY 1, 2')
        self.assertEqual(len(before), 6)
        _schema, materialized = storage.rollups()['sensors_rollup_1h']
        chunks = [chunk for (chunk,) in rows(
            "SELECT format('%%I.%%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks "
            "WHERE hypertable_name = %s AND range_end > %s AND range_start <= %s", [materialized, self.OLD, self.OLD])]
        self.assertEqual(len(chunks), 1)
        one('SELECT compress_chunk(%s::regclass)', chunks)
        found = storage.problems()
        self.assertIn('1 compressed chunk(s) of sensors_rollup_1h are not compressed per channel in time order', found)
        self.assertTrue(any(problem.startswith('sensors_rollup_1h is not compressed per channel') for problem in found))
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        self.assertEqual(storage.problems(), [])
        self.assertEqual(rows("SELECT is_compressed FROM timescaledb_information.chunks "
                              "WHERE format('%%I.%%I', chunk_schema, chunk_name) = %s", chunks), [(True,)])
        self.assertEqual(rows('SELECT segmentby, orderby FROM timescaledb_information.chunk_compression_settings '
                              'WHERE chunk = %s::regclass', chunks), [('channel_no', 'bucket')])
        self.assertEqual(rows(HOUR_COLUMNS + 'WHERE channel_no IN (424245, 424246) ORDER BY 1, 2'), before)

    def test_no_five_minute_bucket_is_left_out_where_the_backfill_meets_the_policy(self):
        """sensors 0019 in its own order on an installation with readings across the policy's window start (75 days
        back): the one-time backfill, then the refresh policy's first run. Both round their windows inward to whole
        buckets; the backfill ended at the window's start and left the buckets between the two out for good (the
        review of 2026-11-29, F1). Every five minutes holding a reading has its bucket, none of them real time."""
        self.migrate([('sensors', '0018_rollup_compressed_per_channel')])
        execute("INSERT INTO sensors_reading (channel_no, ts, value) SELECT 424247, t, 7 FROM generate_series("
                "date_trunc('minute', now()) - INTERVAL '76 days', now() - INTERVAL '73 days', INTERVAL '1 minute') t")
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        job = one("SELECT j.job_id FROM timescaledb_information.jobs j JOIN timescaledb_information.continuous_aggregates "
                  "c ON j.hypertable_name = c.view_name WHERE c.view_name = 'sensors_rollup_5m' "
                  "AND j.proc_name = 'policy_refresh_continuous_aggregate'")
        execute('CALL run_job(%s)', [job])
        wanted = rows("SELECT DISTINCT time_bucket(INTERVAL '5 minutes', ts) FROM sensors_reading "
                      'WHERE channel_no = 424247 ORDER BY 1')
        schema, materialized = storage.rollups()['sensors_rollup_5m']
        table = f'{connection.ops.quote_name(schema)}.{connection.ops.quote_name(materialized)}'
        self.assertEqual(rows(f'SELECT bucket FROM {table} WHERE channel_no = 424247 ORDER BY 1'), wanted)
        self.assertEqual(rows('SELECT bucket FROM sensors_rollup_5m WHERE channel_no = 424247 ORDER BY 1'), wanted)
        self.assertGreater(len(wanted), 800)
