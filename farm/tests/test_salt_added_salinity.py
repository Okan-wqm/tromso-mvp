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
        refused = str(messages.salinity_not_assumed(7, ['T-01']))
        nh3 = water.get(NH3)
        self.assertIsNone(nh3.value)
        self.assertEqual((nh3.refused, nh3.judged), (refused, Status.UNEVALUATED))
        self.assertIn(str(read.Context._salinity_missing()), nh3.note)
        # The % from 9.00 mg/L at 12 °C is within the % limits at every salinity from 0 to the top (R2-2): judged OK on
        # its bounds, never "cannot be evaluated" and never worked out with a guessed 0.
        percent = water.get(OXYGEN_PCT)
        self.assertEqual((percent.value, percent.judged, percent.refused), (None, Status.OK, ''))
        self.passes()
        found = self.unevaluated_alarms()
        self.assertEqual(set(found), {NH3})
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
                         (None, str(messages.salinity_not_assumed(7, ['T-02'])), Status.UNEVALUATED))


class OneWaterOfASystemTests(WaterTestCase):
    """Review 2 of water-owner-keys, R2-6 (decided): only a system whose units share one water (a recirculating loop:
    System.shares_water) is one water for the salt rule; the tanks of a flow-through system, a pond, a cage line, a
    raceway or a hatchery are each their own water. R2-7: a salinity measured at the loop point serves every unit of a
    loop's water; the reason a unit's value is refused names the unit salt was added to."""

    def salt_t02(self, system_type):
        from ..models import System
        System.objects.filter(pk=self.ras.pk).update(type=system_type)
        Tank.objects.filter(pk=self.t2.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)

    def assumed_at_t01(self):
        from ..models import SamplingPoint
        return read.assumed_salinities([SamplingPoint.objects.get(pk=self.mid1.pk)])[self.mid1.pk]

    def test_the_tanks_of_a_system_that_shares_no_water_are_each_their_own_water(self):
        from ..models import System
        for system_type in (System.Type.FLOW_THROUGH, System.Type.POND, System.Type.CAGE, System.Type.RACEWAY,
                            System.Type.HATCHERY):
            with self.subTest(type=system_type):
                self.salt_t02(system_type)
                self.assertEqual(self.assumed_at_t01(), D(0))
                self.assertEqual(read.scale_origin([Tank.objects.get(pk=self.t1.pk)]), '')

    def test_a_loop_that_shares_its_water_is_one_water(self):
        from ..models import System
        for system_type in (System.Type.RAS, System.Type.BIOFLOC, System.Type.AQUAPONICS, System.Type.OTHER):
            with self.subTest(type=system_type):
                self.salt_t02(system_type)
                self.assertIsNone(self.assumed_at_t01())
                self.assertEqual(read.scale_origin([Tank.objects.get(pk=self.t1.pk)]), Tank.WaterOrigin.SALT_ADDED)

    def test_a_salinity_at_the_loop_point_serves_every_unit_of_the_loop(self):
        from ..models import System
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.salt_t02(System.Type.RAS)
        self.sample(self.loop, hours=2, salinity_ppt='3.0')
        self.sample(self.t1, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')
        nh3 = self.unit_water().get(NH3)
        self.assertIsNotNone(nh3.value)
        self.assertEqual((nh3.refused, nh3.inputs_until.get('salinity_ppt') is not None), ('', True))


class EveryDoorInASaltedLoopTests(WaterTestCase):
    """R2-7: with salt added to T-02 and no salinity measured in the loop, every door that would take fresh water's 0
    takes none: the write door asks for the measured salinity (never suggesting 0), the unit's chart, the replay and the
    trail lack the salinity. With nothing salted, they take fresh water's 0 (R2-10: a point's replay too)."""

    def setUp(self):
        super().setUp()
        self.start = (self.now - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
        taken = self.start + timedelta(minutes=10)
        self.sample(self.t1, hours=(self.now - taken).total_seconds() / 3600, temperature_c='10.0', ph='7.20',
                    alkalinity_mg_l='90')

    def salt(self, salted=True):
        Tank.objects.filter(pk=self.t2.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED if salted else '')

    def test_the_write_door_asks_for_the_measured_salinity(self):
        from django.core.exceptions import ValidationError
        from ..water import services
        self.salt()
        with self.assertRaises(ValidationError) as caught:
            services.record(self.user, point=self.mid1, measured_at=self.now, source='manual',
                            values={'oxygen_mg_l': D('9.00'), 'temperature_c': D('12.0')}, require_basis=True)
        said = caught.exception.message_dict['salinity_ppt']
        self.assertEqual(said, [str(services.BASIS_NEEDED['salinity_ppt'])])
        self.assertTrue(said[0].startswith('Type the measured salinity'), said)
        self.assertNotIn('0', said[0])

    def test_the_chart_lacks_the_salinity_in_a_salted_loop_and_assumes_0_in_fresh_water(self):
        from ..water import calculation
        self.salt()
        refusal = calculation.chart_of(Tank.objects.get(pk=self.t1.pk), now=self.start + timedelta(minutes=30))
        self.assertIsInstance(refusal, calculation.Refusal)
        self.assertTrue(any('alinity' in str(label) for label in refusal.missing), refusal.missing)
        self.salt(False)
        chart = calculation.chart_of(Tank.objects.get(pk=self.t1.pk), now=self.start + timedelta(minutes=30))
        self.assertIsInstance(chart, calculation.UnitChart)
        self.assertTrue(chart.assumed)

    def frame(self, target):
        from sensors.read import deffeyes_frames
        frames = deffeyes_frames(target, self.start + timedelta(minutes=30), self.start + timedelta(minutes=90),
                                 timedelta(hours=1))
        return frames.frames[0]

    def test_the_replay_lacks_the_salinity_in_a_salted_loop_and_assumes_0_in_fresh_water(self):
        from sensors.read import ASSUMED
        self.salt()
        for target in (Tank.objects.get(pk=self.t1.pk), self.mid1):
            with self.subTest(target=type(target).__name__):
                frame = self.frame(target)
                self.assertNotIn('salinity_ppt', frame.inputs)
                self.assertIn('salinity_ppt', frame.missing)
        self.salt(False)
        for target in (Tank.objects.get(pk=self.t1.pk), self.mid1):           # R2-10: a point's replay too
            with self.subTest(target=type(target).__name__):
                frame = self.frame(target)
                self.assertEqual((frame.inputs['salinity_ppt'].value, frame.inputs['salinity_ppt'].origin),
                                 (0.0, ASSUMED))

    def test_the_trail_lacks_the_salinity_in_a_salted_loop(self):
        from sensors.trail import trail
        self.salt()
        found = trail(Tank.objects.get(pk=self.t1.pk), self.start, self.start + timedelta(hours=1))
        self.assertEqual((found.points, found.missing), ([], [self.start]))
        self.salt(False)
        found = trail(Tank.objects.get(pk=self.t1.pk), self.start, self.start + timedelta(hours=1))
        self.assertEqual([point.salinity_ppt for point in found.points], [0.0])
