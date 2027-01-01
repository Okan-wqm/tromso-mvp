"""The sensor reads (sensors/read.py) and their pages: the latest value of a channel from its state, the value at a moment
(never one from after it), the segments of a target (a moved sensor gives two), the series of a target and a quantity
on the bucket ladder (raw rows bucketed below five minutes, the five-minute rollup up to an hour, the hour rollup up
to a day, local days on the site's clock across a change of clocks; each rollup tier equal to the raw rows bucket by
bucket, its raw parts one UNION ALL branch each, main's answers), the one look-up of the newest reading at a moment and
its lower time bound (main's answers), exact sums against the stored rows, the primary drawn and the backup only where
the primary has no data, gaps where the spacing is longer than the channel's freshness, manual samples as points, the
chart's SVG, the CSV of what is drawn, the Charts and Live values pages and their right."""
import csv
import io
import json
import random
import re
from datetime import datetime, timedelta, timezone as tz
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import PlatformSettings
from farm.models import Site, System
from farm.tests.helpers import point_of, role
from farm.tests.test_stock import make_unit
from farm.water import services as water_services

from sensors import bindings, chart, read
from sensors.models import ChannelState, Device
from sensors.quality import BAD_MASK

from . import SensorsCase, make_channel

READER = ('view_reading',)


def insert(channel_no, rows):
    """(ts, value[, n, quality, run_sum, run_min, run_max]) rows."""
    defaults = (None, None, 1, 0, None, None, None)
    full = [(channel_no, *row, *defaults[len(row):]) for row in rows]
    with connection.cursor() as cursor:
        cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value, n, quality, run_sum, run_min, run_max) '
                           'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)', full)


class ReadCase(SensorsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ras = System.objects.create(name='RAS 1', code='R1', site=cls.site, production_department=cls.hall)
        cls.t1 = make_unit('T-01', cls.hall, system=cls.ras)
        cls.t2 = make_unit('T-02', cls.hall, system=cls.ras)
        cls.mid1, cls.mid2 = point_of(cls.t1), point_of(cls.t2)
        cls.start = datetime(2026, 10, 1, tzinfo=tz.utc)
        cls.temp = cls.channel                                   # temperature, heartbeat 60 s, fresh 180 s
        bindings.move(cls.user, cls.temp, point=cls.mid1, at=cls.start)


class LatestTests(ReadCase):
    def test_the_state_gives_the_value_and_its_freshness(self):
        now = timezone.now()
        ChannelState.objects.create(channel_no=self.temp.channel_no, last_value=9.5, last_value_ts=now - timedelta(
            seconds=30), last_good_at=now - timedelta(seconds=30), last_seen_at=now - timedelta(seconds=2))
        state = read.latest([self.temp.channel_no], now)[self.temp.channel_no]
        self.assertEqual((state.value, state.fresh), (9.5, True))
        stale = read.latest([self.temp.channel_no], now + timedelta(seconds=200))[self.temp.channel_no]
        self.assertFalse(stale.fresh)

    def test_a_replayed_backlog_is_not_fresh_because_it_was_received_now(self):
        now = timezone.now()
        ChannelState.objects.create(channel_no=self.temp.channel_no, last_value=9.5, last_value_ts=now - timedelta(hours=2),
                                    last_good_at=now - timedelta(seconds=1), last_seen_at=now)
        self.assertFalse(read.latest([self.temp.channel_no], now)[self.temp.channel_no].fresh)

    def test_a_channel_with_no_value_yet_is_said_so(self):
        state = read.latest([self.temp.channel_no], timezone.now())[self.temp.channel_no]
        self.assertIsNone(state.value)
        self.assertFalse(state.fresh)


class ValueAtTests(ReadCase):
    def test_the_newest_clean_value_at_or_before_the_moment_never_after(self):
        moment = self.start + timedelta(hours=1)
        insert(self.temp.channel_no, [(moment - timedelta(minutes=5), 9.0), (moment, 9.2), (moment + timedelta(seconds=1),
                                                                                               9.9)])
        self.assertEqual(read.value_at(self.temp.channel_no, moment), (moment, 9.2))
        self.assertEqual(read.value_at(self.temp.channel_no, moment - timedelta(seconds=1))[1], 9.0)
        self.assertIsNone(read.value_at(self.temp.channel_no, self.start - timedelta(days=1)))

    def test_a_bad_reading_is_skipped(self):
        moment = self.start + timedelta(hours=1)
        insert(self.temp.channel_no, [(moment - timedelta(minutes=5), 9.0), (moment, 50.0, 1, 16)])
        self.assertEqual(read.value_at(self.temp.channel_no, moment)[1], 9.0)


def newest_as_main_asked_it(channel_no, moment, floor, ceiling):
    """The newest clean reading at or before a moment as main (05ae9a70) asked it, one look-up with no time envelope
    (value_at with the floor and ceiling of sensors/provider.py's values_at): the oracle of `read.newest`."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT ts, value FROM sensors_reading WHERE channel_no = %s AND ts <= %s '
                       'AND (%s::timestamptz IS NULL OR ts >= %s) AND (%s::timestamptz IS NULL OR ts < %s) '
                       f'AND (quality & {BAD_MASK}) = 0 ORDER BY ts DESC LIMIT 1',
                       [channel_no, moment, floor, floor, ceiling, ceiling])
        row = cursor.fetchone()
    return (row[0], row[1]) if row else None


def chunks_planned(sql):
    """The readings' chunks a statement's plan holds (EXPLAIN, not run): the ones planning did not leave out."""
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN (FORMAT JSON) ' + sql)
        plan = cursor.fetchone()[0]
    plan = json.loads(plan) if isinstance(plan, str) else plan
    found, nodes = set(), [plan[0]['Plan']]
    while nodes:
        node = nodes.pop()
        nodes.extend(node.get('Plans', []))
        if node.get('Relation Name', '').startswith('_hyper_'):
            found.add(node['Relation Name'])
    return found


def readings_statements(queries):
    return [query['sql'] for query in queries if 'sensors_reading' in query['sql']]


class NewestTests(ReadCase):
    """THE look-up of the newest reading at or before a moment (`read.newest`; the sensor-tiers consensus, B.3): a lower
    time bound in every statement, so planning leaves out the chunks before it (523 chunks cost 1.2 s of planning a
    fresh session without one), and the answers main gave without it, the probe's border and a reading beyond it
    included."""

    def test_planning_leaves_out_every_chunk_before_the_probe(self):
        insert(self.temp.channel_no, [(self.start - timedelta(days=day, hours=1), 9.0 + day / 100) for day in range(70)])
        moment = self.start
        with CaptureQueriesContext(connection) as queries:
            found = read.value_at(self.temp.channel_no, moment)
        self.assertEqual(found, (self.start - timedelta(hours=1), 9.0))
        (statement,) = readings_statements(queries)
        self.assertLessEqual(len(chunks_planned(statement)), 2)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(newest_as_main_asked_it(self.temp.channel_no, moment, None, None), found)
        self.assertGreaterEqual(len(chunks_planned(readings_statements(queries)[0])), 10)    # main's: every chunk before

    def test_a_reading_beyond_the_probe_is_found_by_a_second_statement_down_to_the_floor(self):
        old = self.start - read.PROBE - timedelta(days=23)
        insert(self.temp.channel_no, [(old, 8.5), (old - timedelta(days=40), 8.0)])
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(read.value_at(self.temp.channel_no, self.start), (old, 8.5))
        self.assertEqual(len(readings_statements(queries)), 2)
        self.assertEqual(read.value_at(self.temp.channel_no, self.start, since=old), (old, 8.5))
        self.assertIsNone(read.value_at(self.temp.channel_no, self.start, since=old + timedelta(microseconds=1)))
        with CaptureQueriesContext(connection) as queries:     # a floor inside the probe: one statement, nothing more
            self.assertIsNone(read.value_at(self.temp.channel_no, self.start, since=self.start - timedelta(days=1)))
        self.assertEqual(len(readings_statements(queries)), 1)

    def test_moments_far_apart_are_asked_a_stretch_at_a_time(self):
        """Look-ups over most of a year: no statement is planned over the chunks between the oldest and the newest of them."""
        insert(self.temp.channel_no, [(self.start - timedelta(days=day, hours=1), 9.0 + day / 1000) for day in range(300)])
        lookups = [(self.temp.channel_no, self.start - timedelta(days=day), None, None) for day in range(0, 300, 5)]
        with CaptureQueriesContext(connection) as queries:
            found = read.newest(lookups)
        self.assertEqual(found, {index: (moment - timedelta(hours=1), 9.0 + day / 1000)
                                 for index, (day, (_no, moment, _floor, _ceiling)) in enumerate(zip(range(0, 300, 5), lookups))})
        asked = readings_statements(queries)
        self.assertGreater(len(asked), 5)
        self.assertLessEqual(max(len(chunks_planned(statement)) for statement in asked), 7)
        with CaptureQueriesContext(connection) as queries:
            read.newest(lookups[:6])
        self.assertEqual(len(readings_statements(queries)), 1)           # a month of moments: one statement

    def test_every_answer_is_mains_at_the_probes_border_floors_ceilings_and_bad_readings(self):
        other = make_channel(self.device, 'temperature_c', code='T-2')
        rng = random.Random(20261129)
        stored = {}
        for channel in (self.temp, other):
            for _n in range(150):
                at = self.start - timedelta(microseconds=rng.randrange(0, 100 * 86400 * 10 ** 6))
                stored[(channel.channel_no, at)] = (round(rng.uniform(5, 15), 2), rng.choice([0, 0, 0, 1, 8, 16, 64]))
        with connection.cursor() as cursor:
            cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value, quality) VALUES (%s, %s, %s, %s)',
                               [(number, at, value, flags) for (number, at), (value, flags) in stored.items()])
        times = sorted(at for _number, at in stored)
        lookups = []
        for _n in range(300):
            number = rng.choice([self.temp.channel_no, other.channel_no])
            moment = rng.choice([rng.choice(times), rng.choice(times) + read.PROBE,          # at a reading, its border
                                 self.start - timedelta(seconds=rng.randrange(0, 110 * 86400))])
            floor = rng.choice([None, moment - read.PROBE, rng.choice(times),
                                moment - timedelta(seconds=rng.randrange(0, 60 * 86400))])
            ceiling = rng.choice([None, None, rng.choice(times), moment + timedelta(seconds=1)])
            lookups.append((number, moment, floor, ceiling))
        with CaptureQueriesContext(connection) as queries:
            found = read.newest(lookups)
        self.assertLessEqual(len(readings_statements(queries)), 9)      # 110 days: four stretches near, four further, one without a floor
        wanted = {index: newest_as_main_asked_it(*lookup) for index, lookup in enumerate(lookups)}
        self.assertEqual(found, {index: row for index, row in wanted.items() if row is not None})
        self.assertGreater(len(found), 100)
        self.assertTrue(any(row[0] < lookups[index][1] - read.PROBE for index, row in found.items()))  # beyond probes
        self.assertEqual(read.newest([]), {})


class SegmentTests(ReadCase):
    def test_a_moved_sensor_gives_each_unit_its_own_time(self):
        moved = self.start + timedelta(days=2)
        bindings.move(self.user, self.temp, point=self.mid2, at=moved)
        end = self.start + timedelta(days=4)
        first = read.segments(self.t1, 'temperature_c', self.start, end)
        second = read.segments(self.t2, 'temperature_c', self.start, end)
        self.assertEqual([(s.channel_no, s.start, s.end) for s in first], [(self.temp.channel_no, self.start, moved)])
        self.assertEqual([(s.channel_no, s.start, s.end) for s in second], [(self.temp.channel_no, moved, end)])

    def test_a_unit_has_its_points_segments_before_its_systems(self):
        system_probe = make_channel(self.device, 'temperature_c', code='T-SYS')
        bindings.move(self.user, system_probe, system=self.ras, at=self.start)
        found = read.segments(self.t1, 'temperature_c', self.start, self.start + timedelta(days=1))
        self.assertEqual([s.origin for s in found], ['sensor', 'system_sensor'])


class SeriesTests(ReadCase):
    def setUp(self):
        # Two hours, one row a minute standing for 60 messages of a second each; one bad row.
        rows = []
        for minute in range(120):
            moment = self.start + timedelta(minutes=minute, seconds=59)
            value = 9 + (minute % 7) * 0.1
            rows.append((moment, value, 60, 0, value * 60 - 0.3, value - 0.2, value + 0.1))
        rows.append((self.start + timedelta(minutes=30, seconds=30), 40.0, 1, 16))
        insert(self.temp.channel_no, rows)
        self.rows = rows[:-1]

    def test_the_tier_follows_the_bucket_width(self):
        for hours, tier in ((1, 'raw'), (10, 'raw'), (11, '5m'), (24, '5m'), (24 * 12, '5m'), (24 * 13, '1h'),
                            (24 * 30, '1h'), (24 * 400, 'day')):
            with self.subTest(hours=hours):
                found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=hours))
                self.assertEqual(found.tier, tier)
                self.assertLessEqual(len(found.buckets), read.MAX_POINTS)

    def test_the_sums_are_exact_against_the_stored_rows(self):
        found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=2), max_points=4)
        self.assertEqual(found.width, timedelta(minutes=30))
        total_n = sum(bucket.n for bucket in found.buckets)
        self.assertEqual(total_n, 120 * 60)
        first = found.buckets[0]
        rows = [row for row in self.rows if row[0] < self.start + timedelta(minutes=30)]
        self.assertAlmostEqual(first.avg, sum(row[4] for row in rows) / sum(row[2] for row in rows), places=9)
        self.assertAlmostEqual(first.vmin, min(row[5] for row in rows), places=9)
        self.assertAlmostEqual(first.vmax, max(row[6] for row in rows), places=9)

    def test_an_empty_range_is_said_to_be_empty(self):
        found = read.series(self.t1, 'temperature_c', self.start - timedelta(days=3), self.start - timedelta(days=2))
        self.assertEqual(found.buckets, [])
        self.assertTrue(found.empty)

    def test_a_range_that_ends_before_it_starts_is_refused(self):
        with self.assertRaises(ValueError):
            read.series(self.t1, 'temperature_c', self.start, self.start)

    def test_a_gap_longer_than_the_freshness_is_shown_and_never_filled(self):
        later = self.start + timedelta(hours=3)
        insert(self.temp.channel_no, [(later, 9.0), (later + timedelta(minutes=1), 9.1)])
        found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=4), max_points=2000)
        gaps = [(start, end) for start, end in found.gaps if start >= self.start + timedelta(hours=1)]
        self.assertEqual(gaps[0], (self.start + timedelta(minutes=119, seconds=59), later))
        self.assertFalse([b for b in found.buckets if self.start + timedelta(hours=2) <= b.start < later])

    def test_the_backup_fills_only_where_the_primary_has_no_data(self):
        backup = make_channel(self.device, 'temperature_c', code='T-BACKUP')
        bindings.move(self.user, backup, point=self.mid1, at=self.start, role='backup')
        insert(backup.channel_no, [(self.start + timedelta(minutes=10), 1.0), (self.start + timedelta(hours=2, minutes=10),
                                                                              2.0)])
        found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=3), max_points=18)
        by_start = {bucket.start: bucket for bucket in found.buckets}
        self.assertEqual(by_start[self.start].channel_no, self.temp.channel_no)
        self.assertEqual(by_start[self.start + timedelta(hours=2)].channel_no, backup.channel_no)
        self.assertEqual(by_start[self.start + timedelta(hours=2)].role, 'backup')

    def test_a_moved_sensor_splits_its_series(self):
        moved = self.start + timedelta(hours=1)
        bindings.move(self.user, self.temp, point=self.mid2, at=moved)
        first = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=2), max_points=120)
        second = read.series(self.t2, 'temperature_c', self.start, self.start + timedelta(hours=2), max_points=120)
        self.assertTrue(all(bucket.start < moved for bucket in first.buckets))
        self.assertTrue(all(bucket.start >= moved for bucket in second.buckets))
        self.assertEqual(len(first.buckets) + len(second.buckets), 120)
        self.assertIn(moved, [marker.at for marker in second.markers])

    def test_manual_samples_are_drawn_as_points(self):
        water_services.record(self.user, point=self.mid1, measured_at=timezone.now() - timedelta(hours=1),
                              source='manual', values={'temperature_c': Decimal('8.5')})
        now = timezone.now()
        found = read.series(self.t1, 'temperature_c', now - timedelta(hours=6), now)
        self.assertEqual([float(each.value) for each in found.samples], [8.5])


def hours_of_as_main_had_it(segment):
    """`read.hours_of` as main (05ae9a70) wrote it, verbatim: the oracle of `read.parts_of` by hours."""
    hour = lambda moment: moment.astimezone(tz.utc).replace(minute=0, second=0, microsecond=0)  # noqa: E731
    first = hour(segment.start)
    if first < segment.start:
        first += timedelta(hours=1)
    last = hour(segment.end)
    if last <= first:
        cut = min(first, segment.end)
        return (first, first), [(start, end) for start, end in ((segment.start, cut), (cut, segment.end)) if start < end]
    return (first, last), [(start, end) for start, end in ((segment.start, first), (last, segment.end)) if start < end]


def rows_of(segment, width, tier, zone):
    """(start, n, sum, min, max, first, last) of each bucket of one stay (`read.place_rows`)."""
    return [row[:7] for row in read.place_rows([segment], width, tier, zone)[0]]


def chart_rows_as_main_asked_it(segment, width, tier, zone):
    """One stay's buckets (`rows_of`) on the hour tiers as main (05ae9a70) asked them, verbatim: the raw parts of the hours as one branch
    of two ranges joined by OR (planned against every chunk: the sensor-tiers panel's A7). The oracle of the UNION ALL."""
    clean = f'(quality & {BAD_MASK}) = 0'
    local = [zone.key] if tier == read.LOCAL_DAY else []
    on = ', %s' if tier == read.LOCAL_DAY else ''
    (first, last), parts = hours_of_as_main_had_it(segment)
    parts = (parts + [(segment.start, segment.start)] * 2)[:2]
    sql = (f'SELECT b, sum(n)::bigint, sum(s ORDER BY f, s), min(lo), max(hi), min(f), max(l) FROM ('
           f'SELECT time_bucket(%s, bucket{on}) AS b, n, sum_v AS s, vmin AS lo, vmax AS hi, first_ts AS f, '
           f'last_ts AS l FROM sensors_rollup_1h WHERE channel_no = %s AND bucket >= %s AND bucket < %s '
           f'UNION ALL SELECT time_bucket(%s, ts{on}), n, coalesce(run_sum, value), coalesce(run_min, value), '
           f'coalesce(run_max, value), ts, ts FROM sensors_reading WHERE channel_no = %s AND {clean} '
           f'AND ((ts >= %s AND ts < %s) OR (ts >= %s AND ts < %s))) parts GROUP BY b ORDER BY b')
    params = [width, *local, segment.channel_no, first, last, width, *local, segment.channel_no, *parts[0], *parts[1]]
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


class DenseCase(ReadCase):
    """Six hours of a row every ten seconds, with bad readings, runs and a gap of 40 minutes; the probe moved from T-01 to
    T-02 inside a five-minute bucket and an hour."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.moved = cls.start + timedelta(hours=2, minutes=32, seconds=30)
        bindings.move(cls.user, cls.temp, point=cls.mid2, at=cls.moved)

    def setUp(self):
        found = []
        for step in range(6 * 360):                                              # six hours, a row every 10 s
            at = self.start + timedelta(seconds=7 + 10 * step)
            if timedelta(hours=4) <= at - self.start < timedelta(hours=4, minutes=40):
                continue                                                         # a gap of 40 minutes
            value = round(9 + ((step * 37) % 101) / 50, 3)
            if step % 11 == 0:
                found.append((at, 30.0, 1, 16))                                   # bad: out of range
            elif step % 5 == 0:
                found.append((at, value, 3, 0, value * 3 - 0.01, value - 0.2, value + 0.3))   # a run of three
            else:
                found.append((at, value))
        insert(self.temp.channel_no, found)


class HourPartTests(DenseCase):
    """The hour tiers' parts of an hour, now one branch each with its own constant bounds (UNION ALL; the sensor-tiers
    consensus, B.3), give exactly what main's two ranges joined by OR gave, and its hours' parts are main's."""

    def test_the_hour_tiers_parts_as_union_all_give_what_mains_or_gave(self):
        Site.objects.filter(pk=self.site.pk).update(timezone='Europe/Oslo')
        for target in (self.t1, self.t2, self.mid1, self.mid2):
            target = type(target).objects.get(pk=target.pk)
            zone = read.zone_for(target)
            for start, end in ((self.start + timedelta(minutes=13), self.start + timedelta(hours=5, minutes=51)),
                               (self.start - timedelta(days=2), self.start + timedelta(days=9, minutes=7)),
                               (self.start + timedelta(hours=2, minutes=40), self.start + timedelta(hours=2, minutes=50))):
                for segment in read.segments(target, 'temperature_c', start, end):
                    self.assertEqual(read.parts_of(segment), hours_of_as_main_had_it(segment))
                    for width, tier in ((timedelta(hours=1), read.ROLLUP_1H), (timedelta(hours=3), read.ROLLUP_1H),
                                        (timedelta(days=1), read.LOCAL_DAY)):
                        with self.subTest(target=str(target), segment=(segment.start, segment.end), width=width):
                            self.assertEqual(rows_of(segment, width, tier, zone),
                                             chart_rows_as_main_asked_it(segment, width, tier, zone))


class RollupTierTests(DenseCase):
    """The five-minute rollup's tier (sensors 0019; the sensor-tiers consensus, B.4) gives the buckets the readings give,
    bucket by bucket: the messages, lowest, highest, first and last time exactly, the sum to rounding (it adds the same
    values in another grouping), at a window's edges off the five-minute border, at a move inside a five-minute bucket,
    across bad readings, runs, a gap and a channel with no readings."""

    def assert_same(self, raw, rolled):
        self.assertEqual([(b, n, low, high, first, last) for b, n, _total, low, high, first, last in rolled],
                         [(b, n, low, high, first, last) for b, n, _total, low, high, first, last in raw])
        for (_b, _n, total, *_rest), (_b2, _n2, wanted, *_rest2) in zip(rolled, raw):
            self.assertAlmostEqual(total, wanted, places=6)

    def test_the_five_minute_tier_gives_the_readings_buckets(self):
        window = (self.start + timedelta(minutes=3, seconds=10), self.start + timedelta(hours=5, minutes=47, seconds=50))
        seen = 0
        for target in (self.t1, self.t2, self.mid1, self.mid2):
            zone = read.zone_for(target)
            for segment in read.segments(target, 'temperature_c', *window):
                for minutes in (5, 15, 30):
                    with self.subTest(target=str(target), segment=(segment.start, segment.end), minutes=minutes):
                        width = timedelta(minutes=minutes)
                        raw = rows_of(segment, width, read.RAW, zone)
                        self.assertTrue(raw)
                        self.assert_same(raw, rows_of(segment, width, read.ROLLUP_5M, zone))
                        seen += 1
        self.assertEqual(seen, 12)                                # each unit's and point's stay, three widths each

    def test_a_chart_of_a_day_reads_the_five_minute_rollup_and_counts_every_message(self):
        chart_ = read.series(self.mid1, 'temperature_c', self.start, self.start + timedelta(days=1))
        self.assertEqual((chart_.tier, chart_.width), (read.ROLLUP_5M, timedelta(minutes=5)))
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT sum(n) FROM sensors_reading WHERE channel_no = %s AND ts < %s '
                           f'AND (quality & {BAD_MASK}) = 0', [self.temp.channel_no, self.moved])
            wanted = cursor.fetchone()[0]
        self.assertEqual(sum(bucket.n for bucket in chart_.buckets), wanted)
        self.assertFalse([bucket for bucket in chart_.buckets if bucket.start >= self.moved])

    def test_the_five_minutes_that_hold_a_move_are_shared_by_the_two_places(self):
        bucket = read._start_of(self.moved, timedelta(minutes=5))
        self.assertNotEqual(bucket, self.moved)
        end = self.start + timedelta(hours=6)
        first = read.series(self.mid1, 'temperature_c', self.start, end, max_points=72)
        second = read.series(self.mid2, 'temperature_c', self.start, end, max_points=72)
        self.assertEqual((first.tier, first.width), (read.ROLLUP_5M, timedelta(minutes=5)))
        before = {item.start: item for item in first.buckets}[bucket]
        after = {item.start: item for item in second.buckets}[bucket]
        self.assertLess(before.last_ts, self.moved)
        self.assertGreaterEqual(after.first_ts, self.moved)
        with connection.cursor() as cursor:
            cursor.execute('SELECT n FROM sensors_rollup_5m WHERE channel_no = %s AND bucket = %s',
                           [self.temp.channel_no, bucket])
            self.assertEqual(before.n + after.n, cursor.fetchone()[0])

    def test_a_channel_with_no_readings_has_no_buckets_on_any_tier(self):
        silent = make_channel(self.device, 'ph', code='PH-SILENT')
        bindings.move(self.user, silent, point=self.mid1, at=self.start)
        for days in (1, 30, 400):
            with self.subTest(days=days):
                found = read.series(self.mid1, 'ph', self.start, self.start + timedelta(days=days))
                self.assertEqual(found.buckets, [])



class LocalDayTests(ReadCase):
    def test_days_are_the_sites_days_across_a_change_of_clocks(self):
        Site.objects.filter(pk=self.site.pk).update(timezone='Europe/Oslo')
        oslo = ZoneInfo('Europe/Oslo')
        # 2026-10-25: the clocks go back in Oslo, a day of 25 hours.
        day = datetime(2026, 10, 25, tzinfo=oslo)
        rows = [(day.astimezone(tz.utc) + timedelta(hours=hour), 9.0) for hour in range(25)]     # absolute hours
        rows += [(datetime(2026, 10, 26, 0, 30, tzinfo=oslo), 9.0)]
        insert(self.temp.channel_no, rows)
        unit = type(self.t1).objects.select_related('production_department__site').get(pk=self.t1.pk)
        found = read.series(unit, 'temperature_c', datetime(2026, 9, 1, tzinfo=tz.utc),
                            datetime(2027, 11, 1, tzinfo=tz.utc))
        self.assertEqual(found.tier, 'day')
        days = {bucket.start.astimezone(oslo).date(): bucket.n for bucket in found.buckets}
        self.assertEqual(days[day.date()], 25)
        self.assertEqual(days[datetime(2026, 10, 26).date()], 1)


class ChartTests(ReadCase):
    def test_the_svg_names_its_tier_shades_gaps_and_escapes_text(self):
        insert(self.temp.channel_no, [(self.start + timedelta(minutes=1), 9.0), (self.start + timedelta(hours=1), 9.5)])
        found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=2), max_points=120)
        svg = chart.draw(found, title='<T-01>')
        self.assertIn('&lt;T-01&gt;', svg)
        self.assertIn('class="chart-gap"', svg)
        self.assertIn('class="chart-point"', svg)                    # each value stands alone: a dot, no line
        self.assertIn('data-tier="raw"', svg)

    def test_a_value_with_a_gap_on_both_sides_is_drawn_as_a_dot(self):
        """FPG-2: a line and a band of one point draw nothing, so a critical value between two gaps was on no chart."""
        minutes = [*range(10), 50, *range(90, 100)]
        insert(self.temp.channel_no, [(self.start + timedelta(minutes=each), 6.2 if each == 50 else 9.0) for each in minutes])
        found = read.series(self.t1, 'temperature_c', self.start, self.start + timedelta(hours=2), max_points=120)
        svg = chart.draw(found, title='T-01')
        self.assertEqual((svg.count('class="chart-point"'), svg.count('class="chart-line"')), (1, 2))
        self.assertEqual(svg.count('<rect class="chart-band"'), 1)
        for points in re.findall(r'<(?:polyline|polygon)[^>]* points="([^"]*)"', svg):
            self.assertGreater(len(points.split()), 1)

    def test_an_empty_chart_says_so(self):
        found = read.series(self.t1, 'temperature_c', self.start - timedelta(days=3), self.start - timedelta(days=2))
        self.assertIn('No sensor values in this time', chart.draw(found, title='T-01'))


class PageTests(ReadCase):
    def setUp(self):
        insert(self.temp.channel_no, [(self.start + timedelta(minutes=minute), 9 + minute / 100) for minute in range(60)])
        self.reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        self.reader.groups.add(role('Reader', *READER, 'view_tank'))
        self.client.force_login(self.reader)

    def query(self, **extra):
        return {'target': f'unit:{self.t1.pk}', 'quantity': 'temperature_c', 'start': '2026-10-01T00:00',
                'end': '2026-10-01T02:00', **extra}

    def test_the_charts_page_draws_the_chart_and_its_csv_is_what_is_drawn(self):
        page = self.client.get(reverse('sensors:charts'), self.query())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '<svg')
        drawn = page.context['chart']
        rows = list(csv.reader(io.StringIO(self.client.get(reverse('sensors:chart_csv'), self.query()).content.decode())))
        self.assertEqual(rows[0], ['start', 'end', 'average', 'lowest', 'highest', 'messages', 'channel', 'role',
                                   'source'])
        self.assertEqual(len(rows) - 1, len(drawn.buckets))
        self.assertEqual(sum(int(row[5]) for row in rows[1:]), 60)

    def test_a_bad_query_is_said_not_drawn(self):
        page = self.client.get(reverse('sensors:charts'), self.query(end='2026-09-01T00:00'))
        self.assertContains(page, 'The end comes after the start.')
        self.assertIsNone(page.context['chart'])

    def test_the_live_values_page_lists_the_channels_with_age_and_state(self):
        now = timezone.now()
        ChannelState.objects.create(channel_no=self.temp.channel_no, last_value=9.5, last_value_ts=now - timedelta(
            seconds=20), last_good_at=now - timedelta(seconds=20))
        page = self.client.get(reverse('sensors:live'))
        self.assertContains(page, 'TEMPERATURE-C')
        self.assertContains(page, '9.5')
        self.assertContains(page, 'Fresh')

    def test_the_live_values_are_said_at_their_quantitys_precision(self):
        """One rule for a value: a quantity's own decimals (a water parameter's, farm/water/parameters.py), as the water
        pages say it: 13.0 and 45.4, never 13 beside 45.400 in one column."""
        now = timezone.now()
        nitrate = make_channel(self.device, 'nitrate_n_mg_l')
        conductivity = make_channel(self.device, 'conductivity_us_cm')
        for channel, value in ((self.temp, 13.0), (nitrate, 45.4), (conductivity, 1520.0)):
            ChannelState.objects.create(channel_no=channel.channel_no, last_value=value, last_value_ts=now,
                                        last_good_at=now)
        page = self.client.get(reverse('sensors:live')).content.decode()
        values = re.findall(r'<td class="num">([^<]*)</td>', page)
        self.assertEqual(sorted(values), sorted(['13.0', '45.4', '1,520']))

    def test_reading_needs_its_right(self):
        other = get_user_model().objects.create_user('other', 'other@example.com', 'x')
        self.client.force_login(other)
        for name in ('sensors:charts', 'sensors:chart_csv', 'sensors:live'):
            self.assertEqual(self.client.get(reverse(name), self.query()).status_code, 403, name)

    def test_the_window_fragment_charts_every_bound_quantity_of_a_unit(self):
        page = self.client.get(reverse('sensors:target_charts'), {'target': f'unit:{self.t1.pk}', 'range': '2y'})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Temperature (°C)')
        self.assertContains(page, '<svg')


class DeviceStatusTests(ReadCase):
    def test_a_device_is_offline_after_three_intervals_without_a_message(self):
        from sensors.models import DeviceState
        now = timezone.now()
        DeviceState.objects.create(device_id=self.device.pk, last_message_at=now - timedelta(seconds=2))
        status = read.device_status([self.device], now)[self.device.pk]
        self.assertTrue(status.online)
        Device.objects.filter(pk=self.device.pk).update(expected_interval_s=1)
        self.assertFalse(read.device_status([self.device], now + timedelta(seconds=5))[self.device.pk].online)
        # how many it may miss is the platform owner's (XCK-10)
        PlatformSettings.objects.update(device_offline_intervals=7)
        self.assertTrue(read.device_status([self.device], now + timedelta(seconds=5))[self.device.pk].online)
        self.assertFalse(read.device_status([self.device], now + timedelta(seconds=6))[self.device.pk].online)
