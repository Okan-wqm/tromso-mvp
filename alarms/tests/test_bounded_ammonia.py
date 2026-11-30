"""An NH₃ known only within bounds because its salinity is not known (salt added to its water, or sea or brackish water
with none measured: farm/water/read.py `Context._ammonia_within`) is judged on them, and its alarm lives as any NH₃'s
does (review 4 of water-owner-keys, R4-1): raised past the critical limit at every salinity, ended ("returned") once a
newer value is within the limits at every salinity, raised again by a later excursion. The judge's look-back settles
on such a value (judged for the point's fish) instead of reading every sample up to its ceiling."""
from decimal import Decimal
from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase

from farm.models import Tank
from farm.tests.test_derived_fresh import counting
from farm.tests.test_water import WaterTestCase
from farm.water import read as read_water
from farm.water.evaluate import Status

from .. import engine, sources
from ..models import Alarm
from . import ran_clean

NH3 = 'nh3_n_mg_l'
BAD = {'tan_mg_l': '5.000', 'ph': '8.00', 'temperature_c': '15.0'}           # past 0.025 at every salinity
GOOD = {'tan_mg_l': '0.050', 'ph': '8.00', 'temperature_c': '15.0'}          # under 0.0125 at every salinity


class BoundedAmmoniaAlarmTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    def passes(self, *minutes):
        for each in minutes:
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))

    def criticals(self):
        """[(opened in order) its clearance cause or 'open'] of T-01's critical NH₃ alarms."""
        return [alarm.clearance.cause if hasattr(alarm, 'clearance') else 'open'
                for alarm in Alarm.objects.filter(source='water_limit', parameter=NH3, severity='critical')
                .order_by('opened_at')]

    def the_life_of_an_alarm(self, bad=BAD, good=GOOD, exact=False):
        self.sample(self.t1, hours=50, **bad)
        self.passes(-2990, -2989, -2930)
        self.assertEqual(self.criticals(), ['open'])
        if not exact:                              # never its least as a fact (review 5, R5-6): at least, and its range
            summary = Alarm.objects.get(source='water_limit', parameter=NH3, severity='critical').summary
            self.assertRegex(summary, r'NH₃-N at least [0-9.]+ [(]Judged at every value it can have, ')
        self.sample(self.t1, hours=30, **good)
        # (the first bad value stays fresh, and so decides the status, until its temperature ends 24 h after it)
        reading = read_water.unit_water([self.t1], self.now - timedelta(minutes=1500))[self.t1.pk].get(NH3)
        if exact:                                  # its salinity from its conductivity (PSS-78): exact
            self.assertEqual((reading.judged, reading.bounds), (Status.OK, None))
            self.assertIn('worked out from the conductivity (PSS-78)', reading.note)
        else:
            self.assertEqual((reading.judged, reading.inputs_until['salinity_ppt']), (Status.OK, None))   # on its bounds
        self.passes(-1500, -1499, -1440, -1380, -900)
        self.assertEqual(self.criticals(), ['returned'])
        self.sample(self.t1, hours=10, **bad)
        self.passes(-590, -589, -530)
        self.assertEqual(self.criticals(), ['returned', 'open'])

    def test_a_salted_units_alarm_ends_and_a_later_excursion_raises_another(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.the_life_of_an_alarm()

    def test_a_sea_units_alarm_without_a_salinity_ends_and_a_later_excursion_raises_another(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        self.the_life_of_an_alarm()


class MovedTests(SimpleTestCase):
    """Review 5, R5-7 (R4-3): `_moved` of a value within two finite bounds is the range's most severe judgement, moved
    outwards; an NH₃ on its basis alone (no high bound: at least) is moved as the value it is at least, so an OK basis
    at an outlet never holds its unit's level open."""
    ROW = SimpleNamespace(critical_low=None, warning_low=None, warning_high=Decimal('0.0125'),
                          critical_high=Decimal('0.025'))
    RULES = SimpleNamespace(deadband=lambda code: Decimal('0.001'))

    def reading(self, bounds):
        return SimpleNamespace(code=NH3, bounds=bounds, limits=[self.ROW], judged_value=bounds[0])

    def test_a_basis_alone_is_moved_as_the_value_it_is_at_least(self):
        self.assertEqual(sources._moved(self.reading((Decimal('0.0050'), None)), self.RULES), [Status.OK, Status.OK])
        self.assertEqual(sources._moved(self.reading((Decimal('0.0120'), None)), self.RULES),
                         [Status.OK, Status.WARNING])

    def test_a_range_is_moved_outwards_as_its_most_severe(self):
        self.assertEqual(sources._moved(self.reading((Decimal('0.0050'), Decimal('0.0300'))), self.RULES),
                         [Status.CRITICAL])
        self.assertEqual(sources._moved(self.reading((Decimal('0.0050'), Decimal('0.0100'))), self.RULES), [Status.OK])


class BoundedAmmoniaLookBackTests(WaterTestCase):
    def test_the_look_back_settles_on_a_bounded_value(self):
        """Twenty samples at a salted point, the newest OK at every salinity: the look-back reads its first round (two
        candidates) and stops, never every sample up to the ceiling."""
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        for hour in range(20, 0, -1):
            self.sample(self.t1, hours=hour, **GOOD)
        context = read_water.Context([self.mid1], self.now - read_water.WINDOW)
        with counting() as fetched:
            worked = context.worked_at(self.mid1)
        self.assertEqual((sum(fetched), len(worked.found), worked.complete), (2, 2, True))
        self.assertEqual(worked.found[0][1][NH3].bounds[1] < Decimal('0.0125'), True)


class ConductivityAlarmTests(WaterTestCase):
    """Review 5, R5-4 (the coordinator's call): a sea unit whose samples carry their conductivity (about 50 mS/cm) and no
    salinity: the salinity is worked out from the conductivity (PSS-78), a measured one, so its NH₃ is exact and a
    critical NH₃ alarm ends "returned" on a good value (before: at least the basis where the core refuses the lowest
    salinities, never OK, the alarm open until a salinity was typed)."""

    setUp = BoundedAmmoniaAlarmTests.setUp
    passes = BoundedAmmoniaAlarmTests.passes
    criticals = BoundedAmmoniaAlarmTests.criticals
    the_life_of_an_alarm = BoundedAmmoniaAlarmTests.the_life_of_an_alarm

    def test_a_sea_units_alarm_ends_on_an_exact_value_from_its_conductivity(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        conductivity = {'conductivity_25_us_cm': '50000'}
        self.the_life_of_an_alarm({**BAD, **conductivity}, {**GOOD, **conductivity}, exact=True)


class LookBackDecidedForEveryFishTests(WaterTestCase):
    """Review 5, R5-3: the look-back settles on a value known within bounds only where it is decided for EVERY row of the
    fish its point's water concerns (so for any place it stands in for, whatever fish its verdict judges); and, with no
    row at all, nothing is left to judge: it settles (review 5, nit)."""

    def setUp(self):
        super().setUp()
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_type=Tank.WaterType.SALTWATER,
                                                                     water_origin=Tank.WaterOrigin.SEAWATER)

    def bounded_loop_reading(self):
        sample = self.sample(self.loop, hours=1, tan_mg_l='1.000', ph='8.00', temperature_c='15.0')
        context = read_water.Context([self.loop], self.now - read_water.WINDOW)
        return context, context._derived(sample)[1][NH3]

    def test_a_value_decided_for_one_fish_and_across_anothers_limit_is_not_evidence(self):
        from farm.tests.helpers import make_species
        trout = make_species(code='TRT', common_name='Rainbow trout', scientific_name='Oncorhynchus mykiss')
        self.stock(self.t1)
        self.stock(self.t2, species=trout)
        context, reading = self.bounded_loop_reading()
        low, high = reading.bounds
        self.assertGreater(low, Decimal('0.025'))
        self.limit(NH3, critical_high='0.025')                                   # salmon: critical at every salinity
        self.limit(NH3, species=trout, critical_high=str(((low + high) / 2).quantize(Decimal('0.0001'))))
        context = read_water.Context([self.loop], self.now - read_water.WINDOW)
        self.assertEqual(context.bounded_status(context._derived(reading.sample.sample)[1][NH3]), Status.UNEVALUATED)

    def test_with_no_row_to_judge_it_the_look_back_settles(self):
        self.stock(self.t1)                                                       # no NH₃ row
        for hour in range(20, 0, -1):
            self.sample(self.mid1, hours=hour, tan_mg_l='1.000', ph='8.00', temperature_c='15.0')
        context = read_water.Context([self.mid1], self.now - read_water.WINDOW)
        with counting() as fetched:
            context.worked_at(self.mid1)
        self.assertEqual(sum(fetched), 2)
