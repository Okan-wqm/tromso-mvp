"""The fish one production unit at sea may hold, asked about where fish are put and never refused (farm/stock/at_sea.py; LAW-9,
akvakulturdriftsforskriften § 47a)."""
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.urls import reverse

from core.models import AuditLog, PlatformSettings

from ..models import ProductionDepartment, Site, StockOperation
from ..stock import services
from .helpers import make_species
from .test_stock import StockTestCase, make_unit

ROOM = 'More fish than the unit or its system may hold, accepted'


class SeaTestCase(StockTestCase):
    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name='Outer sound', code='OUT', timezone='UTC', type='sea_cage', latitude=69,
                                        longitude=18)
        self.moorings = ProductionDepartment.objects.create(site=self.site, name='Cages', code='CG')
        self.m1, self.m2 = (make_unit(code, self.moorings, length=50, width=50, depth=20) for code in ('M-01', 'M-02'))

    def shown(self, day):
        return services.shown_date(day)

    def entry(self):
        return AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')


class FishInOneUnitTests(SeaTestCase):
    def asked(self, call, *args, **kwargs):
        said = self.refused(call, *args, **kwargs)
        self.assertEqual(list(said), ['over_capacity_ack'])
        return said['over_capacity_ack'], call(*args, **kwargs, ack=True)

    def words(self, fish, days_ago, unit='M-01'):
        return [f'{unit} would hold {fish} fish on {self.shown(self.day(days_ago))}, above the 200,000 fish one unit at sea may '
                'hold (akvakulturdriftsforskriften § 47a). Tick the box below to go on anyway.']

    def test_one_fish_too_many_is_asked_about_stored_and_logged_with_the_limit_it_went_past(self):
        self.stock(unit=self.m2, count=200_000, weight='100', days_ago=5)                                # the law's number
        self.assertFalse(StockOperation.objects.latest('created_at').over_capacity_ack)
        said, _batch = self.asked(self.stock, unit=self.m1, count=200_001, weight='100', days_ago=5)
        self.assertEqual(said, self.words('200,001', 5))
        self.assertTrue(StockOperation.objects.latest('created_at').over_capacity_ack)
        entry = self.entry()
        self.assertEqual((entry.changes[ROOM], entry.changes['Limits gone past'], entry.severity),
                         ([None, {'msgid': 'Yes'}], [None, said[0]], 'critical'))

    def test_every_way_fish_come_in_is_asked(self):
        batch = self.stock(unit=self.m1, count=199_990, weight='100', days_ago=9)
        more = self.stock(unit=self.t1, count=1000, weight='100', days_ago=9)
        said, _done = self.asked(services.record_transfer, self.user, source=self.t1, batch=more, day=self.day(8),
                                 legs=[(self.m1, 100)], reason='density')
        self.assertEqual(said, self.words('200,090', 8))
        said, _done = self.asked(services.record_grading, self.user, source=self.t1, batch=more, day=self.day(7),
                                 outputs=[(self.m1, 10, Decimal(110), 'Large')], remainder_avg_weight_g=Decimal(100))
        self.assertEqual(said, self.words('200,100', 7))
        said, _done = self.asked(services.record_count_correction, self.user, unit=self.m1, batch=batch, day=self.day(6),
                                 count_delta=1, reason='counted again')
        self.assertEqual(said, self.words('200,101', 6))
        dead = self.mortality(batch, 200, days_ago=5, unit=self.m1)
        said, _done = self.asked(services.void, self.user, dead, 'typed twice')
        self.assertEqual(said, self.words('200,101', 5))
        self.user.user_permissions.add(Permission.objects.get(codename='change_platformsettings'))
        said, _done = self.asked(services.record_opening_balance, self.user, species=self.salmon, input_stage='smolt',
                                 origin='own_hatchery', stocked_on=self.day(200), day=self.day(4), year_class=2026,
                                 document='Count sheet', lines=[(self.m2, 200_005, Decimal(100))])
        self.assertEqual(said, self.words('200,005', 4, 'M-02'))

    def test_dead_fish_a_land_unit_and_cleaner_fish_are_not_asked_about(self):
        batch = self.stock(unit=self.m1, count=200_050, weight='100', days_ago=9, ack=True)
        self.mortality(batch, 10, days_ago=8, unit=self.m1)                         # over it still, and no fish came
        hall = make_unit('T-09', self.hall, length=50, width=50, depth=20)
        self.stock(unit=hall, count=200_050, weight='100', days_ago=9)
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', local_name='', cleaner_fish_type='lumpfish')
        self.stock(unit=self.m2, count=199_999, weight='100', days_ago=9)
        self.stock(unit=self.m2, count=9000, weight='30', days_ago=8, species=lump, provenance='farmed')
        self.assertEqual(StockOperation.objects.filter(over_capacity_ack=True).count(), 1)

    def test_the_number_is_the_farms_and_one_tick_answers_for_the_unit(self):
        PlatformSettings.objects.update(sea_unit_max_fish=1000)
        small = make_unit('M-03', self.moorings)                                                        # 5,000 kg
        said, _batch = self.asked(self.stock, unit=small, count=60_000, weight='100', days_ago=5)
        self.assertEqual(len(said), 2, said)
        self.assertIn('120 % of its max biomass', said[0])
        self.assertIn('above the 1,000 fish one unit at sea may hold', said[1])
        self.assertEqual(self.entry().changes['Limits gone past'], [None, ' '.join(said)])

    def test_the_drawer_and_the_stock_records_say_it_in_both_looks(self):
        self.stock(unit=self.m1, count=250_000, weight='100', days_ago=5, ack=True)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                drawer = self.client.get(reverse('farm:production_units'), {'unit': self.m1.pk, 'ui': look})
                self.assertContains(drawer, 'Unit at sea: 250,000 of at most 200,000 fish (125 %)')
                self.assertContains(drawer, ROOM)
                self.assertContains(self.client.get(reverse('farm:stock_records'), {'ui': look}), ROOM)
