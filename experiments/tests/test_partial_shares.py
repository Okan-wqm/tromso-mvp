"""A share of a part never shows more of the data part than someone with no share sees (REVIEW-6 §4, F6-7, main's
side). A share of X's water or of its systems shows X's tanks (the systems part), never their fish: the stock is the
data part. The fish stocked into X's third tank BEFORE its cell began were folded with every line of their batch, the
in-cell death included, so the holder of the water or the systems read the tank's count as the system keeps it, while
an outsider reads nothing of it. Production units is the page; `stock_of` is the read every stock page shares."""
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.models import Tank
from farm.stock import read as stock_read, services as stock_services
from farm.tests.helpers import stock_fish

from ..models import ExperimentShare
from . import world
from .test_confidential import in_look

# The batch stocked into X's third tank before the cell: its code and name never reach the holders of a part
# without the data.
EARLY = 'BQZ'


class PartialShareCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.tank = cls.sealed_tanks[2]
        cls.early = stock_fish(cls.boss, cls.tank, 300, '45', days_ago=world.BEGAN + 2, species=cls.salmon,
                               name=f'{EARLY} early batch')
        stock_services.record_mortality(cls.boss, unit=cls.tank, batch=cls.early, day=cls.today - timedelta(days=1),
                                        count=7, cause='unknown')
        everything = world.area_perms(exclude_apps=('reports',))
        cls.holders = []
        for part in ('water', 'systems'):
            holder = world.person(f'{part}holder', *everything)
            ExperimentShare.objects.create(experiment=cls.experiment, user=holder, part=part, reason='Audit',
                                           valid_until=timezone.now() + timedelta(days=5))
            cls.holders.append(holder)

    def figures(self, user):
        """{unit id: (fish, biomass, deaths, batches)} of the units with fish, as `stock_of` reads them for `user`."""
        with sealing.as_viewer(user):
            stock = stock_read.stock_of(list(Tank.objects.all()))
        return {pk: (item.count, item.biomass_kg, item.deaths, sorted(share.batch.code for share in item.shares))
                for pk, item in stock.items()}


class StockReadTests(PartialShareCase):
    def test_the_holder_of_the_water_or_the_systems_reads_the_stock_an_outsider_reads(self):
        outsider = self.figures(self.staff)
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                with sealing.as_viewer(holder):
                    self.assertTrue(Tank.objects.filter(pk=self.tank.pk).exists())       # they see the tank
                self.assertEqual(self.figures(holder), outsider)

    def test_whoever_reads_the_data_reads_the_fish_as_the_system_keeps_them(self):
        lead = self.figures(self.lead)
        self.assertEqual(lead[self.tank.pk][0], 293)
        self.assertEqual(lead[self.tank.pk][2], 7)
        with sealing.system('a test: the stock as stored'):
            system = stock_read.stock_of(list(Tank.objects.all()))
        self.assertEqual(system[self.tank.pk].count, 293)


class ProductionUnitsTests(PartialShareCase):
    def page(self, user, look=''):
        client = in_look(Client(), look)
        client.force_login(user)
        response = client.get(reverse('farm:production_units'))
        self.assertEqual(response.status_code, 200)
        return response

    def stock_shown(self, response):
        """What the page shows of the stock: its stocked units, its biomass, and each row's fish."""
        context = response.context
        return (context['stocked'], context['biomass'],
                {row['unit'].pk: (row['stock'].count, row['stock'].biomass_kg,
                                  sorted(share.batch.code for share in row['stock'].shares))
                 for row in context['rows'] if row['stock'] is not None})

    def test_the_page_shows_a_holder_the_stock_an_outsider_sees(self):
        outsider = self.stock_shown(self.page(self.staff))
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                response = self.page(holder)
                self.assertIn(self.tank.pk, {row['unit'].pk for row in response.context['rows']})
                self.assertEqual(self.stock_shown(response), outsider)

    def test_the_early_batch_is_never_named_to_a_holder(self):
        for holder in self.holders:
            for look in ('', 'next'):
                with self.subTest(holder=holder.username, look=look):
                    text = world.page_text(self.page(holder, look))
                    self.assertIn(self.tank.code, text)
                    self.assertNotIn(EARLY, text)
                    self.assertNotIn(self.early.code, text)

    def test_the_drawer_shows_a_holder_no_fish_and_only_what_an_outsider_reads(self):
        """The tank's drawer, where a unit's fish, deaths and history are detailed: no fish, and of its history only the
        operations an outsider reads too (the stocking before the cell names the batch to everyone; the death in the
        cell is not there)."""
        from farm.models import StockOperation
        with sealing.as_viewer(self.staff):
            open_to_all = set(StockOperation.all_objects.values_list('pk', flat=True))
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                client = Client()
                client.force_login(holder)
                response = client.get(reverse('farm:production_units'), {'unit': str(self.tank.pk)})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['drawer'], self.tank)
                self.assertIsNone(response.context['drawer_stock'])
                self.assertEqual(response.context['batch_rows'], [])
                shown = {item['operation'].pk for item in response.context['history']}
                self.assertTrue(shown)
                self.assertLessEqual(shown, open_to_all)
