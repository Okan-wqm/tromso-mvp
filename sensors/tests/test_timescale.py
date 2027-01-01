"""The TimescaleDB objects of the sensors, checked in the catalogue and by behaviour (spikes S0b to S0d, kept as tests):
the readings hypertable with its chunk interval and compression, and no retention; a managed model with a composite
primary key read and written through the ORM; a late row and a redelivered row into a compressed chunk; the licence of
the pinned image's build; the five-minute and the hour continuous aggregates over the readings (the plan's gate removed
the minute tier) with their policies, exact against a direct computation over the unreduced stream, bad rows left out;
and a refresh after raw chunks are dropped keeps the rollups."""
import json
import random
import re
from datetime import datetime, timedelta, timezone as tz

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from sensors import quality
from sensors.models import Reading
from sensors.models.runtime import LATE_LIMIT_DAYS, LATE_LIMIT_MAX, REFRESH_WINDOW_DAYS

from . import one, rows

START = datetime(2026, 10, 1, tzinfo=tz.utc)
# A continuous aggregate's jobs: TimescaleDB 2.32.1 lists them under the aggregate's own view name.
AGGREGATE_JOBS = ("FROM timescaledb_information.jobs j JOIN timescaledb_information.continuous_aggregates c "
                  "ON j.hypertable_name = c.view_name ")
# The one TimescaleDB release everything runs on, pinned by digest in the same image line everywhere a database starts.
PINNED = 'timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c'


def insert(rows_):
    """(channel_no, ts, value, n, quality, run_sum, run_min, run_max) rows, as the ingest writes them: one row per
    statement (CompressedChunkInsertTests)."""
    with connection.cursor() as cursor:
        for row in rows_:
            cursor.execute(
                'INSERT INTO sensors_reading (channel_no, ts, value, n, quality, run_sum, run_min, run_max) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING', row)


def stream(channel_no, start, count, step=timedelta(seconds=1), seed=1):
    """A channel's unreduced messages: (ts, value), one per `step`, with plateaus and noise."""
    generator = random.Random(seed)
    value, found = 10.0, []
    for number in range(count):
        if generator.random() < 0.3:
            value = round(value + generator.uniform(-0.3, 0.3), 2)
        found.append((start + number * step, value))
    return found


def reduce(channel_no, messages, seed=2, bad_every=0):
    """Stored rows of the messages, as the contract describes them: each row closes a run of messages (random length,
    never across a minute border so the test also covers runs inside a bucket) and stands for them; every `bad_every`-th
    row is flagged bad (out of range)."""
    generator = random.Random(seed)
    stored, run = [], []
    for index, (moment, value) in enumerate(messages):
        run.append((moment, value))
        last = index == len(messages) - 1
        crosses = not last and messages[index + 1][0].replace(second=0, microsecond=0) != moment.replace(second=0,
                                                                                                        microsecond=0)
        if last or crosses or generator.random() < 0.4:
            values = [item[1] for item in run]
            bad = bool(bad_every) and len(stored) % bad_every == bad_every - 1
            flags = quality.OUT_OF_RANGE if bad else 0
            if len(run) == 1:
                stored.append((channel_no, moment, value, 1, flags, None, None, None))
            else:
                stored.append((channel_no, moment, value, len(run), flags, sum(values), min(values), max(values)))
            run = []
    return stored


def expected(stored, width):
    """{bucket start: (n, sum, min, max, last)} over the clean rows, worked out directly."""
    found = {}
    for channel_no, moment, value, n, flags, run_sum, run_min, run_max in stored:
        if flags & quality.BAD_MASK:
            continue
        seconds = int(width.total_seconds())
        bucket = datetime.fromtimestamp(int(moment.timestamp()) // seconds * seconds, tz.utc)
        n0, s0, lo, hi, last = found.get(bucket, (0, 0.0, None, None, None))
        lo_v, hi_v = (run_min, run_max) if n > 1 else (value, value)
        found[bucket] = (n0 + n, s0 + (run_sum if n > 1 else value), lo_v if lo is None else min(lo, lo_v),
                         hi_v if hi is None else max(hi, hi_v), (moment, value) if last is None or moment > last[0]
                         else last)
    return {bucket: (n, total, lo, hi, last[1]) for bucket, (n, total, lo, hi, last) in found.items()}


def rollup(view, channel_no):
    return {bucket: (n, total, lo, hi, last) for bucket, n, total, lo, hi, last in rows(
        f'SELECT bucket, n, sum_v, vmin, vmax, vlast FROM {view} WHERE channel_no = %s ORDER BY bucket', [channel_no])}


class HypertableTests(TestCase):
    def test_the_readings_are_a_hypertable_in_7_day_chunks(self):
        self.assertEqual(one("SELECT time_interval FROM timescaledb_information.dimensions "
                             "WHERE hypertable_name = 'sensors_reading' AND column_name = 'ts'"), timedelta(days=7))

    def test_compression_is_per_channel_newest_first(self):
        settings = rows("SELECT attname, segmentby_column_index, orderby_column_index, orderby_asc "
                        "FROM timescaledb_information.compression_settings WHERE hypertable_name = 'sensors_reading' "
                        "ORDER BY attname")
        self.assertEqual(settings, [('channel_no', 1, None, None), ('ts', None, 1, False)])

    def test_the_one_policy_compresses_after_14_days_and_none_drops(self):
        # Sensor data is never deleted by age (the owner's rule, sensors 0017): the compression policy is the only job.
        jobs = {name: json.loads(config) for name, config in rows(
            "SELECT proc_name, config FROM timescaledb_information.jobs WHERE hypertable_name = 'sensors_reading'")}
        self.assertEqual(list(jobs), ['policy_compression'])
        self.assertEqual(jobs['policy_compression']['compress_after'], '14 days')

    def test_the_licence_of_the_build_is_timescales_community_licence(self):
        # Compression, continuous aggregates and policies are TSL features: the -oss build lacks them.
        self.assertEqual(one('SHOW timescaledb.license'), 'timescale')
        self.assertEqual(one("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'"), '2.32.1')
        # one image everywhere a database starts: development, the tests, CI, production, the ingest's own scripts
        from pathlib import Path

        from django.conf import settings
        base = Path(settings.BASE_DIR)
        named = {path.relative_to(base).as_posix(): path.read_text(encoding='utf-8')
                 for folder in ('.', '.github', 'chemcore', 'deploy', 'scripts', 'sensors-ingest')
                 for path in (base / folder).glob('*' if folder == '.' else '**/*')
                 if path.is_file() and (path.suffix in ('.sh', '.yml', '.yaml') or path.name.startswith('Dockerfile'))}
        started = {path: text for path, text in named.items() if 'timescale/timescaledb' in text}
        # The go-live stack's upgrade step starts from the release before, to move its data to this one.
        started['deploy/ci/stack.sh'] = re.sub(r'(?m)^TS_OLD=.*$', '', started['deploy/ci/stack.sh'])
        self.assertLessEqual({'docker-compose.yml', 'scripts/test.sh', 'scripts/record_test_world.sh', '.github/workflows/ci.yml',
                              'deploy/db/Dockerfile', 'sensors-ingest/tests/run.sh'}, set(started))
        for path, text in started.items():
            with self.subTest(path=path):
                self.assertIn(PINNED, text)
                self.assertNotRegex(text.replace(PINNED, ''), r'timescale/timescaledb(-ha)?:[0-9]')

    def test_the_orm_writes_and_reads_a_reading_by_its_composite_key(self):
        moment = START + timedelta(minutes=5)
        Reading.objects.create(channel_no=7, ts=moment, value=9.5)
        reading = Reading.objects.get(pk=(7, moment))
        self.assertEqual((reading.value, reading.n, reading.quality, reading.run_sum), (9.5, 1, 0, None))

    def test_a_redelivered_row_is_stored_once(self):
        row = (7, START, 9.5, 1, 0, None, None, None)
        insert([row, row])
        insert([(7, START, 9.9, 1, 0, None, None, None)])
        self.assertEqual(rows('SELECT value FROM sensors_reading WHERE channel_no = 7'), [(9.5,)])

    def test_the_rows_checks_hold_for_any_writer(self):
        for constraint, row in (
                ('chk_sensors_reading_value', (7, START, float('inf'), 1, 0, None, None, None)),
                ('chk_sensors_reading_value', (7, START, float('nan'), 1, 0, None, None, None)),
                ('chk_sensors_reading_quality', (7, START, 1.0, 1, 256, None, None, None)),
                ('chk_sensors_reading_run', (7, START, 1.0, 0, 0, None, None, None)),
                ('chk_sensors_reading_run', (7, START, 1.0, 1, 0, 1.0, 1.0, 1.0)),
                ('chk_sensors_reading_run', (7, START, 1.0, 2, 0, None, None, None)),
                ('chk_sensors_reading_run', (7, START, 1.0, 2, 0, 2.0, 1.0, None)),
                ('chk_sensors_reading_run', (7, START, 5.0, 2, 0, 6.0, 1.0, 4.0)),
                ('chk_sensors_reading_run', (7, START, 1.0, 2, 0, float('inf'), 1.0, 1.0))):
            with self.subTest(row=row):
                with self.assertRaises(IntegrityError) as caught, transaction.atomic():
                    insert([row])
                self.assertEqual(caught.exception.__cause__.diag.constraint_name, constraint)

    def test_late_and_redelivered_rows_reach_a_compressed_chunk(self):
        old = datetime(2026, 9, 1, 12, tzinfo=tz.utc)
        insert([(7, old, 1.0, 1, 0, None, None, None), (7, old + timedelta(hours=1), 2.0, 1, 0, None, None, None)])
        chunk = one("SELECT chunk_schema || '.' || chunk_name FROM timescaledb_information.chunks "
                    "WHERE hypertable_name = 'sensors_reading' AND range_start <= %s AND range_end > %s", [old, old])
        one('SELECT compress_chunk(%s::regclass)', [chunk])
        self.assertTrue(one("SELECT is_compressed FROM timescaledb_information.chunks WHERE chunk_schema || '.' || "
                            "chunk_name = %s", [chunk]))
        insert([(7, old, 99.0, 1, 0, None, None, None),                           # redelivered: stays as it was
                (7, old + timedelta(minutes=30), 1.5, 1, quality.LATE, None, None, None)])   # late: added
        self.assertEqual(rows('SELECT ts, value FROM sensors_reading WHERE channel_no = 7 ORDER BY ts'),
                         [(old, 1.0), (old + timedelta(minutes=30), 1.5), (old + timedelta(hours=1), 2.0)])


class RollupCatalogueTests(TestCase):
    """The plan's gate 2.4 triggered (a minute rollup measured at 100 % of the raw rows, its two-year refresh 58 min): no
    minute tier. Two real-time aggregates built straight from the readings, each on its own: the five minutes (sensors
    0019, the sensor-tiers consensus B.4) and the hour."""
    # view: (its buckets' width, its refresh policy's end offset as TimescaleDB writes it)
    VIEWS = {'sensors_rollup_5m': (timedelta(minutes=5), '00:05:00'), 'sensors_rollup_1h': (timedelta(hours=1), '01:00:00')}

    def test_two_real_time_aggregates_the_five_minutes_and_the_hour_from_the_readings(self):
        found = dict(rows("SELECT view_name, materialized_only FROM timescaledb_information.continuous_aggregates "
                          "WHERE view_name LIKE 'sensors_rollup_%%'"))
        self.assertEqual(found, {'sensors_rollup_5m': False, 'sensors_rollup_1h': False})
        self.assertEqual(dict(rows("SELECT view_name, hypertable_name FROM timescaledb_information.continuous_aggregates "
                                   "WHERE view_name LIKE 'sensors_rollup_%%'")),
                         {'sensors_rollup_5m': 'sensors_reading', 'sensors_rollup_1h': 'sensors_reading'})

    def test_the_definition_takes_clean_rows_only_with_the_bad_mask_of_the_quality_module(self):
        for view in self.VIEWS:
            with self.subTest(view=view):
                definition = one("SELECT view_definition FROM timescaledb_information.continuous_aggregates "
                                 "WHERE view_name = %s", [view])
                self.assertIn(f'& {quality.BAD_MASK}) = 0', definition)

    def jobs(self, view):
        found = {name: json.loads(config) for name, config in rows(
            f"SELECT j.proc_name, j.config {AGGREGATE_JOBS}WHERE c.view_name = %s", [view])}
        self.assertIn('policy_refresh_continuous_aggregate', found,
                      rows('SELECT job_id, proc_name, hypertable_schema, hypertable_name, config::text '
                           'FROM timescaledb_information.jobs ORDER BY job_id'))
        return found

    def test_the_policies(self):
        for view, (width, end_offset) in self.VIEWS.items():
            with self.subTest(view=view):
                jobs = self.jobs(view)
                # The refresh window starts a while back, not at NULL: TimescaleDB refuses a compression policy on an
                # aggregate whose refresh window reaches the compressed region. Older late rows are the daily job's.
                refresh = jobs['policy_refresh_continuous_aggregate']
                self.assertEqual((refresh['start_offset'], refresh['end_offset']),
                                 (f'{REFRESH_WINDOW_DAYS} days', end_offset))
                self.assertEqual(jobs['policy_compression']['compress_after'], '90 days')
                self.assertEqual(sorted(jobs), ['policy_compression', 'policy_refresh_continuous_aggregate'])
                self.assertEqual(one(f"SELECT j.schedule_interval {AGGREGATE_JOBS}"
                                     "WHERE j.proc_name = 'policy_refresh_continuous_aggregate' "
                                     "AND c.view_name = %s", [view]), width)

    def test_each_is_compressed_per_channel_in_time_order_set_explicitly(self):
        """Not left to TimescaleDB's default, which segments nothing since 2.25 (sensors 0018; the consensus, A6)."""
        found = dict(rows("SELECT view_name, materialization_hypertable_name "
                          "FROM timescaledb_information.continuous_aggregates WHERE view_name LIKE 'sensors_rollup_%%'"))
        for view in self.VIEWS:
            with self.subTest(view=view):
                self.assertEqual(rows("SELECT attname, segmentby_column_index, orderby_column_index, orderby_asc "
                                      "FROM timescaledb_information.compression_settings WHERE hypertable_name = %s "
                                      "ORDER BY attname", [found[view]]),
                                 [('bucket', None, 1, True), ('channel_no', 1, None, None)])

    def test_a_daily_job_refreshes_everything_before_the_policies_window_for_both(self):
        self.assertEqual(rows("SELECT proc_name, schedule_interval FROM timescaledb_information.jobs "
                              "WHERE proc_name = 'sensors_refresh_late'"), [('sensors_refresh_late', timedelta(days=1))])
        source = one("SELECT prosrc FROM pg_proc WHERE proname = 'sensors_refresh_late'")
        self.assertIn("ARRAY['sensors_rollup_5m', 'sensors_rollup_1h']", source)
        self.assertIn(f"NULL::timestamptz, now() - INTERVAL '{REFRESH_WINDOW_DAYS} days'", source)

    def test_every_reading_the_ingest_takes_arrives_inside_the_refresh_window(self):
        """L + 1 day < W (the consensus' hard CHECK L < W): the contract's CHECK holds the late limit to it, so a late
        reading always lands where the next policy run takes it in."""
        self.assertLess(LATE_LIMIT_MAX + 1, REFRESH_WINDOW_DAYS)
        self.assertLess(LATE_LIMIT_DAYS, LATE_LIMIT_MAX)
        with connection.cursor() as cursor:
            cursor.execute('UPDATE sensors_contract SET late_limit_days = %s', [LATE_LIMIT_MAX])
            with self.assertRaises(IntegrityError), transaction.atomic():
                cursor.execute('UPDATE sensors_contract SET late_limit_days = %s', [REFRESH_WINDOW_DAYS - 1])


class RollupValueTests(TestCase):
    """Real-time aggregation (materialized_only = false): what is not refreshed yet is worked out from the readings on
    read, so these tests see the rows they insert without a refresh (which cannot run in a transaction)."""

    def test_the_hour_equals_a_direct_computation_over_the_unreduced_stream(self):
        messages = stream(11, START, 3 * 3600)                   # three hours of one message a second
        stored = reduce(11, messages)
        insert(stored)
        found, wanted = rollup('sensors_rollup_1h', 11), expected(stored, timedelta(hours=1))
        self.assertEqual(found.keys(), wanted.keys())
        for bucket, (n, total, lo, hi, last) in wanted.items():
            self.assertEqual(found[bucket][0], n)
            self.assertAlmostEqual(found[bucket][1], total, places=6)
            self.assertEqual(found[bucket][2:], (lo, hi, last))
        # and the messages themselves: every message counted once, the mean exact
        self.assertEqual(sum(n for n, *_rest in wanted.values()), len(messages))
        self.assertAlmostEqual(sum(total for _n, total, *_rest in wanted.values()), sum(v for _t, v in messages), places=6)

    def test_bad_rows_are_left_out(self):
        stored = reduce(12, stream(12, START, 1800, seed=5), bad_every=4)
        insert(stored)
        wanted = expected(stored, timedelta(hours=1))
        self.assertEqual(sum(found[0] for found in rollup('sensors_rollup_1h', 12).values()),
                         sum(n for n, *_rest in wanted.values()))

    def test_a_shuffled_late_stream_gives_the_same_rollups(self):
        stored = reduce(13, stream(13, START, 3600, seed=9))
        shuffled = stored[:]
        random.Random(3).shuffle(shuffled)
        insert(shuffled)
        for view, width in (('sensors_rollup_1h', timedelta(hours=1)), ('sensors_rollup_5m', timedelta(minutes=5))):
            for bucket, values in expected(stored, width).items():
                with self.subTest(view=view, bucket=bucket):
                    self.assertEqual(rollup(view, 13)[bucket][0], values[0])

    def test_the_five_minutes_equal_the_readings_bucket_by_bucket(self):
        """Every five-minute bucket against a direct computation over the stored rows (runs and bad rows among them, the
        stream starting off a bucket's border): the messages, their sum, lowest, highest and last value, the first and
        last row time and the rows; and over the unreduced stream, every message once and the mean exact."""
        messages = stream(14, START + timedelta(minutes=2, seconds=17), 2 * 3600, seed=4)
        stored = reduce(14, messages, bad_every=7)
        insert(stored)
        wanted = expected(stored, timedelta(minutes=5))
        found = rollup('sensors_rollup_5m', 14)
        self.assertEqual(found.keys(), wanted.keys())
        times = {}
        for _channel_no, moment, _value, _n, flags, *_runs in stored:
            if not flags & quality.BAD_MASK:
                bucket = datetime.fromtimestamp(int(moment.timestamp()) // 300 * 300, tz.utc)
                first, last, count = times.get(bucket, (moment, moment, 0))
                times[bucket] = (min(first, moment), max(last, moment), count + 1)
        for bucket, (n, total, lo, hi, last) in wanted.items():
            with self.subTest(bucket=bucket):
                self.assertEqual(found[bucket][0], n)
                self.assertAlmostEqual(found[bucket][1], total, places=6)
                self.assertEqual(found[bucket][2:], (lo, hi, last))
        self.assertEqual({bucket: (first, last, count) for bucket, first, last, count in rows(
            'SELECT bucket, first_ts, last_ts, rows FROM sensors_rollup_5m WHERE channel_no = 14')}, times)
        self.assertLess(sum(n for n, *_rest in wanted.values()), len(messages))      # the bad rows' messages left out

    def test_a_gap_has_no_bucket_and_a_channel_without_readings_none(self):
        stored = (reduce(15, stream(15, START, 600, seed=6))
                  + reduce(15, stream(15, START + timedelta(minutes=40), 600, seed=7), seed=8))
        insert(stored)
        buckets = sorted(rollup('sensors_rollup_5m', 15))
        self.assertEqual(buckets, [START + timedelta(minutes=minutes) for minutes in (0, 5, 40, 45)])
        self.assertEqual(rollup('sensors_rollup_5m', 16), {})


class CompressedChunkInsertTests(TestCase):
    """In ONE multi-row INSERT ... ON CONFLICT DO NOTHING, a row conflicting inside a compressed chunk is skipped and the
    rest of the statement is stored (TimescaleDB 2.32.1; 2.17.2 silently dropped the rest, found by the ingest,
    CONTRACT-REQUESTS 13, which is why every writer of sensors_reading writes one row per statement). This test pins the
    behaviour, so a release that changes it shows here."""

    def test_a_conflict_in_a_compressed_chunk_keeps_the_rest_of_the_statement(self):
        old = datetime(2026, 9, 1, 12, tzinfo=tz.utc)
        insert([(31, old, 1.0, 1, 0, None, None, None)])
        chunk = one("SELECT chunk_schema || '.' || chunk_name FROM timescaledb_information.chunks "
                    "WHERE hypertable_name = 'sensors_reading' AND range_start <= %s AND range_end > %s", [old, old])
        one('SELECT compress_chunk(%s::regclass)', [chunk])
        recent = timezone.now().replace(microsecond=0)
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (31, %s, 9.0), (31, %s, 2.0) '
                           'ON CONFLICT DO NOTHING', [old, recent])
        self.assertEqual(rows('SELECT value FROM sensors_reading WHERE channel_no = 31 AND ts = %s', [old]), [(1.0,)])
        self.assertEqual(rows('SELECT value FROM sensors_reading WHERE channel_no = 31 AND ts = %s', [recent]), [(2.0,)])


class RollupRefreshTests(TransactionTestCase):
    """What only a committed refresh shows: a late row in a refreshed region is taken in by the job that covers it (each
    rollup's policy for the last 75 days, the daily job for everything before them, however old), and why no job may
    ever drop raw chunks (a refresh over a dropped region empties the rollups there)."""
    serialized_rollback = True

    def refresh(self, view):
        with connection.cursor() as cursor:
            cursor.execute(f"CALL refresh_continuous_aggregate('{view}', NULL, NULL)")

    def run_job(self, name, view=None):
        """Runs a job now, as the scheduler would: a refresh policy of `view`, or the job of procedure `name`."""
        sql = (f"SELECT j.job_id {AGGREGATE_JOBS}WHERE j.proc_name = %s AND c.view_name = %s"
               if view else "SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = %s")
        job = one(sql, [name, view] if view else [name])
        self.assertIsNotNone(job, rows('SELECT job_id, proc_name, hypertable_schema, hypertable_name '
                                       'FROM timescaledb_information.jobs ORDER BY job_id'))
        with connection.cursor() as cursor:
            cursor.execute('CALL run_job(%s)', [job])

    def hour(self, channel_no):
        return rows('SELECT n, sum_v, vmin, vmax, vlast FROM sensors_rollup_1h WHERE channel_no = %s', [channel_no])

    def test_a_recent_late_row_is_taken_in_by_the_hour_policy(self):
        recent = (timezone.now() - timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        insert([(22, recent, 1.0, 1, 0, None, None, None), (22, recent + timedelta(minutes=30), 3.0, 1, 0, None, None, None)])
        self.refresh('sensors_rollup_1h')
        insert([(22, recent + timedelta(minutes=10), 5.0, 1, quality.LATE, None, None, None)])
        self.assertEqual(self.hour(22), [(2, 4.0, 1.0, 3.0, 3.0)])        # below the watermark: as materialized
        self.run_job('policy_refresh_continuous_aggregate', 'sensors_rollup_1h')
        self.assertEqual(self.hour(22), [(3, 9.0, 1.0, 5.0, 3.0)])

    def five(self, channel_no):
        return rows('SELECT bucket, n, sum_v, vmin, vmax, vlast FROM sensors_rollup_5m WHERE channel_no = %s '
                    'ORDER BY bucket', [channel_no])

    def test_a_recent_late_row_is_taken_in_by_the_five_minute_policy(self):
        recent = (timezone.now() - timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        insert([(24, recent, 1.0, 1, 0, None, None, None), (24, recent + timedelta(minutes=3), 3.0, 1, 0, None, None, None),
                (24, recent + timedelta(minutes=7), 4.0, 1, 0, None, None, None)])
        self.refresh('sensors_rollup_5m')
        insert([(24, recent + timedelta(minutes=2), 5.0, 1, quality.LATE, None, None, None)])
        self.assertEqual(self.five(24), [(recent, 2, 4.0, 1.0, 3.0, 3.0),                    # below the watermark: as
                                         (recent + timedelta(minutes=5), 1, 4.0, 4.0, 4.0, 4.0)])     # materialized
        self.run_job('policy_refresh_continuous_aggregate', 'sensors_rollup_5m')
        self.assertEqual(self.five(24), [(recent, 3, 9.0, 1.0, 5.0, 3.0), (recent + timedelta(minutes=5), 1, 4.0, 4.0,
                                                                            4.0, 4.0)])

    def old_row_into_both(self, channel_no, days):
        """A row `days` old written after both rollups were refreshed there: no policy takes it in (it lies before their
        75 days), the daily job takes it into both."""
        early = one(f"SELECT date_trunc('hour', now()) - INTERVAL '{days} days'")
        insert([(channel_no, early, 1.0, 1, 0, None, None, None),
                (channel_no, early + timedelta(minutes=3), 3.0, 1, 0, None, None, None)])
        for view in ('sensors_rollup_5m', 'sensors_rollup_1h'):
            self.refresh(view)
        insert([(channel_no, early + timedelta(minutes=1), 5.0, 1, quality.LATE, None, None, None)])
        for view in ('sensors_rollup_5m', 'sensors_rollup_1h'):
            self.run_job('policy_refresh_continuous_aggregate', view)              # outside their 75 days: no change
        self.assertEqual((self.five(channel_no), self.hour(channel_no)),
                         ([(early, 2, 4.0, 1.0, 3.0, 3.0)], [(2, 4.0, 1.0, 3.0, 3.0)]))
        self.run_job('sensors_refresh_late')
        self.assertEqual((self.five(channel_no), self.hour(channel_no)),
                         ([(early, 3, 9.0, 1.0, 5.0, 3.0)], [(3, 9.0, 1.0, 5.0, 3.0)]))

    def test_a_row_80_days_old_reaches_both_rollups_at_the_late_limit_of_60_days(self):
        # The review of 2026-11-29, F2: with the owner's late limit of 60 days the old job (back to the limit and a day)
        # reached nothing before the 75-day window, and a reading there (written by hand, a stretch left out) stayed
        # out of both rollups for good.
        self.assertEqual(one('SELECT late_limit_days FROM sensors_contract'), 60)
        self.old_row_into_both(25, 80)

    def test_a_row_of_any_age_reaches_both_rollups(self):
        self.old_row_into_both(21, 400)

    def test_a_refresh_over_a_dropped_raw_region_empties_the_rollup_there(self):
        # Why no job may drop raw chunks (sensors/storage.py refuses one that would: README, Sensors, Storage), held on
        # the release everything runs on.
        early = one("SELECT date_trunc('hour', now()) - INTERVAL '400 days'")
        insert([(23, early, 1.0, 1, 0, None, None, None)])
        self.refresh('sensors_rollup_1h')
        self.assertEqual(len(self.hour(23)), 1)
        one("SELECT count(*) FROM drop_chunks('sensors_reading', older_than => %s)", [early + timedelta(days=30)])
        with connection.cursor() as cursor:
            cursor.execute("CALL refresh_continuous_aggregate('sensors_rollup_1h', %s, %s)",
                           [early - timedelta(days=1), early + timedelta(days=1)])
        self.assertEqual(self.hour(23), [])
