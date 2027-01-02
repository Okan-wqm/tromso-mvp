"""The alarm of a CO₂ nobody measured (farm/water/worked_co2.py): its own levels beside a measured CO₂'s, a warning unless the platform
owner set that it counts as its limit says; it ends on evidence alone: a newer pH or alkalinity, or a CO₂ measured since. A measured CO₂
holds it off only until a newer pH or alkalinity gives a worse one."""
from datetime import timedelta

from core.models import AuditLog
from farm.stock import services as stock
from farm.tests.helpers import stock_fish
from farm.tests.test_calculated_co2 import CALC, CO2, CalculatedCo2TestCase

from .. import engine
from . import farm_alarms, ran_clean


class CalculatedCo2AlarmTests(CalculatedCo2TestCase):
    def passed(self, *minutes):
        """The open water-limit alarms, (parameter, severity), after a pass at each of the minutes."""
        for minute in minutes:
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=minute)))
        return sorted(farm_alarms().filter(clearance__isnull=True, source='water_limit').values_list('parameter', 'severity'))

    def test_it_raises_a_warning_that_says_the_figure_and_ends_on_a_newer_ph(self):
        self.acid()
        self.assertEqual(self.passed(0, 1), [(CALC, 'warning')])
        self.assertIn('Carbon dioxide, calculated (mg/L CO₂) 34.6 (warning)', farm_alarms().get(parameter=CALC).summary)
        self.acid(hours=0.5, ph='7.8')
        self.assertEqual(self.passed(2, 60, 120), [])

    def test_a_newer_temperature_alone_does_not_end_it(self):
        """The same pH at 17 °C gives less CO₂, but nobody has measured the water's pH since."""
        self.acid(ph='7.38')
        self.passed(0, 1)
        self.sample(hours=0.5, temperature_c='17')
        self.assertEqual(self.unit_water().why_calculated, [])
        self.assertEqual(self.passed(2, 60, 120), [(CALC, 'warning')])

    def test_a_co2_measured_since_ends_it(self):
        self.acid()
        self.passed(0, 1)
        self.sample(hours=0.5, co2_mg_l='5')
        self.assertEqual(self.passed(2, 60, 120), [])

    def test_a_newer_ph_raises_it_over_a_measured_co2_and_a_newer_one_ends_it(self):
        self.acid(hours=70, ph='7.6', co2_mg_l='5')
        self.assertEqual(self.passed(0, 1), [])
        self.acid(hours=2)
        self.assertEqual(self.passed(2, 3), [(CALC, 'warning')])
        self.acid(hours=0.5, ph='7.6')                                         # no CO₂ measured since: the newer pH is the evidence
        self.assertEqual(self.passed(4, 60, 120), [])

    def test_brackish_water_with_a_conductivity_raises_it_too(self):
        self.t1.water_type = 'brackish'
        self.t1.save()
        self.acid(conductivity_25_us_cm='20000')
        self.assertEqual(self.passed(0, 1), [(CALC, 'warning')])

    def test_a_calculated_co2_never_ends_the_alarm_of_a_measured_one(self):
        self.acid(hours=2, co2_mg_l='20')
        self.assertEqual(self.passed(0, 1), [(CO2, 'critical'), (CO2, 'warning')])
        self.acid(hours=0.5, ph='7.8')
        self.assertEqual(self.passed(2, 60, 120), [(CO2, 'critical'), (CO2, 'warning')])

    def test_it_is_critical_where_the_platform_owner_set_it_so(self):
        self.counts()
        self.acid()
        self.assertEqual(self.passed(0, 1), [(CALC, 'critical'), (CALC, 'warning')])

    def test_fish_that_left_the_stage_of_the_limit_say_so(self):
        """The check of 2027-01-02, 8: the eggs' limit alone is set; the first feeding ended the alarm with "No removed limit row found"."""
        from farm.models import WaterLimit
        WaterLimit.objects.filter(parameter='temperature_c').delete()
        WaterLimit.objects.create(species=self.salmon, parameter='temperature_c', stage='eggs', critical_high=8)
        batch = stock_fish(self.user, self.t2, 1000, '0.15', 30, species=self.salmon, input_stage='eggs')
        self.sample(self.t2, temperature_c='12')
        self.assertIn(('temperature_c', 'critical'), self.passed(0, 1))
        stock.record_weighing(self.user, unit=self.t2, batch=batch, day=self.now.date(), avg_weight_g=2)
        self.assertNotIn(('temperature_c', 'critical'), self.passed(2))
        cleared = farm_alarms().get(parameter='temperature_c', severity='critical')
        said = next(entry.changes for entry in AuditLog.objects.filter(entity_type='alarm', entity_id=str(cleared.pk)) if 'Cleared at' in entry.changes)
        self.assertEqual(said['Life stage'][1], 'No limit was removed. The limit is for Eggs, the fish are not of that stage any more, and no '
                                                'limit is set for the stage they are in.')

    def test_a_limit_removed_ends_it_with_that_cause(self):
        self.acid()
        self.passed(0, 1)
        self.co2_limit.soft_delete(self.user)
        self.assertEqual(self.passed(2), [])
        self.assertEqual(farm_alarms().get(parameter=CALC).clearance.cause, 'limit_removed')
