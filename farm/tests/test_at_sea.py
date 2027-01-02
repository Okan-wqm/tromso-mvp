"""Three rules of the law for a site at sea, asked about where fish are put and never refused (farm/stock/at_sea.py): the fish one
production unit may hold (LAW-9, akvakulturdriftsforskriften § 47a), the density of an open cage (LAW-7, § 25) and the fallow
after a production cycle (LAW-10, § 40)."""
import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog, PlatformSettings

from .. import withdrawal_gate
from ..models import ProductionDepartment, Site, StockOperation, Tank
from ..stock import at_sea, read, services
from .helpers import correction_window, leave_without_site, make_facility, make_species
from .test_stock import StockTestCase, make_unit

MODAL = {'X-Modal': '1'}
FALLOW = 'Stocked before the site’s fallow was over, accepted'
ROOM = 'More fish than the unit, its system or its site may hold, accepted'


def make_cage(code, department, **fields):
    """An open cage of 5 m by 5 m by 4 m, 100 m³, that its owner lets hold 100 kg/m³."""
    values = {'cage_type': 'floating', 'shape': 'square', 'length': 5, 'depth': 4, 'max_density_kg_m3': 100,
              'water_type': 'saltwater', **fields}
    unit = Tank.objects.create(name=f'Cage {code}', code=code, kind='cage', production_department=department,
                               status='preparing', **values)
    unit.refresh_from_db()
    return unit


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

    def leave(self, unit, batch, days_ago, count=1000):
        return services.record_harvest(self.user, unit=unit, batch=batch, day=self.day(days_ago), count=count,
                                       measured_weight_kg=Decimal(count) / 10, facility=self.facility)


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


class CageDensityTests(SeaTestCase):
    """LAW-7: salmon and rainbow trout at more than 25 kg/m³ in an open cage, whatever the unit's own max density is."""

    def setUp(self):
        super().setUp()
        self.c1 = make_cage('C-01', self.moorings)                                  # 100 m³, own max 100 kg/m³

    def words(self, density, days_ago, estimated=''):
        return [f'C-01 would hold {estimated}{density} kg/m³ on {self.shown(self.day(days_ago))}, above the 25 kg/m³ salmon and '
                'rainbow trout may stand at in an open cage (akvakulturdriftsforskriften § 25; a slaughter cage is not bound by '
                'it). Tick the box below to go on anyway.']

    def test_a_cage_above_25_kg_is_asked_about_stored_and_logged(self):
        batch = self.stock(unit=self.c1, count=2500, weight='1000', days_ago=5)                          # 25 kg/m³: may be
        self.assertFalse(StockOperation.objects.latest('created_at').over_capacity_ack)
        more = self.stock(unit=self.t1, count=100, weight='1000', days_ago=5)
        move = dict(source=self.t1, batch=more, day=self.day(4), legs=[(self.c1, 1)], reason='density')
        said = self.refused(services.record_transfer, self.user, **move)
        self.assertEqual(said, {'over_capacity_ack': self.words('25.01', 4)})
        services.record_transfer(self.user, **move, ack=True)
        entry = self.entry()
        self.assertEqual((entry.changes[ROOM], entry.changes['Limits gone past'], entry.severity),
                         ([None, {'msgid': 'Yes'}], [None, said['over_capacity_ack'][0]], 'critical'))
        dead = self.mortality(batch, 100, days_ago=3, unit=self.c1)                                      # asked no more ...
        self.assertEqual(self.refused(services.void, self.user, dead, 'typed twice'),                    # ... but of its void
                         {'over_capacity_ack': self.words('25.01', 3)})

    def test_who_is_not_bound_and_the_setting(self):
        self.stock(unit=self.m1, count=1_500_000 // 1000, weight='1000', days_ago=5)
        closed = make_unit('T-SEA', self.moorings)                                          # a tank: water in and out
        self.stock(unit=closed, count=4000, weight='1000', days_ago=5)
        halibut = make_species('HAL', 'Atlantic halibut', 'Hippoglossus hippoglossus', local_name='', freshwater=False)
        self.stock(unit=self.c1, count=4000, weight='1000', days_ago=5, species=halibut)
        for number, form in enumerate((Site.ProductionForm.SETTEFISK, Site.ProductionForm.OTHER), 2):
            Site.objects.filter(pk=self.site.pk).update(production_form=form)
            self.stock(unit=make_cage(f'C-0{number}', self.moorings), count=4000, weight='1000', days_ago=5)
        self.assertFalse(StockOperation.objects.filter(over_capacity_ack=True).exists())
        PlatformSettings.objects.update(cage_max_density=Decimal('12.5'))
        for number, form in enumerate((Site.ProductionForm.MATFISK, Site.ProductionForm.STAMFISK, ''), 4):
            Site.objects.filter(pk=self.site.pk).update(production_form=form)
            said = self.refused(self.stock, unit=make_cage(f'C-0{number}', self.moorings), count=1251, weight='1000', days_ago=5)
            self.assertIn('would hold 12.51 kg/m³', said['over_capacity_ack'][0])
            self.assertIn('above the 12.50 kg/m³', said['over_capacity_ack'][0])

    def test_both_limits_of_one_cage_are_said_over_one_tick(self):
        said = self.refused(self.stock, unit=self.c1, count=11_000, weight='1000', days_ago=5)
        self.assertEqual((list(said), len(said['over_capacity_ack'])), (['over_capacity_ack'], 2))
        self.assertIn('110 % of its max biomass', said['over_capacity_ack'][0])
        self.assertEqual(said['over_capacity_ack'][1:], self.words('110.0', 5))

    def test_the_drawer_says_it_in_both_looks(self):
        self.stock(unit=self.c1, count=3000, weight='1000', days_ago=5, ack=True)
        self.assertEqual(self.refused(self.stock, unit=make_cage('C-02', self.moorings), count=2750, weight='1000', days_ago=5),
                         {'over_capacity_ack': [self.words('27.5', 5)[0].replace('C-01', 'C-02')]})        # the same decimals
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                drawer = self.client.get(reverse('farm:production_units'), {'unit': self.c1.pk, 'ui': look})
                self.assertContains(drawer, 'Open cage: 30.0 of at most 25 kg/m³ (akvakulturdriftsforskriften § 25)')
                self.assertContains(drawer, 'Above its max')


class MonthsTests(SimpleTestCase):
    def test_a_month_ends_on_the_same_day_or_on_its_last(self):
        for day, months, end in ((date(2026, 1, 10), 2, date(2026, 3, 10)), (date(2026, 12, 31), 2, date(2027, 2, 28)),
                                 (date(2027, 12, 30), 2, date(2028, 2, 29)), (date(2026, 11, 1), 1, date(2026, 12, 1)),
                                 (date(2026, 10, 31), 14, date(2027, 12, 31))):
            self.assertEqual(at_sea.months_after(day, months), end)


@correction_window(200)
class FallowTests(SeaTestCase):
    def setUp(self):
        super().setUp()
        self.facility = make_facility()
        self.first = self.stock(unit=self.m1, count=1000, weight='100', days_ago=150)
        self.leave(self.m1, self.first, 100)
        self.free = at_sea.months_after(self.day(100), 2)
        self.free_ago = (self.today - self.free).days

    def standing(self):
        return at_sea.standing([self.site])[self.site.pk].said(self.today)

    def restock(self, days_ago, **fields):
        return self.stock(unit=fields.pop('unit', self.m2), count=500, weight='100', days_ago=days_ago, **fields)

    def asked(self, call, *args, **kwargs):
        said = self.refused(call, *args, **kwargs)
        self.assertEqual(list(said), ['fallow_ack'])
        done = call(*args, **kwargs, fallow_ack=True)
        operation = StockOperation.objects.latest('created_at')
        self.assertTrue(operation.fallow_ack)
        self.assertEqual((self.entry().changes[FALLOW], self.entry().changes['Limits gone past'], self.entry().severity),
                         ([None, {'msgid': 'Yes'}], [None, said['fallow_ack'][0]], 'critical'))
        return said['fallow_ack'], done

    def test_the_first_fish_before_the_fallow_is_over_are_asked_about_and_the_rounds_after_them_are_not(self):
        said, _batch = self.asked(self.restock, self.free_ago + 1)
        self.assertEqual(said, [
            f'Outer sound stands fallow until {self.shown(self.free)}: its last production fish left on '
            f'{self.shown(self.day(100))}, and a site at sea stands without them for at least 2 months after each production '
            'cycle (akvakulturdriftsforskriften § 40). Tick the box below to put fish there anyway.'])
        self.restock(self.free_ago, unit=self.m1)                                   # the second round of the same cycle
        self.assertEqual(StockOperation.objects.filter(fallow_ack=True).count(), 1)
        self.assertEqual(self.standing(), f'Production fish since {self.shown(self.day(self.free_ago + 1))}, before its fallow '
                                          f'was over: the last ones left on {self.shown(self.day(100))}, free from '
                                          f'{self.shown(self.free)}')

    def test_it_is_the_same_however_far_back_the_first_read_goes(self):
        """Only the last cycle is read: from a few years back, and further back for a site whose last empty day lies before."""
        everything = read.production_changes([self.site.pk])[self.site.pk]
        for days in (1, 40, 99, 100, 101, 149, 150, 151, 4000):
            with self.subTest(days=days), mock.patch.object(at_sea, 'LOOKED_BACK', timedelta(days=days)):
                self.assertEqual(self.standing(), f'Over since {self.shown(self.free)}: the last production fish left on '
                                                  f'{self.shown(self.day(100))}')
                self.assertIn('fallow_ack', self.refused(self.restock, self.free_ago + 1))
                since = self.day(days)
                part = read.production_changes([self.site.pk], since=since).get(self.site.pk, [])
                before = sum(fish for day, _order, _pk, fish in everything if day < since)
                self.assertEqual(part, [(since - timedelta(days=1), 0, None, before)] * bool(before)
                                 + [event for event in everything if event[0] >= since])
        self.restock(self.free_ago - 5)
        with mock.patch.object(at_sea, 'LOOKED_BACK', timedelta(days=1)):
            self.assertEqual(self.standing(), f'Production fish since {self.shown(self.day(self.free_ago - 5))}')

    def test_from_the_day_it_is_over_nothing_is_asked_and_the_months_are_the_farms(self):
        PlatformSettings.objects.update(fallow_months=3)
        self.refused(self.restock, self.free_ago)
        PlatformSettings.objects.update(fallow_months=2)
        self.restock(self.free_ago)
        self.assertFalse(StockOperation.objects.latest('created_at').fallow_ack)
        self.assertEqual(self.standing(), f'Production fish since {self.shown(self.free)}')

    def test_fish_moved_and_graded_into_the_site_and_an_opening_balance_are_asked_too(self):
        on_land = self.stock(unit=self.t1, count=1000, weight='100', days_ago=98)
        _said, moved = self.asked(services.record_transfer, self.user, source=self.t1, batch=on_land, day=self.day(97),
                                  legs=[(self.m1, 100)], reason='density')
        services.void(self.user, moved, 'the wrong unit')                           # a voided one counts for nothing
        _said, graded = self.asked(
            services.record_grading, self.user, source=self.t1, batch=on_land, day=self.day(96),
            outputs=[(self.m1, 100, Decimal(110), 'Large')], remainder_avg_weight_g=Decimal(100))
        services.void(self.user, graded, 'the wrong unit')
        self.user.user_permissions.add(Permission.objects.get(codename='change_platformsettings'))
        taken = {'species': self.salmon, 'input_stage': 'smolt', 'origin': 'own_hatchery', 'day': self.day(2),
                 'year_class': 2026, 'document': 'Count sheet', 'lines': [(self.m2, 100, Decimal(300))]}
        self.asked(services.record_opening_balance, self.user, stocked_on=self.day(90), **taken)

    def test_fish_taken_over_were_there_from_the_day_they_were_stocked(self):
        """Taken over inside the days the ledger had the site empty: it was not, so nothing is asked and no fallow is said."""
        self.user.user_permissions.add(Permission.objects.get(codename='change_platformsettings'))
        services.record_opening_balance(self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery',
                                        stocked_on=self.day(140), day=self.day(96), year_class=2026, document='Count sheet',
                                        lines=[(self.m2, 100, Decimal(300))])
        self.restock(95, unit=self.m1)                              # the site was never empty: a round beside them
        self.assertEqual(self.standing(), f'Production fish since {self.shown(self.day(150))}')

    def test_cleaner_fish_a_move_inside_the_site_a_void_and_a_site_on_land_are_not_asked(self):
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', local_name='', cleaner_fish_type='lumpfish')
        cleaners = self.restock(95, species=lump, provenance='farmed')                      # they may stay in the fallow
        self.assertEqual(self.standing(), f'Over since {self.shown(self.free)}: the last production fish left on '
                                          f'{self.shown(self.day(100))}')
        services.record_transfer(self.user, source=self.m2, batch=cleaners, day=self.day(94), legs=[(self.m1, 100)],
                                 reason='density')
        [harvest] = StockOperation.objects.filter(kind='harvest')
        services.void(self.user, harvest, 'typed twice')                                    # the fish are there again
        services.record_transfer(self.user, source=self.m1, batch=self.first, day=self.day(93), legs=[(self.m2, 1000)],
                                 reason='density')
        hall = self.stock(unit=self.t1, count=1000, weight='100', days_ago=90)
        self.leave(self.t1, hall, 80)
        self.stock(unit=self.t1, count=1000, weight='100', days_ago=79)
        self.assertFalse(StockOperation.all_objects.filter(fallow_ack=True).exists())
        self.assertNotIn(self.bergen.pk, at_sea.standing([self.bergen, self.site]))

    def test_the_site_says_until_when_and_why_and_not_known_without_a_record(self):
        PlatformSettings.objects.update(fallow_months=5)
        until = f'Until {self.shown(at_sea.months_after(self.day(100), 5))} at the earliest: the last production fish left on ' \
                f'{self.shown(self.day(100))}'
        new = Site.objects.create(name='New sound', code='NEW', timezone='UTC', type='sea_cage', latitude=69, longitude=18)
        make_unit('N-01', ProductionDepartment.objects.create(site=new, name='Cages', code='NC'))
        self.user.user_permissions.add(Permission.objects.get(codename='view_site'))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                sites = self.client.get(reverse('farm:site_list'), {'ui': look})
                self.assertContains(sites, until)
                self.assertContains(sites, 'Not known: no production fish that left the site are in the stock records')
                drawer = self.client.get(reverse('farm:production_units'), {'unit': self.m2.pk, 'ui': look})
                self.assertContains(drawer, f'Fallow of the site: {until}')

    def test_a_unit_whose_department_has_no_site_opens_and_says_nothing_of_a_fallow(self):
        loose = make_unit('L-01', leave_without_site(ProductionDepartment.objects.create(site=self.site, name='Old', code='OLD')))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                drawer = self.client.get(reverse('farm:production_units'), {'unit': loose.pk, 'ui': look})
                self.assertContains(drawer, 'L-01')
                self.assertNotContains(drawer, 'Fallow of the site')

    def test_fish_in_a_cage_whose_department_has_no_site_can_still_be_recorded(self):
        """Rows from before F-212: the law's density holds, and there is no site to ask of (LAW-7, LAW-8)."""
        old = ProductionDepartment.objects.create(site=self.site, name='Old', code='OLD')
        cage = make_cage('L-02', old)
        batch = self.stock(unit=cage, count=2500, weight='1000', days_ago=5)
        leave_without_site(old)
        found = dict(unit=cage, batch=batch, day=self.today, count_delta=1, reason='counted again')
        self.assertIn('above the 25 kg/m³',
                      self.refused(services.record_count_correction, self.user, **found)['over_capacity_ack'][0])
        services.record_count_correction(self.user, **found, ack=True)
        self.mortality(batch, 5, days_ago=0, unit=cage)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:production_units'), {'unit': cage.pk, 'ui': look}), 'Open cage: 25.0')

    def test_the_dialog_asks_with_its_box_and_the_stock_records_say_it(self):
        url = reverse('farm:stock_input')
        data = {'token': str(uuid.uuid4()), 'species': self.salmon.pk, 'input_stage': 'smolt',
                'input_date': self.day(95).isoformat(), 'count': '500', 'avg_weight_g': '100', 'origin': 'own_hatchery',
                'medicine_before': 'none', 'units-TOTAL_FORMS': 1, 'units-INITIAL_FORMS': 0, 'units-0-unit': str(self.m2.pk),
                'units-0-count': '500'}
        for look in ('classic', 'next'):
            answer = self.client.post(f'{url}?ui={look}', data, headers=MODAL)
            self.assertContains(answer, 'Outer sound stands fallow until', status_code=422)
            self.assertContains(answer, 'Put fish on the site before its fallow is over', status_code=422)
        self.assertEqual(self.client.post(url, {**data, 'fallow_ack': 'on'}, headers=MODAL).status_code, 204)
        self.assertContains(self.client.get(reverse('farm:stock_records'), {'ui': 'classic'}), FALLOW)
        page = props_of(self.client.get(reverse('farm:stock_records'), {'ui': 'next'}).content.decode(), 'list-page')
        self.assertIn(FALLOW, [chip['text'] for row in page['table']['rows'] for chip in row['cells']['operation']['chips']])

    @withdrawal_gate.opened('test fixture: a stock operation written straight in the database')
    def test_the_database_keeps_the_tick_to_the_operations_that_put_fish_somewhere(self):
        with self.assertRaisesMessage(IntegrityError, 'chk_stock_operations_fallow_ack_on_placing'), transaction.atomic():
            StockOperation.objects.create(kind='mortality', date=self.today, fallow_ack=True)
