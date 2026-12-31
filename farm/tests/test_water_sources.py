"""The water's other sources (farm/water/sources.py): live values from a provider (the sensors app registers one; these
tests a fake), resolved per parameter, each on its own, in ONE place (farm/water/read.py `latest`), in the owner's order
(A9, 2026-11-07, which replaced A1):

1. the newest of the point's OWN fresh values, its sensor channels' and its samples', whatever the origin (between two
   channels measured at the same time, the primary before the backup);
2. else, for the middle point of a unit, the newest fresh value of its system (the system's sensor, a sample of its loop);
3. else the newest of what there is, shown stale and used in no calculation.

Every value says where it comes from and how old it is, on the water page, the monitoring card and the Deffeyes window.
Derived values (NH3, the other oxygen unit) need all their inputs from one kind of source: a sensor TAN with sensor pH and
temperature (the oldest input's time), a manual TAN with its own sample's pH and temperature, never a mix. A provider that
fails leaves the manual values and says so."""
import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from core.testing import reads

from .. import withdrawal_gate
from ..models import Batch, StockMovement, StockOperation, WaterMeasurement
from ..stock.read import Presence
from ..water import calculation, read, sources
from ..water.evaluate import Status, is_fresh
from ..water.parameters import get
from .helpers import make_species, point_of
from .test_water import WaterTestCase

D = Decimal
PRIMARY, BACKUP = sources.PRIMARY, sources.BACKUP


@dataclass
class FakeProvider:
    """Values per target, as the sensors app would give them: {(kind, pk): {code: [SensorValue]}}; `history` for
    value_at: {(kind, pk): {code: [SensorValue]}} of every stored value."""
    now_values: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)
    broken: bool = False
    asked: list = field(default_factory=list)

    def latest(self, targets, now):
        self.asked.append(('latest', tuple(sorted(targets, key=str))))
        if self.broken:
            raise RuntimeError('the sensors database is not reachable')
        return {target: self.now_values[target] for target in targets if target in self.now_values}

    def bound(self, targets, code, since, until):
        self.asked.append(('bound', code))
        if self.broken:
            raise RuntimeError('the sensors database is not reachable')
        return {target for target in targets if code in self.history.get(target, {})}

    def value_at(self, targets, code, moment):
        if self.broken:
            raise RuntimeError('the sensors database is not reachable')
        self.asked.append(('value_at', code))
        found = {}
        for target in targets:
            values = [value for value in self.history.get(target, {}).get(code, []) if value.at <= moment]
            if values:
                newest = {}
                for value in sorted(values, key=lambda item: item.at):
                    newest[value.channel_no] = value
                found[target] = list(newest.values())
        return found


class SourcesCase(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.provider = FakeProvider()
        sources.register(self.provider)
        self.addCleanup(sources.unregister, self.provider)

    def value(self, code, value, seconds=10, fresh_for=180, role=PRIMARY, channel_no=1):
        return sources.SensorValue(code=code, value=value, at=self.now - timedelta(seconds=seconds),
                                   fresh_for=fresh_for, role=role, channel_no=channel_no)

    def on(self, target, *values):
        kind = sources.SYSTEM if target is self.ras else sources.POINT
        key = (kind, target.pk)
        for item in values:
            self.provider.now_values.setdefault(key, {}).setdefault(item.code, []).append(item)
            self.provider.history.setdefault(key, {}).setdefault(item.code, []).append(item)

    def latest(self, point=None):
        point = point or self.mid1
        return read.latest([point], now=self.now)[point.pk]


class OrderTests(SourcesCase):
    def test_a_fresh_sensor_on_the_point_beats_a_fresh_manual_value(self):
        self.sample(hours=1, ph='7.10')
        self.on(self.mid1, self.value('ph', 7.4111))
        reading = self.latest().get('ph')
        self.assertEqual(reading.value, D('7.41'))                     # quantized as a manual pH is
        self.assertEqual(reading.sample.origin, read.Origin.SENSOR)
        self.assertEqual(reading.sample.channel_no, 1)
        self.assertEqual(reading.at, self.now - timedelta(seconds=10))

    def test_the_newest_fresh_channel_wins_and_the_primary_only_at_the_same_time(self):
        """A9 (2026-11-07): always the newest; primary before backup only as the tie-breaker at one measurement time."""
        self.on(self.mid1, self.value('ph', 7.0, seconds=600, channel_no=1),
                self.value('ph', 7.2, seconds=5, role=BACKUP, channel_no=2))
        self.assertEqual(self.latest().get('ph').sample.channel_no, 2)       # the primary is stale
        self.on(self.mid1, self.value('ph', 7.3, seconds=20, channel_no=3))
        self.assertEqual(self.latest().get('ph').sample.channel_no, 2)       # both fresh: the backup is newer
        self.on(self.mid1, self.value('ph', 7.4, seconds=5, channel_no=4))
        self.assertEqual(self.latest().get('ph').sample.channel_no, 4)       # the same time: the primary

    def test_the_system_sensor_when_the_unit_has_no_fresh_sensor_of_its_own(self):
        self.on(self.ras, self.value('temperature_c', 9.54))
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.sample.origin), (D('9.5'), read.Origin.SYSTEM_SENSOR))
        self.on(self.mid1, self.value('temperature_c', 10.0, seconds=400, fresh_for=180))      # its own, stale
        self.assertEqual(self.latest().get('temperature_c').sample.origin, read.Origin.SYSTEM_SENSOR)
        self.on(self.mid1, self.value('temperature_c', 10.2, seconds=30, channel_no=5))
        self.assertEqual(self.latest().get('temperature_c').sample.origin, read.Origin.SENSOR)

    def test_the_system_tier_is_for_the_middle_point_only(self):
        inlet = point_of(self.t1, 'inlet')
        self.on(self.ras, self.value('temperature_c', 9.5))
        self.assertIsNone(read.latest([inlet], now=self.now)[inlet.pk].get('temperature_c'))
        # the system's own middle point (its loop) has the system's sensors as its own
        self.assertEqual(self.latest(self.loop).get('temperature_c').sample.origin, read.Origin.SYSTEM_SENSOR)

    def test_a_fresh_manual_value_beats_stale_sensors(self):
        self.sample(hours=2, ph='7.00')
        self.on(self.mid1, self.value('ph', 7.4, seconds=3600, fresh_for=900))
        reading = self.latest().get('ph')
        self.assertEqual((reading.value, reading.sample.origin), (D('7.00'), read.Origin.MANUAL))

    def test_with_nothing_fresh_the_newest_value_is_shown_stale(self):
        self.stock()
        self.limit('temperature_c', warning_high=14)
        self.sample(hours=30, temperature_c='8.0')                          # stale after 24 h
        self.on(self.mid1, self.value('temperature_c', 9.0, seconds=7200, fresh_for=180))
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.status, reading.sample.origin),
                         (D('9.0'), Status.STALE, read.Origin.SENSOR))
        self.on(self.mid1, self.value('temperature_c', 9.1, seconds=40 * 3600, fresh_for=180, channel_no=9))
        self.provider.now_values[(sources.POINT, self.mid1.pk)]['temperature_c'] = [
            self.value('temperature_c', 9.1, seconds=40 * 3600, fresh_for=180)]
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.sample.origin), (D('8.0'), read.Origin.MANUAL))   # newer than it

    def test_each_parameter_is_resolved_on_its_own(self):
        self.sample(hours=3, alkalinity_mg_l='90', salinity_ppt='0', ph='6.9', temperature_c='8')
        self.on(self.mid1, self.value('ph', 7.4))
        self.on(self.ras, self.value('temperature_c', 9.5))
        water = self.latest()
        origins = {code: water.get(code).sample.origin for code in ('ph', 'temperature_c', 'alkalinity_mg_l',
                                                                    'salinity_ppt')}
        # A9: the unit's own fresh temperature (the sample, 3 h) wins over the system's sensor; the pH sensor is newer
        self.assertEqual(origins, {'ph': read.Origin.SENSOR, 'temperature_c': read.Origin.MANUAL,
                                   'alkalinity_mg_l': read.Origin.MANUAL, 'salinity_ppt': read.Origin.MANUAL})
        self.sample(hours=30, point=self.mid2, temperature_c='8')          # T-02: its own value is stale
        self.on(self.ras, self.value('temperature_c', 9.5))
        self.assertEqual(self.latest(self.mid2).get('temperature_c').sample.origin, read.Origin.SYSTEM_SENSOR)

    def test_a_lab_value_says_so(self):
        self.sample(hours=1, source='lab', alkalinity_mg_l='80')
        self.assertEqual(self.latest().get('alkalinity_mg_l').sample.origin, read.Origin.LAB)

    def test_a_failing_provider_leaves_the_manual_values_and_says_so(self):
        self.sample(hours=1, ph='7.00')
        self.provider.broken = True
        water = self.latest()
        self.assertEqual(water.get('ph').value, D('7.00'))
        self.assertTrue(water.sensors_failed)
        self.provider.broken = False
        self.assertFalse(self.latest().sensors_failed)

    def test_one_call_to_the_provider_for_all_points(self):
        read.latest([self.mid1, self.mid2, self.loop], now=self.now)
        self.assertEqual(len([ask for ask in self.provider.asked if ask[0] == 'latest']), 1)


class DerivedTests(SourcesCase):
    def test_sensor_tan_with_sensor_ph_and_temperature_gives_nh3_at_the_oldest_input(self):
        self.on(self.mid1, self.value('tan_mg_l', 1.0, seconds=30, channel_no=1),
                self.value('ph', 7.5, seconds=90, channel_no=2), self.value('temperature_c', 10.0, seconds=10, channel_no=3))
        water = self.latest()
        nh3 = water.get('nh3_n_mg_l')
        self.assertIsNotNone(nh3.value)
        self.assertEqual(nh3.at, self.now - timedelta(seconds=90))
        self.assertTrue(nh3.derived)
        self.assertEqual(nh3.sample.origin, read.Origin.SENSOR)

    def test_a_manual_tan_is_never_mixed_with_a_sensor_ph(self):
        self.sample(hours=1, tan_mg_l='1.000')                  # no pH or temperature in the sample
        self.on(self.mid1, self.value('ph', 7.5), self.value('temperature_c', 10.0, channel_no=2))
        nh3 = self.latest().get('nh3_n_mg_l')
        self.assertIsNone(nh3.value)
        self.assertEqual(nh3.note, 'Needs the pH and the temperature of the same sample.')

    def test_a_sensor_tan_without_fresh_sensor_ph_is_not_worked_out(self):
        self.sample(hours=1, ph='7.5', temperature_c='10')
        self.on(self.mid1, self.value('tan_mg_l', 1.0))
        nh3 = self.latest().get('nh3_n_mg_l')
        self.assertIsNone(nh3.value)

    def test_sensor_oxygen_with_sensor_temperature_gives_the_saturation(self):
        self.sample(hours=1, salinity_ppt='0')
        self.on(self.mid1, self.value('oxygen_mg_l', 10.0, seconds=20), self.value('temperature_c', 10.0, seconds=50,
                                                                                  channel_no=2))
        water = self.latest()
        saturation = water.get('oxygen_saturation_pct')
        self.assertTrue(saturation.derived)
        self.assertEqual(saturation.at, self.now - timedelta(seconds=50))
        self.assertAlmostEqual(float(saturation.value), 100 * 10 / 11.288, delta=0.2)

    def test_the_sensor_value_is_judged_as_a_manual_one(self):
        self.stock()
        self.limit('oxygen_mg_l', critical_low=6, warning_low=7)
        self.on(self.mid1, self.value('oxygen_mg_l', 5.996))
        reading = self.latest().get('oxygen_mg_l')
        self.assertEqual((reading.value, reading.status), (D('6.00'), Status.WARNING))


class FreshnessTests(TestCase):
    # A TestCase: the water's freshness rules are the rows the migrations seed, read without a stand-in (the data-layering
    # audit, M-1), and a TestCase runs before any TransactionTestCase empties its worker's database.

    def test_fresh_for_seconds_overrides_the_parameters_hours(self):
        from datetime import datetime, timezone
        now = datetime(2026, 11, 4, 12, tzinfo=timezone.utc)
        temperature = get('temperature_c')
        self.assertTrue(is_fresh(temperature, now - timedelta(hours=23), now))
        self.assertFalse(is_fresh(temperature, now - timedelta(seconds=181), now, fresh_for=180))
        self.assertTrue(is_fresh(temperature, now - timedelta(seconds=180), now, fresh_for=180))


class SeriesTests(SourcesCase):
    def test_a_unit_s_temperature_at_a_moment_takes_a_fresh_sensor_value(self):
        from ..feeding.temperature import temperature_for
        self.sample(hours=5, temperature_c='8.0')
        self.on(self.mid1, self.value('temperature_c', 9.73, seconds=60))
        found = temperature_for([self.t1], self.now)[self.t1.pk]
        self.assertEqual((found.value_c, found.via, found.fresh), (D('9.7'), read.UNIT, True))

    def test_a_stale_sensor_value_gives_way_to_a_fresh_manual_one(self):
        from ..feeding.temperature import temperature_for
        self.sample(hours=5, temperature_c='8.0')
        self.on(self.mid1, self.value('temperature_c', 9.7, seconds=3600, fresh_for=180))
        found = temperature_for([self.t1], self.now)[self.t1.pk]
        self.assertEqual(found.value_c, D('8.0'))

    def test_the_system_sensor_reaches_the_loop_point(self):
        from ..feeding.temperature import temperature_for
        self.on(self.ras, self.value('temperature_c', 11.04, seconds=30))
        found = temperature_for([self.t1], self.now)[self.t1.pk]
        self.assertEqual((found.value_c, found.via), (D('11.0'), read.SYSTEM))

    def test_no_value_from_after_the_moment(self):
        from ..feeding.temperature import temperature_for
        self.on(self.mid1, self.value('temperature_c', 9.7, seconds=-60))       # a minute after the moment asked
        self.assertIsNone(temperature_for([self.t1], self.now)[self.t1.pk])


class ShownTests(SourcesCase):
    def setUp(self):
        super().setUp()
        # The pages read the clock when they render. Pinned to the test's own moment, a value set 12 s before it is
        # 12 s old however long the machine takes to get there (under load a page rendered late said "20 s ago").
        clock = mock.patch('django.utils.timezone.now', return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.sample(hours=26, alkalinity_mg_l='90', salinity_ppt='0', ph='7.0', temperature_c='8')
        self.on(self.mid1, self.value('ph', 7.41, seconds=12))
        self.on(self.ras, self.value('temperature_c', 9.5, seconds=40))

    def test_the_deffeyes_window_names_each_inputs_origin_and_age(self):
        chart = calculation.chart_of(self.t1, now=self.now)
        origins = {item.field: item.reading.sample.origin for item in chart.inputs if item.reading}
        self.assertEqual(origins, {'ph': read.Origin.SENSOR, 'temperature_c': read.Origin.SYSTEM_SENSOR,
                                   'alkalinity_mg_l': read.Origin.MANUAL, 'salinity_ppt': read.Origin.MANUAL})
        html = text(self.client.get(reverse('farm:water_unit_chart', args=[self.t1.pk])))
        self.assertRegex(html, r'unit sensor #\d+ · 12 s ago')
        self.assertRegex(html, r'system sensor #\d+ · 40 s ago')
        self.assertRegex(html, r'manual · 1.day ago')

    def test_the_water_page_and_the_card_name_the_origin(self):
        self.stock()                                              # an empty unit's card shows no water
        page = text(self.client.get(reverse('farm:water')))
        self.assertRegex(page, r'unit sensor #\d+ · 12 s ago')
        card = text(self.client.get(reverse('monitoring:monitor'), {'occupancy': 'all', 'full': '1'}))
        # A card says the age in bands (monitoring/cards/render.py age_text): 12 s is "10 s ago", 40 s "40 s ago".
        self.assertRegex(card, r'unit sensor #\d+ · 10 s ago')
        self.assertRegex(card, r'system sensor #\d+ · 40 s ago')

    def test_the_origin_and_the_age_are_one_part_under_the_value_everywhere(self):
        """The water page, the Deffeyes window and the card print where a value came from and how old it is through one
        part (farm/_water_source.html): a line of its own under the value, the origin and the age apart, so it breaks
        between the two and never runs into the figure."""
        self.stock()
        part = r'<span class="wq-source"><span class="wq-origin">unit sensor #\d+</span> · <span class="wq-age">{age}</span></span>'
        page = self.client.get(reverse('farm:water')).content.decode()
        self.assertRegex(page, r'7\.41' + part.format(age=r'12 s ago'))
        chart = self.client.get(reverse('farm:water_unit_chart', args=[self.t1.pk])).content.decode()
        self.assertRegex(chart, part.format(age=r'12 s ago'))
        card = self.client.get(reverse('monitoring:monitor'), {'occupancy': 'all', 'full': '1'}).content.decode()
        self.assertRegex(card, r'<dd class="row-sub wq-said">' + part.format(age='10 s ago') + '</dd>')


def text(response):
    """A page's words without its markup."""
    return re.sub(r'<[^>]+>', '', response.content.decode())


class SeriesCostTests(SourcesCase):
    def test_a_series_asks_once_which_places_are_bound_and_never_per_moment_for_the_others(self):
        series = read.Series([self.mid1, self.mid2], 'temperature_c', self.now - timedelta(days=7), self.now, live=True)
        for hours in range(1, 30):
            series.latest(self.mid1.pk, self.now - timedelta(hours=hours), timedelta(days=7))
        self.assertEqual([ask for ask in self.provider.asked if ask[0] != 'latest'], [('bound', 'temperature_c')])
        self.on(self.mid2, self.value('temperature_c', 9.0))
        series = read.Series([self.mid1, self.mid2], 'temperature_c', self.now - timedelta(days=7), self.now, live=True)
        self.assertIsNotNone(series.latest(self.mid2.pk, self.now, timedelta(days=7)))
        self.assertIn(('value_at', 'temperature_c'), self.provider.asked)


class NewestBeforeTests(SourcesCase):
    """The newest sample before a series' own days (`carry`, the ration's temperature: owner amendment A11), however old: found
    point by point from the newest back, never by reading the point's history (the ten-year speed work). Rows, never time."""
    ADDED = 200

    def add_samples(self, days_ago, celsius):
        """ADDED samples a day apart at each of the two middle points, from `days_ago` back."""
        with withdrawal_gate.opened('test fixture: samples of years ago written straight in the database'):
            WaterMeasurement.objects.bulk_create(
                WaterMeasurement(point=point, measured_at=self.now - timedelta(days=days_ago + n), source='manual',
                                 temperature_c=celsius + index)
                for index, point in enumerate((self.mid1, self.mid2)) for n in range(self.ADDED))
        with connection.cursor() as cursor:
            cursor.execute('ANALYZE water_measurements')

    def look(self):
        """({point id: the value found now}, the rows the database read of the samples' chunks)."""
        with reads() as found:
            series = read.Series([self.mid1, self.mid2], 'temperature_c', self.now - timedelta(days=7), self.now, carry=True)
        values = {point.pk: series.latest(point.pk, self.now, None) for point in (self.mid1, self.mid2)}
        return ({pk: (each.at, each.value) for pk, each in values.items()},
                sum(count for table, count in found.reads().items() if table.split('.')[-1].startswith('_hyper_')))

    def test_each_point_has_its_newest_one_and_its_history_is_not_read(self):
        self.add_samples(60, D(10))
        self.look()                         # the planner's first look at fresh indexes reads rows of its own
        found, rows = self.look()
        at = self.now - timedelta(days=60)
        self.assertEqual(found, {self.mid1.pk: (at, D(10)), self.mid2.pk: (at, D(11))})
        self.add_samples(60 + self.ADDED, D(20))
        self.look()
        then, more = self.look()
        self.assertEqual(then, found)
        self.assertLess(more, rows + self.ADDED / 4)

    def test_of_two_of_one_moment_the_one_entered_last(self):
        at = self.now - timedelta(days=30)
        with withdrawal_gate.opened('test fixture: two samples of one moment'):
            for celsius in ('9.0', '8.0'):
                WaterMeasurement.objects.create(point=self.mid1, measured_at=at, source='manual', temperature_c=D(celsius))
        series = read.Series([self.mid1, self.mid2], 'temperature_c', self.now - timedelta(days=7), self.now, carry=True)
        found = series.latest(self.mid1.pk, self.now, None)
        self.assertEqual((found.at, found.value), (at, D('8.0')))
        self.assertIsNone(series.latest(self.mid2.pk, self.now, None))


class NoLimitTests(SourcesCase):
    """What no limit judges, per species and per observation (cross review 2026-11-07): a unit with salmon and lumpfish
    is not judged while the lumpfish have no row, whatever the salmon's row says; the oxygen in mg/L and in % is one
    quantity only within one observation."""

    def test_oxygen_in_two_observations_is_judged_each_by_its_own_unit(self):
        """The reviewer's case: a row on mg/L only; a manual 8.5 mg/L two hours ago without a temperature (no % worked
        out), and a live probe saying 35 % now (no live temperature, so no mg/L worked out exactly): the % is judged by
        the mg/L row on its bounds (review 2 of water-owner-keys, R2-2): at the coldest temperature of the range, in
        fresh water, 35 % is still below 6 mg/L, so it is critical whatever the temperature. Never "no limit" (silent,
        before the coordinator's rule of 2026-11-29) and never only "cannot be evaluated" (a warning, review 2's case)."""
        self.stock()
        self.limit('oxygen_mg_l', critical_low=6)
        self.sample(hours=2, oxygen_mg_l='8.5')
        self.on(self.mid1, self.value('oxygen_saturation_pct', 35))
        water = self.latest()
        percent = water.get('oxygen_saturation_pct')
        self.assertEqual((water.get('oxygen_mg_l').judged, percent.judged), (Status.OK, Status.CRITICAL))
        self.assertEqual((percent.refusal, percent.through.code, percent.through.judged),
                         ('', 'oxygen_mg_l', Status.CRITICAL))
        self.assertEqual(([each.code for each in water.unjudged], [each.code for each in water.unevaluated]), ([], []))

    def test_oxygen_in_one_observation_is_judged_by_either_unit(self):
        self.stock()
        self.limit('oxygen_mg_l', critical_low=6)
        self.sample(hours=2, oxygen_mg_l='8.5', temperature_c='9')     # the % is worked out from this sample
        self.assertNotIn('oxygen_saturation_pct', [each.code for each in self.latest().unjudged])

    def test_a_probes_saturation_is_judged_against_the_mg_l_limit_through_the_solubility(self):
        """The owner's rule (2026-11-07): dissolved oxygen is one quantity for judging. A % with no row of its own is
        worked out to mg/L with the point's fresh temperature (water chemistry's solubility, at the site's pressure)
        and judged by the mg/L row: 35 % at 9 °C is about 4 mg/L, critical below 6, whatever a manual 8.5 mg/L says."""
        self.stock()
        self.limit('oxygen_mg_l', critical_low=6)
        self.sample(hours=2, oxygen_mg_l='8.5')
        self.sample(hours=1, temperature_c='9')
        self.on(self.mid1, self.value('oxygen_saturation_pct', 35))
        water = self.latest()
        percent = water.get('oxygen_saturation_pct')
        self.assertEqual((percent.judged, percent.status, percent.uncovered), (Status.CRITICAL, Status.CRITICAL, ()))
        self.assertEqual(water.get('oxygen_mg_l').judged, Status.OK)               # both values are kept and shown
        self.assertNotIn('oxygen_saturation_pct', [each.code for each in water.unjudged])


class NewestOwnValueTests(SourcesCase):
    """Owner decision A9 (2026-11-07, replaces A1's order): among a unit's OWN fresh values (its point's sensor channels
    and its own samples) the newest by measurement time wins, whatever the origin; only when it has no fresh value of its
    own does the system's newest fresh value stand in (the system's sensor or a sample of its loop); a stale value is
    shown stale and never stands in for a fresh one. One resolver: the latest values and a value at a moment alike."""

    def test_a_manual_value_newer_than_a_fresh_sensor_wins(self):
        self.on(self.mid1, self.value('ph', 7.4, seconds=600, fresh_for=3600))
        self.sample(hours=0, ph='7.10')
        reading = self.latest().get('ph')
        self.assertEqual((reading.value, reading.sample.origin), (D('7.10'), read.Origin.MANUAL))

    def test_a_fresher_sensor_beats_an_older_manual_value(self):
        self.sample(hours=1, ph='7.10')
        self.on(self.mid1, self.value('ph', 7.4, seconds=60, fresh_for=3600))
        self.assertEqual(self.latest().get('ph').sample.origin, read.Origin.SENSOR)

    def test_the_system_stands_in_only_when_the_unit_has_nothing_fresh(self):
        self.on(self.ras, self.value('temperature_c', 9.5, seconds=30))
        self.sample(hours=1, temperature_c='8.0')                         # the unit's own, fresh, older than the system's
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.sample.origin), (D('8.0'), read.Origin.MANUAL))

    def test_a_loop_sample_stands_in_for_a_unit_with_nothing_fresh_and_a_stale_value_never_does(self):
        self.sample(hours=30, temperature_c='7.0')                        # the unit's own, stale after 24 h
        self.sample(point=self.loop, hours=2, temperature_c='10.0')       # the loop's, fresh
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.sample.point), (D('10.0'), self.loop))
        self.assertTrue(reading.fresh(self.now))

    def test_a_value_at_a_moment_follows_the_same_rule(self):
        from ..feeding.temperature import temperature_for
        self.on(self.mid1, self.value('temperature_c', 9.7, seconds=600, fresh_for=3600))
        self.sample(hours=0, temperature_c='8.0')                          # newer than the sensor's
        self.assertEqual(temperature_for([self.t1], self.now)[self.t1.pk].value_c, D('8.0'))


class SpeciesOfOldYearsTests(WaterTestCase):
    """Which fish a value is judged for (read.SpeciesBook), on a unit with a batch of years ago behind it: the stock lines
    before the first day asked about come summed, and a day before it is answered all the same. Rows, never time."""
    DEATHS = 50

    def setUp(self):
        super().setUp()
        self.today = self.now.date()
        self.trout = make_species('RBT', 'Rainbow trout', 'Oncorhynchus mykiss')
        self.came = self.today - timedelta(days=700)                    # a batch that lost ten fish a day until none was left
        with withdrawal_gate.opened('test fixture: a batch of years ago written straight in the database'):
            batch = Batch.objects.create(code='B-2020-900', species=self.trout, input_stage='fry', origin='own_hatchery',
                                         provenance='farmed', input_date=self.came, medicine_before='none', created_by=self.user)
            for n in range(self.DEATHS + 1):
                operation = StockOperation.objects.create(kind='mortality' if n else 'input', created_by=self.user,
                                                          date=self.came + timedelta(days=n))
                StockMovement.objects.create(operation=operation, batch=batch, unit=self.t1, kind=operation.kind,
                                             count_delta=-10 if n else 10 * self.DEATHS, avg_weight_g=None if n else D(50),
                                             reason='disease' if n else '')
        self.stock()                                                    # the salmon there since ten days

    def test_the_lines_before_the_first_day_asked_come_summed(self):
        with reads() as found:
            book = read.SpeciesBook([self.t1.pk], self.now - timedelta(days=30))
            self.assertEqual(book.on(self.t1.pk, self.today), {self.salmon.pk})
            self.assertTrue(book.holds(self.t1.pk, self.today))
        self.assertLessEqual(found.most_returned('stock_movements'), 2)

    def test_a_day_before_the_first_one_asked_is_answered_as_by_the_whole_history(self):
        book, whole = read.SpeciesBook([self.t1.pk], self.now), Presence.of_units([self.t1.pk])
        last = self.came + timedelta(days=self.DEATHS)
        for day, species in ((self.came - timedelta(days=1), set()), (self.came, {self.trout.pk}), (last, {self.trout.pk}),
                             (last + timedelta(days=1), set()), (self.today, {self.salmon.pk})):
            with self.subTest(day=day):
                self.assertEqual(book.on(self.t1.pk, day), species)
                self.assertEqual({book.species[batch_id] for batch_id in whole.batches_in(self.t1.pk, day)}, species)

    def test_the_water_card_reads_no_line_of_the_years_before(self):
        with reads() as found:
            self.unit_water()
        self.assertLessEqual(found.most_returned('stock_movements'), 2)
