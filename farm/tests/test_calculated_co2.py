"""The CO₂ nobody measured (farm/water/worked_co2.py): where the pH and the alkalinity give one past the fish's CO₂ limit, the unit is
never OK. It says the calculator's own figure, as calculated, as a warning; critical by itself only where the platform owner set it so."""
from decimal import Decimal

from django.urls import reverse

from core.models import PlatformSettings
from monitoring import read as monitoring_read

from ..water import calculation, effect, parameters, read, sources
from ..water.evaluate import Status
from ..water.views import overview
from .test_water import WaterTestCase
from .test_water_sources import SourcesCase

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

    def measured(self, hours=70, value='5'):
        """A CO₂ measured at pH 7.6, which the water of `acid` has come after."""
        return self.sample(hours=hours, co2_mg_l=value, ph='7.6', alkalinity_mg_l='100', oxygen_mg_l='9.5', temperature_c='12')

    def test_a_newer_ph_that_gives_a_worse_one_is_judged_over_it_and_says_both(self):
        """The check of 2027-01-02, 5: 5 mg/L measured 70 hours ago hid the 34.6 of today's pH, and the history of the same water said it."""
        measured = self.measured()
        self.assertEqual((self.unit_water().calculated, self.unit_water().why_calculated), (None, []))
        newer = self.acid()
        water = self.unit_water()
        self.assertEqual((water.status, water.point_status, water.calculated.value), (Status.WARNING, Status.WARNING, Decimal('34.6')))
        when = [read.local_time(each.measured_at, each.point).strftime('%d.%m.%Y %H:%M') for each in (measured, newer)]
        self.assertEqual(len(water.why_calculated), 1)
        self.assertIn(f'above the critical limit 15.0. CO₂ was measured at 5.0 mg/L on {when[0]}, but what was measured since does not fit '
                      f'that: pH 6.85 ({when[1]}), ', water.why_calculated[0])
        self.assertTrue(water.why_calculated[0].endswith('Measure the CO₂ again.'))
        self.assertNotIn('No CO₂ is measured here', water.why_calculated[0])
        self.assertEqual({row.status for row in read.history(list(read.samples_of(owner=self.t1)))}, {Status.WARNING, Status.OK})
        self.counts()
        self.assertEqual(self.unit_water().status, Status.CRITICAL)                       # the same setting

    def test_a_newer_ph_alone_is_enough(self):
        """The alkalinity is older than the measured CO₂: the pH taken since is what does not fit it."""
        self.measured()
        self.sample(oxygen_mg_l='9.5', temperature_c='12', ph='6.85')
        water = self.unit_water()
        self.assertEqual(water.status, Status.WARNING)
        self.assertNotIn('), Alkalinity', water.why_calculated[0])

    def test_a_measured_co2_stands_over_a_newer_one_that_is_no_worse(self):
        for value, acid, status in (('5', '7.8', Status.OK), ('40', '6.85', Status.CRITICAL)):
            with self.subTest(value):
                self.measured(hours=5, value=value)
                self.acid(ph=acid)
                self.assertEqual((self.unit_water().status, self.unit_water().why_calculated), (status, []))

    def test_a_measured_co2_taken_after_the_ph_ends_it(self):
        self.acid(hours=3)
        self.sample(hours=1, co2_mg_l='5')
        self.assertEqual((self.unit_water().status, self.unit_water().calculated), (Status.OK, None))

    def test_a_measured_co2_keeps_the_unit_ok_where_the_newer_values_cannot_give_one(self):
        self.sample(hours=5, co2_mg_l='5')
        self.sample(oxygen_mg_l='9.5', ph='6.85', alkalinity_mg_l='100')
        self.assertEqual((self.unit_water().status, self.unit_water().calculated), (Status.OK, None))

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

    def test_a_conductivity_gives_the_salinity_nobody_measured(self):
        """The check of 2027-01-02, 3: brackish water, 20 000 µS/cm: the history said 22.1 mg/L above the limit, the unit "cannot be worked
        out. Needs the Salinity". One water, one figure: the status, the history, the chart and the calculator's offer."""
        for water_type in ('brackish', 'saltwater'):
            with self.subTest(water_type):
                self.t1.water_type = water_type
                self.t1.save()
                self.acid(conductivity_25_us_cm='20000')
                water = self.unit_water()
                row = read.history(list(read.samples_of(owner=self.t1)))[0]
                self.assertEqual((water.status, water.calculated.value), (Status.WARNING, Decimal('22.1')))
                self.assertEqual([said for said in water.why_not_judged if 'CO₂' in said], [])
                self.assertEqual((row.status, row.calculated.value, row.why_calculated), (Status.WARNING, Decimal('22.1'), water.why_calculated))
                offer = calculation.offers(self.t1, self.now)['salinity_ppt']
                self.assertEqual((offer.value, offer.said), (Decimal('11.9'), 'The salinity, 11.9 ‰, is worked out from the conductivity (PSS-78).'))
                chart = calculation.chart_of(self.t1, now=self.now)
                self.assertEqual(chart.calculation.analysis.co2_mg_l, float(water.calculated.exact))

    def test_a_ph_at_the_tank_and_the_alkalinity_at_its_loop_is_counted_at_the_tank(self):
        """The check of 2027-01-02, 2: the usual way in a recirculating system: the unit had a warning, and no count, no overview and no
        Control centre had it."""
        self.sample(self.ras, hours=2, alkalinity_mg_l='100')
        self.sample(oxygen_mg_l='9.5', temperature_c='12', ph='6.85')
        water, loop = self.unit_water(), read.latest([self.loop])[self.loop.pk]
        self.assertEqual((water.status, water.point_status, loop.point_status in (Status.OK, Status.NO_LIMIT)), (Status.WARNING, Status.WARNING, True))
        found = overview(self.user)
        self.assertEqual((found['critical'], found['warning'], [row['point'] for row in found['alerts']]), (0, 1, [self.mid1]))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('production_home'), {'ui': look})
            self.assertContains(page, ' 34.6 mg/L, above the ')
            self.assertNotContains(page, 'Nothing needs attention')

    def test_both_at_the_loop_are_counted_at_the_loop_alone(self):
        self.sample(self.ras, hours=2, ph='6.85', alkalinity_mg_l='100', temperature_c='12')
        self.sample(oxygen_mg_l='9.5', temperature_c='12')
        self.assertEqual((self.unit_water().status, self.unit_water().point_status), (Status.WARNING, Status.OK))
        self.assertEqual(overview(self.user)['warning'], 1)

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


class CalculatedCo2ProbeTests(CalculatedCo2TestCase, SourcesCase):
    def test_a_co2_probes_fresh_value_stands_over_a_ph_of_some_seconds_later(self):
        """Two probes never speak at one instant: the pH's would turn the status back and forth. The probe silent, no fresh CO₂ is
        measured, and the calculated one is judged as anywhere else."""
        self.sample(hours=3, oxygen_mg_l='9.5', temperature_c='12', alkalinity_mg_l='100')
        self.on(self.mid1, self.value(CO2, 5.0, seconds=60), self.value('ph', 6.85, seconds=10, channel_no=2))
        water = self.latest()
        self.assertEqual((water.get(CO2).value, water.calculated, water.status), (Decimal('5.0'), None, Status.OK))
        self.provider.now_values[(sources.POINT, self.mid1.pk)][CO2] = [self.value(CO2, 5.0, seconds=3600)]
        water = self.latest()
        self.assertEqual((water.calculated.value, water.calculated.against, water.status), (Decimal('34.6'), '', Status.WARNING))
