"""What the store's pages show of takings (plan/medicine-stock/SPEC.md v2, 6.1, 7.2, 4.3; L2, M4, M7). Someone outside a
confidential work sees its takings as one anonymous row per day, location and lot ("Taken for confidential work"),
with the system's live hidden quantity and nothing else, after the day's visible rows, under no supplier and no other
kind than Issue; every stock figure counts them. A visible taking shows its treatment on the lot page only with
Treatments: Read. The Overview lists the store treatments still waiting for their medicine, to whoever may read them."""
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import sealing
from experiments.tests import world
from experiments.tests.world import person
from farm import withdrawal_gate
from farm.models import Treatment

from .. import read, services
from ..models import InventoryItem
from .test_draws import DrawFixtures

D = Decimal
KEEPER = ('inventory.view_inventoryoperation', 'inventory.add_inventoryoperation', 'inventory.delete_inventoryoperation',
          'inventory.view_storagelocation', 'farm.view_treatment')
ANONYMOUS = 'Taken for confidential work'
AMOUNTS_ONLY = 'Treatments in confidential work you are not part of are shown as amounts only.'


class AnonymousRowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_medicine(cls)
        cls.keeper = person('keeper', *KEEPER)

    def movements(self, user, **query):
        self.client.force_login(user)
        return self.client.get(reverse('inventory:storage'), {'tab': 'movements', **query})

    def test_an_outsider_sees_the_taking_as_one_anonymous_row_and_nothing_of_the_work(self):
        page = self.movements(self.keeper)
        # never as a row of its own (with its time and who recorded it), however the page is read (CI run 49160667947:
        # the page's operations were first read inside the system's read of what was entered again)
        self.assertNotIn(self.taking.pk, [row['operation'].pk for row in page.context['operations']
                                          if not row.get('anonymous')])
        [row] = [row for row in page.context['operations'] if row.get('anonymous')]
        self.assertEqual((row['date'], row['location'], row['lot'], row['quantity']),
                         (self.taking.date, self.cabinet, self.medicine_lot, D('0.400')))
        days = [row['date'] if row.get('anonymous') else row['operation'].date for row in page.context['operations']]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertContains(page, ANONYMOUS)
        self.assertNotContains(page, 'XQZ')
        for query, shown in (({'kind': 'issue'}, True), ({'kind': 'receipt'}, False),
                             ({'supplier': str(self.pharmacy.pk)}, False), ({'location': str(self.cabinet.pk)}, True)):
            with self.subTest(query=query):
                rows = self.movements(self.keeper, **query).context['operations']
                self.assertEqual(any(row.get('anonymous') for row in rows), shown)

    def test_the_work_sees_its_taking_and_a_voided_one_leaves_no_row(self):
        rows = self.movements(self.lead).context['operations']
        self.assertFalse(any(row.get('anonymous') for row in rows))
        self.assertIn(self.taking, [row['operation'] for row in rows])
        with sealing.as_viewer(self.boss):           # in its writer's reading, never the system's
            services.void(self.boss, self.taking, 'Typed twice')
        rows = self.movements(self.keeper, voided='1').context['operations']
        self.assertFalse(any(row.get('anonymous') for row in rows))

    def test_the_lot_page_says_the_amount_and_the_stock_counts_it(self):
        self.client.force_login(self.keeper)
        page = self.client.get(reverse('inventory:lot', args=[self.medicine_lot.pk]))
        [row] = page.context['anonymous']
        self.assertEqual((row['date'], row['location'], row['quantity']), (self.taking.date, self.cabinet, D('0.400')))
        self.assertContains(page, ANONYMOUS)
        self.assertContains(page, AMOUNTS_ONLY)
        self.assertNotContains(page, 'XQZ')
        stock = self.client.get(reverse('inventory:storage'), {'tab': 'stock'}).context['rows']
        [held] = [row for row in stock if row['bucket'].lot == self.medicine_lot]
        item = InventoryItem.objects.get(medicine=self.medicine)
        self.assertEqual(held['bucket'].quantity, D('1.6'))
        self.assertEqual(read.folds([item])[item.pk].balance((self.cabinet.pk, self.medicine_lot.pk), self.today),
                         D('1.6'))


class QueryCountTests(TestCase):
    """SPEC 7.3: the query counts are read with a reader who has hidden work (the store keeper outside X: the seal's
    condition is built for them), and with X's lead, from whom nothing is hidden. The pages that show takings read them
    in a fixed number of statements, however many takings X has: never one per taking, anonymous or not."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_medicine(cls)
        cls.keeper = person('keeper', *KEEPER)

    def counted(self):
        """{(reader, page): statements} of every page that shows takings, as each reader reads it."""
        pages = {'movements': (reverse('inventory:storage'), {'tab': 'movements'}),
                 'voided': (reverse('inventory:storage'), {'tab': 'movements', 'voided': '1'}),
                 'overview': (reverse('inventory:storage'), {}),
                 'lot': (reverse('inventory:lot', args=[self.medicine_lot.pk]), {}),
                 'treatments': (reverse('farm:treatments'), {})}
        found = {}
        for user in (self.keeper, self.lead):
            self.client.force_login(user)
            for name, (url, query) in pages.items():
                self.assertEqual(self.client.get(url, query).status_code, 200)     # its first read, with its caches
                with CaptureQueriesContext(connection) as queries:
                    self.assertEqual(self.client.get(url, query).status_code, 200)
                found[(user.username, name)] = len(queries)
        return found

    def test_the_pages_with_takings_do_not_read_one_statement_per_taking(self):
        # Takings of X's course (hidden from the keeper) and of an open course (shown to both), live and voided (each
        # voided one offered Enter again to the keeper): one of each first, then three more of each
        from inventory import services as store
        with withdrawal_gate.opened('test fixture: an open course from the store written straight in the database'):
            course = Treatment.objects.create(method='bath', medicine=self.medicine, reason='sea_lice',
                                              start_date=self.treatment.start_date, end_date=self.treatment.end_date,
                                              medicine_source='store', notes='open course')
            course.units.set([self.open_tank])

        def takings(count):
            for treatment in (self.treatment, course):
                for _each in range(count):
                    store.draw_for_treatment(self.boss, treatment=treatment, location=self.cabinet,
                                             lot=self.medicine_lot, day=self.taking.date, quantity=D('0.05'))
                    store.void(self.boss, store.draw_for_treatment(
                        self.boss, treatment=treatment, location=self.cabinet, lot=self.medicine_lot,
                        day=self.taking.date, quantity=D('0.05')), 'Typed twice')

        takings(1)
        one = self.counted()
        takings(3)
        self.assertEqual(self.counted(), one)


class LotPageTests(DrawFixtures):
    def test_a_taking_shows_its_treatment_only_with_treatments_read(self):
        self.take()
        url = reverse('inventory:lot', args=[self.medicine_lot().pk])
        page = self.client.get(url)
        [taken] = [row for row in page.context['lines'] if row.operation.kind == 'issue']
        self.assertEqual(taken.treatment, self.treatment)
        self.assertContains(page, 'Test Florfenicol for T-01')
        reader = person('store-only', 'inventory.view_inventoryoperation', 'inventory.view_storagelocation')
        self.client.force_login(reader)
        page = self.client.get(url)
        [taken] = [row for row in page.context['lines'] if row.operation.kind == 'issue']
        self.assertIsNone(taken.treatment)
        self.assertContains(page, 'a treatment')
        self.assertNotContains(page, 'T-01')


class WaitingListTests(DrawFixtures):
    def test_the_overview_lists_store_treatments_waiting_for_their_medicine(self):
        overview = lambda: self.client.get(reverse('inventory:storage')).context['waiting']       # noqa: E731
        self.assertEqual([row['treatment'] for row in overview()], [self.treatment])
        self.assertContains(self.client.get(reverse('inventory:storage')), 'Waiting for their medicine from the store')
        self.take()
        self.assertEqual(overview(), [])
        self.course()
        reader = person('store-only', 'inventory.view_inventoryoperation', 'inventory.view_storagelocation')
        self.client.force_login(reader)
        self.assertEqual(overview(), [])
