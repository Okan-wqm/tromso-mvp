"""An oxygen value whose fish's limit is set in its other unit only, where the other unit cannot be worked out exactly (no
salinity measured or assumed, no temperature fresh at its time), is judged on its safe-side bounds (review 2 of
water-owner-keys, R2-2, decided): the other unit worked out at every salinity from 0 to the salinity's top and, without
a fresh temperature, at every temperature of the temperature's range (their entry ranges, farm/water/parameters.py).
Past a limit at every one of them it is that limit's status ("at least critical"); within the limits at every one of
them it is OK; only where the range straddles a limit it cannot be evaluated, saying why. The one bound-judging path
(evaluate.judge_range, Limits.assess_range) is also the NH₃'s on its basis. The other unit's rows stay on the conversion
(`Reading.through`), never in the reading's own `limits` (R2-1): every row of a reading's `limits` is of its own code.
A missing temperature is as loud as a missing salinity (R2-5)."""
from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from monitoring.cards import render

from ..models import Tank, WaterLimit
from ..water import chemistry, evaluate, messages, parameters, read
from ..water.evaluate import Status
from .test_water_sources import SourcesCase

D = Decimal
MG_L, PCT, TEMPERATURE = parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT, parameters.TEMPERATURE
SALINITY_TOP = parameters.get(parameters.SALINITY).high
T_LOW, T_HIGH = parameters.get(TEMPERATURE).low, parameters.get(TEMPERATURE).high


def mg_l(percent, temperature, salinity):
    """The mg/L a saturation is at a temperature and salinity (sea-level pressure: the test site has no altitude)."""
    return D(str(percent)) * D(chemistry.oxygen_solubility(float(temperature), float(salinity), 1.0)) / 100


class OxygenBoundsTests(SourcesCase):
    """T-01 with salmon, the oxygen limit in mg/L only (critical below 6, warning below 7); probes on its middle point."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(MG_L, critical_low='6', warning_low='7')

    def water_of(self, water_type=Tank.WaterType.FRESHWATER, origin=''):
        Tank.objects.filter(pk=self.t1.pk).update(water_type=water_type, water_origin=origin)

    def percent(self, value, temperature=None):
        self.on(self.mid1, self.value(PCT, value))
        if temperature is not None:
            self.on(self.mid1, self.value(TEMPERATURE, temperature, channel_no=2))
        water = self.latest()
        self.assert_own_rows_only(water)
        return water.get(PCT)

    def assert_own_rows_only(self, water):
        """R2-1: a reading's `limits` are rows of its own code; a conversion's are the conversion's."""
        for reading in water.readings.values():
            self.assertEqual({row.parameter for row in reading.limits} - {reading.code}, set(), reading.code)
            if reading.through is not None:
                self.assertEqual({row.parameter for row in reading.through.limits} - {reading.through.code}, set())

    def test_main_s_40_percent_at_12_degrees_in_salted_fresh_water_stays_critical(self):
        """Main judged it critical with a salinity of 0: no salinity can make it less so (salt lowers the solubility)."""
        self.water_of(origin=Tank.WaterOrigin.SALT_ADDED)
        reading = self.percent(40, 12)
        self.assertLess(mg_l(40, 12, 0), 6)
        self.assertEqual((reading.judged, reading.refused, reading.limits), (Status.CRITICAL, '', []))
        low, high = reading.through.bounds
        self.assertEqual((reading.through.code, reading.through.judged), (MG_L, Status.CRITICAL))
        self.assertAlmostEqual(float(high), float(mg_l(40, 12, 0)), places=6)
        self.assertAlmostEqual(float(low), float(mg_l(40, 12, SALINITY_TOP)), places=6)
        self.assertEqual({row.parameter for row in reading.through.limits}, {MG_L})

    def test_the_reviewers_35_percent_without_a_temperature_is_critical(self):
        """Fresh water (salinity 0 assumed), no temperature: at the coldest the range allows it is still below 6."""
        self.assertLess(mg_l(35, T_LOW, 0), 6)
        reading = self.percent(35)
        self.assertEqual((reading.judged, reading.refused), (Status.CRITICAL, ''))

    def test_a_range_across_a_limit_cannot_be_evaluated_saying_why(self):
        self.water_of(Tank.WaterType.SALTWATER, Tank.WaterOrigin.SEAWATER)
        self.assertLess(mg_l(75, 12, SALINITY_TOP), 7)
        self.assertGreater(mg_l(75, 12, 0), 7)
        reading = self.percent(75, 12)
        self.assertEqual(reading.judged, Status.UNEVALUATED)
        self.assertTrue(reading.unevaluated)
        self.assertEqual(reading.refused, '')                            # a measured value: it is its conversion's
        self.assertEqual(reading.refusal, str(messages.limit_in_other_unit(MG_L, reading.through.refused)))
        self.assertIn('no salinity was measured', reading.through.refused)

    def test_within_the_limits_at_every_salinity_it_is_ok(self):
        self.water_of(Tank.WaterType.SALTWATER, Tank.WaterOrigin.SEAWATER)
        self.assertGreater(mg_l(100, 12, SALINITY_TOP), 7)
        reading = self.percent(100, 12)
        self.assertEqual((reading.judged, reading.refused, reading.unevaluated), (Status.OK, '', False))

    def test_the_card_never_draws_a_percent_against_mg_l_bounds(self):
        """R2-1: the bar is drawn against the reading's own rows; a % with mg/L rows only has none to draw."""
        reading = self.percent(35)
        self.assertIsNone(render.bar(render.face(reading, self.now)))

    def test_a_missing_temperature_is_as_loud_as_a_missing_salinity(self):
        """R2-5, R3-1: a mg/L measured without a temperature, the fish's % limit high only (supersaturation) beside the
        mg/L row: the MEASURED mg/L is judged through the % row too (every fish with a row there, review 3 R3-1), its %
        worked out at every temperature of the range from fresh water's freezing point (R3-5); across the limit it
        cannot be evaluated, never "not measured". The figure-less % worked out from it carries no verdict of its own."""
        self.limit(PCT, critical_high='150')
        self.sample(hours=1, oxygen_mg_l='11.0')
        self.assertLess(100 * D('11.0') / mg_l(100, 0, 0), 150)
        self.assertGreater(100 * D('11.0') / mg_l(100, T_HIGH, 0), 150)
        water = self.latest()
        self.assert_own_rows_only(water)
        measured = water.get(MG_L)
        self.assertEqual((measured.judged, measured.refusal),                # its own mg/L row judged it (R4-4)
                         (Status.UNEVALUATED, str(messages.limit_unchecked(PCT, messages.NO_TEMPERATURE_AT_ITS_TIME))))
        self.assertEqual((water.get(PCT).value, water.get(PCT).judged), (None, Status.NOT_MEASURED))

    def test_a_percent_past_its_mg_l_row_with_a_percent_row_beside_it_is_critical_everywhere(self):
        """Review 3, R3-1 (a), a typed sample: rows in both units (mg/L critical below 6, % warning above 120), salt
        added, no salinity: the % is OK by its own row and critical by the mg/L row at every salinity (3.15 to 4.31
        mg/L at 12 °C): the measured % is critical, said on the overview line, on the card and in a critical alarm."""
        from django.contrib.auth import get_user_model

        from alarms import engine
        from alarms.models import Alarm
        from alarms.tests import ran_clean
        from monitoring import read as monitoring_read
        from monitoring.cards import builtin
        from monitoring.cards.resolve import Choice
        self.limit(PCT, warning_high='120')
        self.water_of(origin=Tank.WaterOrigin.SALT_ADDED)
        self.assertLess(mg_l(40, 12, 0), 6)
        self.sample(hours=1, oxygen_saturation_pct='40.0', temperature_c='12.0')
        water = self.latest()
        self.assert_own_rows_only(water)
        percent = water.get(PCT)
        self.assertEqual((percent.judged, percent.through.code, percent.through.judged),
                         (Status.CRITICAL, MG_L, Status.CRITICAL))
        self.assertEqual((water.worst_alert[0].code, water.worst_alert[1]), (PCT, Status.CRITICAL))
        self.assertEqual(water.get(MG_L).judged, Status.NOT_MEASURED)          # the figure-less mg/L: no verdict
        for seconds in (0, 31):
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=seconds)))
        self.assertTrue(Alarm.objects.filter(clearance__isnull=True, source='water_limit', severity='critical',
                                             parameter=PCT, summary__startswith='T-01').exists())
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        [card] = monitoring_read.cards([self.t1], boss, Choice(view=builtin.SMALL), now=self.now)
        self.assertEqual(card.state.key, 'critical')
        self.assertTrue(any(reason.startswith('Oxygen saturation') and 'Critical' in reason
                            for reason in card.state.reasons), card.state.reasons)

    def test_a_fully_salted_loop_serves_its_loop_salinity_to_every_unit(self):
        """Review 4, R4-2 (decided): every unit of a recirculating loop salted, the salt is the loop's, so the salinity
        measured at the loop point serves them all: a live 58 % at 12 °C and 12 ‰ is exactly 5.80 mg/L, critical, no
        bounds. (A loop where only some units are salted never serves its salted ones: OneWaterOfASystemTests.)"""
        from ..models import System
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        exact = mg_l(58, 12, 12)
        self.assertLess(exact, 6)
        self.sample(self.loop, hours=2, salinity_ppt='12.0')
        reading = self.percent(58, 12)
        self.assertEqual((reading.judged, reading.through.bounds, reading.through.value),
                         (Status.CRITICAL, None, exact.quantize(D('0.01'))))

    def test_past_warning_everywhere_and_critical_in_part_says_it_may_be_critical(self):
        """Review 5, R5-6: salt added, no salinity: 58 % at 12 °C is 4.56 to 6.25 mg/L (5.80 at 12 ‰, critical): past the
        warning limit at every salinity, past the critical one at some. It is at least a warning that may be critical,
        asking for the salinity, beside the value and in its alarm: never a plain warning."""
        from alarms import engine
        from alarms import sources as alarm_sources
        from alarms.models import Alarm
        from alarms.tests import ran_clean
        self.water_of(origin=Tank.WaterOrigin.SALT_ADDED)
        self.assertLess(mg_l(58, 12, SALINITY_TOP), 6)
        self.assertLess(mg_l(58, 12, 12), 6)
        self.assertTrue(6 < mg_l(58, 12, 0) < 7)
        self.sample(hours=1, oxygen_saturation_pct='58.0', temperature_c='12.0')
        reading = self.latest().get(PCT)
        said = str(messages.may_be_worse(Status.WARNING, Status.CRITICAL, (parameters.SALINITY,)))
        self.assertEqual(said, 'at least warning, may be critical: measure the salinity')
        self.assertEqual((reading.judged, reading.may_be, reading.through.may_be),
                         (Status.WARNING, Status.CRITICAL, Status.CRITICAL))
        self.assertIn(said, reading.note)
        summary = alarm_sources._summary(self.mid1, reading)
        self.assertIn(f'({said})', summary)
        self.assertNotIn('(warning)', summary)
        for seconds in (0, 31):
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=seconds)))
        [alarm] = Alarm.objects.filter(clearance__isnull=True, source='water_limit', parameter=PCT)
        self.assertEqual(alarm.severity, 'warning')
        self.assertIn(said, alarm.summary)

    def test_an_exact_conversions_figure_is_in_the_alarm(self):
        """Review 5, R5-7: fresh water (0 assumed), 40 % at 12 °C is exactly 4.31 mg/L: the alarm says that figure."""
        from alarms import sources as alarm_sources
        reading = self.percent(40, 12)
        exact = mg_l(40, 12, 0).quantize(D('0.01'))
        self.assertEqual((reading.through.value, reading.through.bounds, reading.judged),
                         (exact, None, Status.CRITICAL))
        self.assertIn(f'({exact} mg/L) (critical)', alarm_sources._summary(self.mid1, reading))

    def test_a_sea_units_salinity_is_worked_out_from_its_conductivity(self):
        """Review 5, R5-4 (the coordinator's call): sea water, no salinity, a conductivity at 25 °C measured with the
        oxygen: its salinity is PSS-78's (standard sea water, 42.914 mS/cm × r(25) = 53.087 mS/cm, is 35.0 ‰), a measured
        value said as such, so the other unit is exact."""
        self.water_of(Tank.WaterType.SALTWATER, Tank.WaterOrigin.SEAWATER)
        self.sample(hours=1, oxygen_saturation_pct='90.0', temperature_c='12.0', conductivity_25_us_cm='53087')
        reading = self.latest().get(PCT)
        self.assertEqual(reading.through.bounds, None)
        self.assertEqual(reading.through.value, mg_l(90, 12, 35).quantize(D('0.01')))
        self.assertIn(str(messages.salinity_from_conductivity(D('35.0'))), f'{reading.note} {reading.through.note}')

    def test_with_a_row_of_its_own_unit_the_reason_never_says_only(self):
        """Review 4, R4-4: rows in both units, the % OK by its own row and its mg/L across a limit: it cannot be
        evaluated, and the reason says the mg/L limit cannot be checked, never that the fish's limit is in mg/L only."""
        self.limit(PCT, warning_high='120')
        self.water_of(origin=Tank.WaterOrigin.SALT_ADDED)
        reading = self.percent(75, 12)
        self.assertEqual(reading.judged, Status.UNEVALUATED)
        self.assertEqual(reading.refusal, str(messages.limit_unchecked(MG_L, messages.salinity_not_assumed(7, ['T-01']))))
        self.assertNotIn(' only', reading.refusal)

    def test_without_a_temperature_40_percent_is_critical_from_fresh_waters_freezing_point(self):
        """Review 3, R3-5: fresh water is never colder than 0 °C, so 40 % is at most 5.85 mg/L: critical, proven."""
        self.assertLess(mg_l(40, 0, 0), 6)
        self.assertEqual(self.percent(40).judged, Status.CRITICAL)

    def test_a_sample_has_one_bound_pair_on_both_paths(self):
        """R3-5: a sample's figure-less other unit and the conversion its measured value is judged through are worked out
        within the same bounds (its own or stored temperature, never the point's of another moment)."""
        self.sample(hours=1, oxygen_saturation_pct='75.0')        # written with no temperature: no stored basis
        self.sample(hours=2, temperature_c='12.0')                # entered later, of an earlier moment
        water = self.latest()
        self.assertEqual(water.get(PCT).through.bounds, water.get(MG_L).bounds)


class JudgeRangeTests(SimpleTestCase):
    """evaluate.judge_range: the least and the most severe judgement of a value known only to lie in a range, by one
    row; the one rule the NH₃ on its basis and the oxygen's bounds are judged by."""

    def test_the_least_and_the_most_severe_judgement_of_a_range(self):
        row = WaterLimit(parameter=MG_L, critical_low=D(6), warning_low=D(7), warning_high=D(12), critical_high=D(14))
        cases = {(D(4), D(5)): (Status.CRITICAL, Status.CRITICAL), (D(5), D(6.5)): (Status.WARNING, Status.CRITICAL),
                 (D(6.5), D(9)): (Status.OK, Status.WARNING), (D(8), D(9)): (Status.OK, Status.OK),
                 (D(5), D(15)): (Status.OK, Status.CRITICAL), (D(13), None): (Status.WARNING, Status.CRITICAL),
                 (None, D(5)): (Status.CRITICAL, Status.CRITICAL), (D(6), D(6)): (Status.WARNING, Status.WARNING)}
        for (low, high), expected in cases.items():
            with self.subTest(low=low, high=high):
                self.assertEqual(evaluate.judge_range(low, high, row), expected)

    def test_a_point_is_judged_as_judge_does(self):
        row = WaterLimit(parameter=MG_L, critical_low=D(6), warning_low=D(7))
        for value in (D(5), D(6), D('6.5'), D(7), D(9)):
            self.assertEqual(evaluate.judge_range(value, value, row), (evaluate.judge(value, row),) * 2)

    def test_a_figure_less_reading_is_never_the_worse_value(self):
        """Review 3, R3-4: `worst_fresh` takes only a value with a figure as the one that decides (never "reads None")."""
        row = WaterLimit(parameter=MG_L, critical_low=D(6))
        mine = read.Reading(parameters.get(MG_L), D('9.00'), None, judged=Status.OK, status=Status.OK, limits=[row])
        bare = read.Reading(parameters.get(MG_L), None, None, True, judged=Status.CRITICAL, bounds=(D(3), D(4)))
        self.assertIs(read.worst_fresh(mine, [bare]).worse, None)
        self.assertEqual(mine.judged, Status.OK)

    def test_judged_ok_on_its_basis_it_is_not_unevaluated(self):
        """Review 3, R3-6: a refused NH₃ judged on its basis OK (no row past it can be) is not "cannot be evaluated";
        past a limit (RC-3) or across one it still is."""
        row = WaterLimit(parameter='nh3_n_mg_l', critical_high=D('0.025'))
        for judged, unevaluated in ((Status.OK, False), (Status.CRITICAL, True), (Status.UNEVALUATED, True)):
            reading = read.Reading(parameters.get('nh3_n_mg_l'), D('0.0100'), None, True, refused='Davies',
                                   limits=[row], judged=judged)
            self.assertEqual(reading.unevaluated, unevaluated, judged)

    def test_a_foreign_row_is_refused_at_the_one_door_of_a_readings_limits(self):
        reading = read.Reading(parameters.get(PCT), D(35), None)
        with self.assertRaises(AssertionError):
            read.own_rows(reading, [WaterLimit(parameter=MG_L, critical_low=D(6))])
        self.assertEqual(read.own_rows(reading, [WaterLimit(parameter=PCT, critical_low=D(60))])[0].parameter, PCT)
