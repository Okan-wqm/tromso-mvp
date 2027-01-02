"""The CO₂ nobody measured (farm/water/worked_co2.py): where the pH and the alkalinity give one past the fish's CO₂ limit, the unit is
never OK. It says the calculator's own figure, as calculated, as a warning; critical by itself only where the platform owner set it so."""
from decimal import Decimal

from django.urls import reverse

from core.models import PlatformSettings
from monitoring import read as monitoring_read

from ..water import calculation, effect, parameters, read
from ..water.evaluate import Status
from .test_water import WaterTestCase

CO2, CALC = parameters.CO2, parameters.CO2_CALC.code


class CalculatedCo2TestCase(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        for code, bounds in (('oxygen_mg_l', {'critical_low': 6}), ('temperature_c', {'critical_high': 18}),
                             ('ph', {'warning_low': '6.5'}), ('alkalinity_mg_l', {'warning_low': 20})):
            self.limit(code, **bounds)
        self.co2_limit = self.limit(CO2, warning_high=10, critical_high=15)

    def acid(self, unit=None, hours=1, **values):
        """The finding's water: 12 °C, pH 6.85, an alkalinity of 100 mg/L; every measured value inside its limits."""
        return self.sample(unit, hours=hours, **{'oxygen_mg_l': '9.5', 'temperature_c': '12', 'ph': '6.85', 'alkalinity_mg_l': '100',
                                                 **values})

    def counts(self, on=True):
        PlatformSettings.objects.update(calculated_co2_counts=on)


class CalculatedCo2Tests(CalculatedCo2TestCase):
    def test_a_dangerous_co2_nobody_measured_is_a_warning_with_its_figure(self):
        self.acid()
        water = self.unit_water()
        self.assertEqual((water.status, water.point_status, water.old_alert), (Status.WARNING, Status.WARNING, False))
        self.assertEqual((water.calculated.value, water.get(CO2)), (Decimal('34.6'), None))
        self.assertEqual(len(water.why_calculated), 1)
        self.assertTrue(water.why_calculated[0].startswith('Calculated CO₂ 34.6 mg/L, above the critical limit 15.0. No CO₂ is measured'))
        self.assertIn('6.85', water.why_calculated[0])
        self.assertTrue(water.why_calculated[0].endswith('0.0 (assumed). Measure it.'))

    def test_its_figure_is_the_calculators(self):
        self.acid()
        water = self.unit_water()
        chart = calculation.charts_of([self.t1], {self.t1.pk: [water]}, self.now)[self.t1.pk]
        self.assertEqual(float(water.calculated.exact), chart.calculation.analysis.co2_mg_l)
        self.assertEqual(float(water.calculated.exact), calculation.chart_of(self.t1, now=self.now).calculation.analysis.co2_mg_l)

    def test_the_platform_owner_decides_whether_it_is_critical_by_itself(self):
        self.acid()
        self.counts()
        self.assertEqual(self.unit_water().status, Status.CRITICAL)
        self.counts(False)
        self.assertEqual(self.unit_water().status, Status.WARNING)

    def test_inside_its_limit_it_says_nothing(self):
        self.acid(ph='7.8')
        water = self.unit_water()
        self.assertEqual((water.status, water.why_calculated, water.why_not_judged), (Status.OK, [], []))

    def test_a_measured_co2_stands_before_it(self):
        self.acid(co2_mg_l='5')
        water = self.unit_water()
        self.assertEqual((water.status, water.calculated), (Status.OK, None))

    def test_an_old_measured_co2_does_not(self):
        self.sample(hours=24 * 20, co2_mg_l='5')
        self.acid()
        self.assertEqual(self.unit_water().status, Status.WARNING)

    def test_without_a_limit_nothing_is_said_of_it(self):
        self.co2_limit.soft_delete(self.user)
        self.acid()
        water = self.unit_water()
        self.assertEqual((water.status, water.why_calculated), (Status.OK, []))

    def test_one_that_cannot_be_worked_out_is_a_value_not_judged(self):
        self.sample(oxygen_mg_l='9.5', ph='6.85', alkalinity_mg_l='100')
        water = self.unit_water()
        self.assertEqual(water.status, Status.PARTLY)
        self.assertEqual(water.why_not_judged, [
            f'{parameters.CO2_CALC.label}: cannot be worked out. Needs the {parameters.get("temperature_c").label}.'])

    def test_it_is_never_fresher_than_its_oldest_input(self):
        """A pH is fresh for 72 h: a CO₂ of an older one is the last word there is, a warning with no recent data."""
        self.sample(hours=100, ph='6.85')
        self.sample(oxygen_mg_l='9.5', temperature_c='12', alkalinity_mg_l='100')
        water = self.unit_water()
        self.assertEqual((water.status, water.old_alert), (Status.WARNING, True))
        self.assertIn('6.85 (old)', water.why_calculated[0])

    def test_a_unit_without_fish_says_nothing_of_it(self):
        self.acid(self.t2)
        self.assertEqual((self.unit_water(self.t2).status, self.unit_water(self.t2).why_calculated), (Status.NO_LIMIT, []))

    def test_a_sample_of_the_history_says_it_too(self):
        self.acid()
        row, = read.history(list(read.samples_of(owner=self.t1)))
        self.assertEqual((row.status, row.why_calculated), (Status.WARNING, self.unit_water().why_calculated))

    def test_the_effect_of_a_co2_limit_counts_it(self):
        self.acid()
        self.assertEqual(list(effect.of(self.co2_limit, self.co2_limit).after), [Status.WARNING])


class CalculatedCo2PagesTests(CalculatedCo2TestCase):
    def test_every_page_with_the_status_says_it(self):
        self.acid()
        for look in ('classic', 'next'):
            for name, asked in (('farm:water', {}), ('farm:production_units', {'unit': self.t1.pk}), ('production_home', {}),
                                ('farm:water', {'tab': 'history'})):
                with self.subTest(name, look=look, asked=asked):
                    self.assertContains(self.client.get(reverse(name), {**asked, 'ui': look}), ' 34.6 mg/L, above the ')   # (the props' ₂ is escaped)

    def test_the_monitoring_card_gives_it_as_its_reason(self):
        self.acid()
        rungs = monitoring_read.water_rungs(self.unit_water(), self.now)
        reason, = rungs.warning
        self.assertEqual((rungs.critical, str(reason)), ((), f'{parameters.CO2_CALC.label}: Warning'))
        self.assertEqual((reason.brief.figure, reason.brief.bound), (f'{parameters.CO2_CALC.short} 34.6', 'critical limit 15.0'))
