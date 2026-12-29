"""From the sea's days as they are kept to the ration on the meal board: the reader the app registers with the farm
(seamap/apps.py) is the one asked, nothing in between is a test's own."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from farm.feeding import read as feeding_read, sea
from farm.models import Site
from farm.tests.test_production_plan import TemperatureProfileTests as ProfileCase
from farm.tests.test_protocols import ProtocolTestCase
from farm.tests.test_sea_temperature import only_here
from seamap import history, services


class KeptSeaTests(ProfileCase):
    """6,000 fish of 40 g in T-01, SFR 1 % at 10 °C and 2 % at 12 °C (0.5 % a degree); 10 °C measured in the pen."""

    def setUp(self):
        super().setUp()
        ProtocolTestCase.water(self, '10')
        self.site = self.t1.production_department.site
        Site.objects.filter(pk=self.site.pk).update(type=Site.Type.SEA_CAGE, latitude='69.9', longitude='16.6',
                                                    temperature_source=Site.TemperatureSource.COPERNICUS)
        self.site.refresh_from_db()

    def keep(self, first, last, value):
        place = services.keep_place(self.site, 'temperature', self.today, {
            'dataset': 'ARCTIC_ANALYSISFORECAST_PHY_002_001/cmems_mod_arc_phy_anfc_6km_detided_P1D-m_202311/thetao', 'level': '-6',
            'latitude': Decimal('69.9'), 'longitude': Decimal('16.7'), 'begins': self.today - timedelta(days=700),
            'ends': self.today + timedelta(days=8)})
        services.keep_days(place, {self.today + timedelta(days=day): value for day in range(first, last + 1)}, self.today)

    def share(self):
        found = feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]
        return found.production[0]

    def test_the_apps_reader_is_the_one_registered(self):
        self.assertIs(sea._reader, history.temperatures)

    def test_the_kept_figure_reaches_the_board_with_its_depth_and_distance(self):
        # 11 °C: 1.5 % of 240 kg = 3.6 kg; 0.1° of longitude at 69.9° N is 3.8 km
        self.keep(-10, 8, 11.0)
        share = self.share()
        self.assertEqual(round(share.ration_kg, 6), Decimal('3.6'))
        self.assertEqual(str(share.end.temperature_said), 'at 11.0 °C, Copernicus Marine’s model at 6 m, 3.8 km from the site')
        self.assertIn('3.8 km from the site', self.client.get(reverse('farm:meal_board'), {'ui': 'classic'}).content.decode())

    def test_the_estimate_reads_the_seas_past_days(self):
        # yesterday 7.2 kg given: the sea's 12 °C counts growth up to 4.8 kg (40.8 g); the pen was not measured yesterday, so
        # nothing caps it there (41.2 g)
        self.record(kilos='7.2', days_ago=1)
        self.keep(-10, 8, 12.0)
        self.assertEqual(round(self.share().end.weight_g, 4), Decimal('40.8'))
        Site.objects.filter(pk=self.site.pk).update(temperature_source=Site.TemperatureSource.MEASURED)
        self.t1 = type(self.t1).objects.get(pk=self.t1.pk)
        self.assertEqual(round(self.share().end.weight_g, 4), Decimal('41.2'))

    def test_a_history_half_read_says_so(self):
        self.record(kilos='1', days_ago=3)              # the estimate reads the days since
        self.keep(-1, 8, 11.0)
        self.assertIn('the days before are still being read', str(self.share().end.temperature_said))


only_here(KeptSeaTests, ProfileCase)
