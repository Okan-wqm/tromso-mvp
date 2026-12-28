"""A site fed by the open sea's temperature (Site.temperature_source; farm/feeding/sea.py; the owner, 28.12.2026: a farm
chooses its sensors or Copernicus): which figure a ration, today and ahead, reads, and that every one says its source. The sea's
days are a test's own (the reader the seamap app registers is replaced), the farm is TemperatureProfileTests': 6,000 fish of
40 g in T-01, SFR 1 % at 10 °C and 2 % at 12 °C (0.5 % a degree), FCR 1.00."""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase
from django.urls import reverse

from ..feeding import ration, read as feeding_read, sea
from ..models import Site
from .helpers import site_data
from .test_production_plan import TemperatureProfileTests as ProfileCase
from .test_protocols import ProtocolTestCase

D = Decimal


class SeaTemperatureTests(ProfileCase):
    def setUp(self):
        super().setUp()
        self.site = self.t1.production_department.site
        self.asked = []
        self.days = {}

        def reader(sites, since):
            self.asked.append([site.pk for site in sites])
            return {site.pk: {self.today + timedelta(days=ahead): (D(value), self.today - timedelta(days=read), D(5))
                              for ahead, (value, read) in self.days.items()} for site in sites}
        patch = mock.patch.object(sea, '_reader', reader)
        patch.start()
        self.addCleanup(patch.stop)

    def choose(self, **days):
        """The site is fed by the sea; `days`: d0, d1, … (today, tomorrow, …) -> °C, or (°C, days since it was read)."""
        Site.objects.filter(pk=self.site.pk).update(type=Site.Type.SEA_CAGE, latitude=D('69.9'), longitude=D('16.6'),
                                                    temperature_source=Site.TemperatureSource.COPERNICUS)
        self.t1 = type(self.t1).objects.get(pk=self.t1.pk)
        self.days = {int(name[1:]): value if isinstance(value, tuple) else (value, 0) for name, value in days.items()}

    def board(self):
        found = feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]
        return found.production[0]


def only_here(case, base):
    """The tests of `base` are not run a second time by `case`."""
    for name in dir(base):
        if name.startswith('test_'):
            setattr(case, name, None)


only_here(SeaTemperatureTests, ProfileCase)


class RationTests(SeaTemperatureTests):
    def test_a_site_that_reads_its_own_measurements_never_asks_for_the_sea(self):
        ProtocolTestCase.water(self, '10')
        self.assertEqual(round(self.board().ration_kg, 6), D('2.4'))
        self.assertEqual(self.asked, [])

    def test_todays_ration_reads_the_seas_figure_and_says_so_beside_the_measured_one(self):
        # 11 °C: SFR 1.5 %, 40 g × 1.5 % × 6,000 = 3.6 kg; the 10 °C measured in the pen (2.4 kg) stays the water's
        ProtocolTestCase.water(self, '10')
        self.choose(d0='11')
        share = self.board()
        self.assertEqual(round(share.ration_kg, 6), D('3.6'))
        self.assertEqual(str(share.end.temperature_said), 'at 11.0 °C, Copernicus Marine’s model at 5 m')
        self.assertEqual(share.end.measured_temperature.value_c, D('10'))
        self.assertTrue(share.end.caps_growth)
        self.assertEqual(share.end.stand_in_note, '')
        page = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'}).content.decode()
        self.assertIn('at 11.0 °C, Copernicus Marine’s model at 5 m', page)

    def test_a_figure_read_some_days_ago_says_when(self):
        self.choose(d0=('11', 4))
        self.assertIn(f'read on {self.today - timedelta(days=4):%d.%m.%Y}', self.board().end.temperature_said)

    def test_a_day_without_a_figure_is_fed_by_the_measured_temperature_and_says_so(self):
        ProtocolTestCase.water(self, '10')
        self.choose(d1='12')
        share = self.board()
        self.assertEqual(round(share.ration_kg, 6), D('2.4'))
        self.assertEqual(str(share.end.temperature_said),
                         'at 10.0 °C, measured; Copernicus Marine has no temperature for this day')

    def test_without_a_figure_and_a_measurement_the_stand_ins_warning_stands(self):
        self.choose()
        self.assertIn('Copernicus Marine has no temperature for this day', self.board().end.stand_in_note)

    def test_outside_the_table_the_source_is_named(self):
        self.choose(d0='4')
        share = self.board()
        self.assertEqual(share.end.missing, ration.OUTSIDE_TABLE)
        self.assertEqual(str(share.end.why()), '4.0 °C, Copernicus Marine’s model at 5 m, is outside this table (10.0–12.0 °C).')


class PlanTests(SeaTemperatureTests):
    def sources(self):
        """[(°C, source)] of the plan's days, today first, as its file gives them."""
        return [(row[11], row[12]) for row in self.file(unit=self.t1)[2:]]

    def test_the_forecast_then_the_profile(self):
        self.profiles()
        self.choose(d0='11', d1='12', d2='10')
        found = self.sources()
        self.assertEqual(found[:3], [('11.0', 'Copernicus Marine'), ('12.0', 'Copernicus Marine'), ('10.0', 'Copernicus Marine')])
        self.assertEqual({source for _value, source in found[3:]}, {'Hall A'})

    def test_the_forecast_then_its_last_day_held(self):
        ProtocolTestCase.water(self, '10')
        self.choose(d0='11', d1='12', d2='11.5')
        found = self.sources()
        self.assertEqual(set(found[3:]), {('11.5', 'Copernicus Marine, last day held')})
        page = self.client.get(self.growth_url(self.t1))
        last = self.today + timedelta(days=2)
        said = [str(line) for line in page.context['props']['lines']]
        self.assertIn(f'The temperature of the open sea at the site: Copernicus Marine’s model at 5 m, '
                      f'{self.today:%d.%m.%Y}–{last:%d.%m.%Y}; 11.5 °C, Copernicus Marine’s model at 5 m, the figure of '
                      f'{last:%d.%m.%Y}, held.', said)
        self.assertFalse([line for line in said if 'measured temperature' in line], said)

    def test_the_kilos_follow_the_forecast(self):
        # today 11 °C, 1.5 %: 3.6 kg → 40.6 g; tomorrow 12 °C, 2 %: 40.6 × 0.02 × 6,000 = 4.872 kg
        self.choose(d0='11', d1='12')
        rows = self.file(unit=self.t1)
        self.assertEqual([row[4] for row in rows[2:4]], ['3.600', '4.872'])

    def test_a_list_and_the_batchs_plan_say_it(self):
        self.choose(d0='11', d1='12')
        self.set_target('41.5')
        lines = ' '.join(self.client.get(reverse('farm:productionplan_list'), {'ui': 'classic'})
                         .context['objects'][0]['forecast_said']['lines'])
        self.assertIn('Copernicus Marine’s model at 5 m', lines)


class ChoiceTests(SeaTemperatureTests):
    def test_only_a_sea_cage_site_can_choose_it(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Site.objects.filter(pk=self.site.pk).update(type=Site.Type.LAND_BASED,
                                                        temperature_source=Site.TemperatureSource.COPERNICUS)

    def test_the_sites_page_stores_the_choice_and_refuses_it_on_land(self):
        self.user.groups.add(self.role_of_sites())
        data = site_data(name='Offshore', code='OFF', type='sea_cage', latitude='69.9', longitude='16.6',
                         temperature_source='copernicus', sea_depth_m='8')
        self.assertIn(self.client.post(reverse('farm:site_create'), data).status_code, (204, 302))
        site = Site.objects.get(code='OFF')
        self.assertEqual((site.temperature_source, site.sea_depth_m), ('copernicus', 8))
        refused = self.client.post(reverse('farm:site_create'), {**data, 'name': 'Hall', 'code': 'HAL', 'type': 'land_based'})
        self.assertEqual(refused.context['form'].errors['temperature_source'],
                         ['Only a sea cage site can be fed by the open sea’s temperature.'])

    def role_of_sites(self):
        from .helpers import role
        return role('Site keeper', 'view_site', 'add_site', 'change_site')


class NeverTests(SimpleTestCase):
    def test_a_withdrawal_and_a_fast_never_read_the_seas_temperature(self):
        root = Path(sea.__file__).resolve().parents[1]
        for name in ('water/degree_days.py', 'health/withdrawal.py', 'handling/fasting.py', 'water/services.py'):
            text = root.joinpath(name).read_text(encoding='utf-8')
            self.assertNotIn('SeaBook', text, name)
            self.assertNotIn('feeding.sea', text, name)
            self.assertNotIn('temperature_source', text, name)
