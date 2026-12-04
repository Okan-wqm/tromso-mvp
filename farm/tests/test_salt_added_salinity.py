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
from ..water import chemistry, messages, read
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
        """{parameter: (severity, summary)} of the alarm system's open "cannot be evaluated" alarms about T-01."""
        return {alarm.parameter: (alarm.severity, alarm.summary) for alarm in Alarm.objects.filter(
            clearance__isnull=True, source='system', summary__startswith='T-01', summary__contains='cannot be evaluated')}

    def test_no_salinity_is_assumed_where_salt_was_added(self):
        """The one rule: T-01's point and the loop point assume none, and T-02's point too: the salt is in the whole
        loop's water (SaltInOneUnitOfALoopTests)."""
        self.assertEqual(read.assumed_salinities([self.mid1, self.loop, self.mid2]),
                         {self.mid1.pk: None, self.loop.pk: None, self.mid2.pk: None})

    def test_without_a_measured_salinity_what_it_proves_is_judged_on_its_bounds(self):
        """Never a guessed 0: the NH₃ worked out at every salinity from 0 to the top (review 3, R3-2: for salted water
        its share barely moves) and the oxygen's % from 9.00 mg/L at 12 °C within its % rows at every salinity: both
        OK on their bounds, so nothing is "cannot be evaluated" and no warning is raised."""
        self.sample(self.t1, hours=1, **SAMPLE)
        water = self.unit_water()
        nh3, oxygen = water.get(NH3), water.get('oxygen_mg_l')
        self.assertEqual((nh3.judged, nh3.refused, nh3.inputs_until['salinity_ppt']), (Status.OK, '', None))
        self.assertIsNotNone(nh3.value)
        self.assertEqual((oxygen.value, oxygen.judged, oxygen.refused, oxygen.through.judged),
                         (D('9.00'), Status.OK, '', Status.OK))
        self.assertEqual(water.get(OXYGEN_PCT).judged, Status.NOT_MEASURED)    # figure-less: no verdict of its own
        self.passes()
        self.assertEqual(self.unevaluated_alarms(), {})

    def test_a_critical_ammonia_without_a_salinity_stays_critical(self):
        """Review 3, R3-2: an NH₃ past the critical limit at every salinity (salted water: its share barely moves) is
        critical, as main judged it, never only "cannot be evaluated"."""
        self.sample(self.t1, hours=1, tan_mg_l='5.000', ph='8.00', temperature_c='15.0')
        nh3 = self.unit_water().get(NH3)
        self.assertEqual((nh3.judged, nh3.refused), (Status.CRITICAL, ''))
        self.passes()
        self.assertTrue(Alarm.objects.filter(clearance__isnull=True, source='water_limit', severity='critical',
                                             parameter=NH3, summary__startswith='T-01').exists())
        self.assertEqual(self.unevaluated_alarms(), {})

    def test_an_old_fresh_water_basis_is_not_taken_where_salt_is_present(self):
        """Review 4, R4-6 (R2-9): a sample written while T-01 was fresh water with nothing added stored fresh water's 0
        as its oxygen basis; salt added to T-01 since, that 0 is never taken again: its other oxygen unit and its NH₃
        are worked out within bounds, as any sample's where no salinity is measured."""
        Tank.objects.filter(pk=self.t1.pk).update(water_origin='')
        sample = self.sample(self.t1, hours=1, **SAMPLE)
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source), (D(0), 'fresh_water'))
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        water = self.unit_water()
        self.assertEqual((water.get(OXYGEN_PCT).value, water.get(OXYGEN_PCT).bounds is not None), (None, True))
        self.assertEqual((water.get(NH3).inputs_until['salinity_ppt'], water.get(NH3).bounds is not None), (None, True))

    def test_a_sea_ammonia_with_a_conductivity_is_worked_out_at_its_salinity_from_it(self):
        """Review 4, R4-5, and review 5, R5-4: a sea-water sample with a conductivity past the Davies range at the lowest
        salinities and no salinity measured. Its salinity is now worked out from that conductivity (PSS-78: 25.5 ‰,
        where the core takes it), so its NH₃ is exact: a TAN past the critical limit is critical, never "cannot be
        evaluated", and not within bounds."""
        Tank.objects.filter(pk=self.t1.pk).update(water_type='saltwater', water_origin=Tank.WaterOrigin.SEAWATER)
        with self.assertRaises(ValueError):
            chemistry.water_equilibria(15.0, 0.0, water_origin='seawater', conductivity_25_us_cm=40000.0)
        self.sample(self.t1, hours=1, conductivity_25_us_cm='40000', **{**SAMPLE, 'tan_mg_l': '5.000', 'ph': '8.00'})
        nh3 = self.unit_water().get(NH3)
        self.assertEqual((nh3.judged, nh3.bounds, nh3.refused), (Status.CRITICAL, None, ''))
        self.assertIn('worked out from the conductivity (PSS-78)', nh3.note)

    def test_an_old_fresh_water_basis_is_never_said_where_a_measured_salinity_is_taken(self):
        """Review 5, nit of R4-6: fresh water's 0 stored while T-01 had nothing added, salt added since, and a salinity
        measured before the sample (typed later): the sample is worked out with that 3.0 ‰, and its note never says
        the salinity is fresh water's."""
        Tank.objects.filter(pk=self.t1.pk).update(water_origin='')
        sample = self.sample(self.t1, hours=1, **SAMPLE)
        self.assertEqual(sample.oxygen_basis_salinity_source, 'fresh_water')
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.sample(self.t1, hours=2, salinity_ppt='3.0')
        water = self.unit_water()
        percent = water.get(OXYGEN_PCT)
        self.assertAlmostEqual(float(percent.value), 900 / chemistry.oxygen_solubility(12.0, 3.0, 1.0), delta=0.06)
        for code in (OXYGEN_PCT, 'oxygen_mg_l'):
            self.assertNotIn('fresh water', water.get(code).note, code)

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

    def test_t01s_own_ammonia_across_a_limit_while_t02_is_salted_names_t02(self):
        """T-01 (no salt of its own) in a loop where salt was added to T-02, no salinity: its NH₃ share falls as the
        salinity rises (0 the most, 50 ‰ the least: review 3, R3-2); a TAN whose NH₃ is past the critical limit at 0 ‰
        but not at 50 ‰ cannot be evaluated, and the reason names T-02, and the water flow of RAS 1 (an "other" system,
        none stated: stating it flow-through would keep T-02's salt in T-02; review 6, N5)."""
        self.stock()
        self.limit(NH3, critical_high='0.050', warning_high='0.025')
        self.origin(self.t2, Tank.WaterOrigin.SALT_ADDED)
        share = {salinity: D(chemistry.water_equilibria(15.0, salinity, water_origin='').nh3_share(8.0))
                 for salinity in (0.0, 50.0)}
        tan = (D('0.030') / share[0.0]).quantize(D('0.001'))
        self.assertGreater(tan * share[0.0], D('0.025'))
        self.assertLess(tan * share[50.0], D('0.025'))
        self.sample(self.t1, hours=1, tan_mg_l=str(tan), ph='8.00', temperature_c='15.0')
        nh3 = self.unit_water().get(NH3)
        self.assertEqual((nh3.judged, nh3.refused),
                         (Status.UNEVALUATED, str(messages.salinity_not_assumed(7, ['T-02'], (), ['R1']))))


class OneWaterOfASystemTests(WaterTestCase):
    """Two questions, each with its own safe side (review 3 of water-owner-keys, R3-3, decided). Can salt added to one
    unit reach another (`System.salt_reaches_all`)? Yes for every system but those whose type means separate water
    (flow-through, cage, pond, raceway): a hatchery, a nursery or "other" may be a loop. Does a salinity measured at the
    loop point serve its units (`System.salinity_serves_all`)? Only in recirculating water (RAS, biofloc, aquaponics),
    and never a unit salt was added to itself (its bath is its own)."""

    def salt_t02(self, system_type):
        from ..models import System
        System.objects.filter(pk=self.ras.pk).update(type=system_type)
        Tank.objects.filter(pk=self.t2.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)

    def assumed_at_t01(self):
        from ..models import SamplingPoint
        return read.assumed_salinities([SamplingPoint.objects.get(pk=self.mid1.pk)])[self.mid1.pk]

    def test_the_tanks_of_a_system_of_separate_water_are_each_their_own_water(self):
        from ..models import System
        for system_type in (System.Type.FLOW_THROUGH, System.Type.POND, System.Type.CAGE, System.Type.RACEWAY):
            with self.subTest(type=system_type):
                self.salt_t02(system_type)
                self.assertEqual(self.assumed_at_t01(), D(0))
                self.assertEqual(read.scale_origin([Tank.objects.get(pk=self.t1.pk)]), '')

    def test_a_loop_that_shares_its_water_is_one_water(self):
        from ..models import System
        for system_type in (System.Type.RAS, System.Type.BIOFLOC, System.Type.AQUAPONICS, System.Type.HATCHERY,
                            System.Type.NURSERY, System.Type.OTHER):
            with self.subTest(type=system_type):
                self.salt_t02(system_type)
                self.assertIsNone(self.assumed_at_t01())
                self.assertEqual(read.scale_origin([Tank.objects.get(pk=self.t1.pk)]), Tank.WaterOrigin.SALT_ADDED)

    def served_by_the_loop(self, unit, system_type):
        """Whether `unit`'s NH₃ (its sample an hour ago) is worked out with the loop point's salinity (3.0 ‰, two hours
        ago), T-02 salted, the system of `system_type`."""
        self.salt_t02(system_type)
        nh3 = read.unit_water([Tank.objects.get(pk=unit.pk)])[unit.pk].get(NH3)
        return nh3.inputs_until.get('salinity_ppt') is not None

    def loop_and_ammonia(self, unit):
        self.sample(self.loop, hours=2, salinity_ppt='3.0')
        self.sample(unit, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')

    def test_a_salinity_at_the_loop_point_serves_the_units_of_recirculating_water(self):
        from ..models import System
        self.stock()
        self.loop_and_ammonia(self.t1)
        for system_type, served in ((System.Type.RAS, True), (System.Type.BIOFLOC, True),
                                    (System.Type.AQUAPONICS, True), (System.Type.HATCHERY, False),
                                    (System.Type.NURSERY, False), (System.Type.OTHER, False)):
            with self.subTest(type=system_type):
                self.assertEqual(self.served_by_the_loop(self.t1, system_type), served)

    def test_the_write_door_never_takes_the_loop_salinity_for_a_salted_unit_it_does_not_serve(self):
        """Review 4: the oxygen basis stored at write follows the same rule as the read (`Context.water_loops`): T-02
        salted in a loop where T-01 is not, the loop's salinity is never T-02's basis, so the door asks for the measured
        salinity; for T-01 it is the loop's."""
        from django.core.exceptions import ValidationError
        from ..models import System
        from ..water import services
        self.salt_t02(System.Type.RAS)
        self.stock()                                    # T-01 holds fish: it counts (review 5, R5-5)
        self.sample(self.loop, hours=2, salinity_ppt='3.0')
        with self.assertRaises(ValidationError) as caught:
            services.record(self.user, point=self.mid2, measured_at=self.ago(hours=1), source='manual',
                            values={'oxygen_mg_l': D('9.00'), 'temperature_c': D('12.0')}, require_basis=True)
        self.assertEqual(list(caught.exception.message_dict), ['salinity_ppt'])
        sample = services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual',
                                 values={'oxygen_mg_l': D('9.00'), 'temperature_c': D('12.0')}, require_basis=True)
        self.assertEqual(sample.oxygen_basis_salinity_ppt, D('3.0'))

    def test_a_salinity_at_the_loop_point_never_serves_a_unit_salt_was_added_to(self):
        from ..models import System
        self.stock()                                    # T-01 holds fish: it counts (review 5, R5-5)
        self.loop_and_ammonia(self.t2)
        self.assertFalse(self.served_by_the_loop(self.t2, System.Type.RAS))         # T-02's bath is its own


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
        self.assertEqual(said, [str(messages.salinity_needed(['T-02']))])          # names the salted unit (R3-8)
        self.assertIn('T-02', said[0])
        self.assertTrue(said[0].startswith('Type the measured salinity'), said)
        self.assertNotRegex(said[0], r'(?<![-\w])0(?![\w.,])')                    # never a hint of 0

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
