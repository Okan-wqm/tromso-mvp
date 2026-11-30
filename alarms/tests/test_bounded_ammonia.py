"""An NH₃ known only within bounds because its salinity is not known (salt added to its water, or sea or brackish water
with none measured: farm/water/read.py `Context._ammonia_within`) is judged on them, and its alarm lives as any NH₃'s
does (review 4 of water-owner-keys, R4-1): raised past the critical limit at every salinity, ended ("returned") once a
newer value is within the limits at every salinity, raised again by a later excursion. The judge's look-back settles
on such a value (judged for the point's fish) instead of reading every sample up to its ceiling."""
from decimal import Decimal
from datetime import timedelta

from farm.models import Tank
from farm.tests.test_derived_fresh import counting
from farm.tests.test_water import WaterTestCase
from farm.water import read as read_water
from farm.water.evaluate import Status

from .. import engine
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

    def the_life_of_an_alarm(self):
        self.sample(self.t1, hours=50, **BAD)
        self.passes(-2990, -2989, -2930)
        self.assertEqual(self.criticals(), ['open'])
        self.sample(self.t1, hours=30, **GOOD)
        # (the first bad value stays fresh, and so decides the status, until its temperature ends 24 h after it)
        reading = read_water.unit_water([self.t1], self.now - timedelta(minutes=1500))[self.t1.pk].get(NH3)
        self.assertEqual((reading.judged, reading.inputs_until['salinity_ppt']), (Status.OK, None))   # on its bounds
        self.passes(-1500, -1499, -1440, -1380, -900)
        self.assertEqual(self.criticals(), ['returned'])
        self.sample(self.t1, hours=10, **BAD)
        self.passes(-590, -589, -530)
        self.assertEqual(self.criticals(), ['returned', 'open'])

    def test_a_salted_units_alarm_ends_and_a_later_excursion_raises_another(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.the_life_of_an_alarm()

    def test_a_sea_units_alarm_without_a_salinity_ends_and_a_later_excursion_raises_another(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        self.the_life_of_an_alarm()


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
