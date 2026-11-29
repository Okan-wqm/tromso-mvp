"""Fresh water with salt added is never assumed salt free (owner decision of 2026-11-29; review 1 of water-tank-owner,
F3): with salt in it, 0 is wrong. Where no salinity is measured, the salinity assumed is none (`read.assumed_salinity`,
the one rule for points and units alike, by the units a value concerns), so every value that needs one is refused, as
in sea and brackish water: the other oxygen unit and the NH₃ "cannot be evaluated", the reason saying the salinity
must be measured, and the NH₃'s refusal is the alarm system's "cannot be evaluated" warning on the unit. With a measured
salinity everything is worked out and judged."""
from datetime import timedelta
from decimal import Decimal

from alarms import engine
from alarms.models import Alarm
from alarms.tests import ran_clean

from ..models import Tank
from ..water import messages, read
from ..water.evaluate import Status
from .test_water import WaterTestCase

D = Decimal
NH3, OXYGEN_PCT = 'nh3_n_mg_l', 'oxygen_saturation_pct'
SAMPLE = {'oxygen_mg_l': '9.00', 'temperature_c': '12.0', 'tan_mg_l': '0.500', 'ph': '7.00'}


class SaltAddedFreshWaterTests(WaterTestCase):
    """T-01 fresh water with salt added, with fish and limits for the NH₃ and the oxygen in both units; T-02, in the same
    loop, fresh water with nothing added."""

    def setUp(self):
        super().setUp()
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.water_type, Tank.WaterType.FRESHWATER)
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.limit('oxygen_mg_l', critical_low='6', warning_low='7')
        self.limit(OXYGEN_PCT, critical_low='60', warning_low='70')

    def passes(self):
        for seconds in (0, 31):
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=seconds)))

    def unevaluated_alarms(self):
        """{parameter: (severity, summary)} of the alarm system's open alarms about T-01's values."""
        return {alarm.parameter: (alarm.severity, alarm.summary) for alarm in Alarm.objects.filter(
            clearance__isnull=True, source='system', summary__startswith='T-01')}

    def test_no_salinity_is_assumed_where_salt_was_added(self):
        """The one rule: T-01's point and the loop point assume none, and T-02's point too: the salt is in the whole
        loop's water (SaltInOneUnitOfALoopTests)."""
        self.assertEqual(read.assumed_salinities([self.mid1, self.loop, self.mid2]),
                         {self.mid1.pk: None, self.loop.pk: None, self.mid2.pk: None})

    def test_without_a_measured_salinity_what_needs_one_cannot_be_evaluated(self):
        self.sample(self.t1, hours=1, **SAMPLE)
        water = self.unit_water()
        self.assertEqual(water.get('oxygen_mg_l').value, D('9.00'))
        refused = str(read.Context._salinity_refused())
        for code in (OXYGEN_PCT, NH3):
            with self.subTest(code=code):
                reading = water.get(code)
                self.assertIsNone(reading.value)
                self.assertEqual((reading.refused, reading.judged), (refused, Status.UNEVALUATED))
                self.assertIn(str(read.Context._salinity_missing()), reading.note)
        self.passes()
        found = self.unevaluated_alarms()
        self.assertEqual(set(found), {OXYGEN_PCT, NH3})
        for code, (severity, summary) in found.items():
            with self.subTest(alarm=code):
                self.assertEqual(severity, 'warning')
                self.assertTrue(f'T-01: {messages.unevaluated(water.get(code))}'.startswith(summary), summary)
                self.assertIn('cannot be evaluated: no salinity was measured', summary)

    def test_with_a_measured_salinity_everything_is_worked_out_and_judged(self):
        self.sample(self.t1, hours=1, salinity_ppt='3.0', **SAMPLE)
        water = self.unit_water()
        for code in (OXYGEN_PCT, NH3):
            with self.subTest(code=code):
                reading = water.get(code)
                self.assertIsNotNone(reading.value)
                self.assertFalse(reading.refused)
                self.assertIn(reading.judged, (Status.OK, Status.WARNING, Status.CRITICAL))
        self.passes()
        self.assertEqual(self.unevaluated_alarms(), {})


class SaltInOneUnitOfALoopTests(WaterTestCase):
    """Coordinator 2026-11-29: ONE rule for the salinity assumed and the pH scale, the stricter one: salt added to any
    unit of a loop is in the whole loop's water (`read.one_water`), so no salinity is assumed at any point of it and a
    pH on another scale is never taken there, at a unit's own point as at the loop point. Both ways: T-02 salted makes
    T-01's point assume none; nothing salted any more gives every point its 0 back. A unit in another loop is its own
    water."""

    def setUp(self):
        super().setUp()
        from ..models import System
        from .helpers import point_of
        from .test_stock import make_unit
        ras2 = System.objects.create(name='RAS 2', code='R2', site=self.bergen, production_department=self.hall)
        self.t3 = make_unit('T-03', self.hall, system=ras2)
        self.mid3 = point_of(self.t3)

    def origin(self, unit, water_origin):
        Tank.objects.filter(pk=unit.pk).update(water_origin=water_origin)

    def rules(self):
        """(the salinity assumed at T-01's, T-02's, the loop's and T-03's points, the pH-scale origin of T-01 and T-03)."""
        from ..models import SamplingPoint
        units = {unit.pk: unit for unit in Tank.objects.filter(pk__in=[self.t1.pk, self.t3.pk])}
        points = [SamplingPoint.objects.get(pk=point.pk) for point in (self.mid1, self.mid2, self.loop, self.mid3)]
        assumed = read.assumed_salinities(points)          # (each read as a request reads it: its unit as it is now)
        return ([assumed[point.pk] for point in points],
                [read.scale_origin([units[unit.pk]]) for unit in (self.t1, self.t3)])

    def test_salt_in_any_unit_of_a_loop_counts_for_the_whole_loop_both_ways(self):
        self.assertEqual(self.rules(), ([D(0)] * 4, ['', '']))
        self.origin(self.t2, Tank.WaterOrigin.SALT_ADDED)
        self.assertEqual(self.rules(), ([None, None, None, D(0)], [Tank.WaterOrigin.SALT_ADDED, '']))
        self.origin(self.t2, '')
        self.assertEqual(self.rules(), ([D(0)] * 4, ['', '']))

    def test_t01s_own_ammonia_is_refused_while_t02_is_salted(self):
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.origin(self.t2, Tank.WaterOrigin.SALT_ADDED)
        self.sample(self.t1, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')
        nh3 = self.unit_water().get(NH3)
        self.assertEqual((nh3.value, nh3.refused, nh3.judged),
                         (None, str(read.Context._salinity_refused()), Status.UNEVALUATED))
