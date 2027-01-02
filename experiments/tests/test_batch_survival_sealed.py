"""7-G2 and confidentiality: a batch's survival since it was stocked counts the deaths of every unit the batch was in. Part
of the open batch is moved into X's third tank, a sealed cell, and five of those fish die there: a person outside X must
never be given a batch figure made with deaths they may not see (they could take the open tank's own figures from it and
learn the trial's mortality), so the batch's survival is not shown to them, with the reason; X's lead, who sees every
line of the batch, reads it: 1,000 stocked, 5 dead, 99.5 %. The stay's survival in the open tank is the open tank's own
history and is the same for both."""
import re
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from core.island_props import props_of
from farm import withdrawal_gate
from farm.models import FeedingRecord, StockMovement, StockOperation, Treatment
from farm.models.stock import AdjustmentReason
from farm.stock import services as stock_services
from farm.tests.test_production_plan import MANIFEST

from ..models import Member, ReplicateUnit
from . import world
from .test_confidential import in_look

HIDDEN = 'part of the batch is in confidential work'
# What a stay's own figures say when some of its lines lie in a confidential cell the person may not read (REVIEW-1 M5).
STAY_HIDDEN = 'part of this stay is in confidential work'


class SealedBatchSurvivalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)                         # 100 of the open batch's fish moved into X's third tank
        stock_services.record_mortality(cls.boss, unit=cls.sealed_tanks[2], batch=cls.open_batch,
                                        day=cls.today - timedelta(days=1), count=5, cause='disease')

    def drawer(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('farm:production_units'), {'unit': self.open_tank.pk, 'ui': 'classic'})
        self.assertEqual(response.status_code, 200)
        return world.page_text(response)

    def test_an_outsider_is_never_given_a_batch_figure_made_with_hidden_deaths(self):
        html = self.drawer(self.staff)
        self.assertIn(HIDDEN, html)
        self.assertNotIn('99.5 %', html)
        self.assertIn('Survival here', html)                       # the open tank's own figure stays

    def test_the_trials_lead_reads_it(self):
        html = self.drawer(self.lead)
        self.assertIn('99.5 %', html)
        self.assertNotIn(HIDDEN, html)

    def test_every_surface_of_the_batch_figure_withholds_it_in_both_looks(self):
        """REVIEW-1 L6: the list's sub under the stay's figure (both looks), the monitoring card (both looks) and the
        batch plan read the same BatchShare.batch_survival; each says the reason, none the figure."""
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                listed = page(self, self.staff, 'farm:production_units', look)
                self.assertNotIn('batch 99.5 %', listed)
                card = monitoring_card(self, self.staff, self.open_tank, look)
                self.assertIn(HIDDEN, card)
                self.assertNotIn('99.5 %', card)
                lead = monitoring_card(self, self.lead, self.open_tank, look)
                self.assertIn('99.5 %', lead)
        with self.settings(ISLANDS_MANIFEST=MANIFEST):
            plan = page(self, self.staff, 'farm:batch_plan', 'next', batch=self.open_batch.pk)
        self.assertIn('Batch survival: not shown, part of the batch is in confidential work.',
                      ' '.join(props_of(plan, 'list-page')['lines']))


def build_past_cell(cls):
    """PastCellStayTests' world: X's third tank was in X's cell until yesterday; 100 of the open batch's fish moved in two
    days ago, inside the cell, and 5 of them died there yesterday. Today the tank is open, and 95 fish are there."""
    world.build_open(cls)
    world.build_sealed(cls)                         # 100 of the open batch's fish moved into X's third tank
    cls.tank = cls.sealed_tanks[2]
    stock_services.record_mortality(cls.boss, unit=cls.tank, batch=cls.open_batch,
                                    day=cls.today - timedelta(days=1), count=5, cause='disease')
    with sealing.system('a test: the third tank of X leaves the cell yesterday'):
        ended = ReplicateUnit.objects.filter(pk=cls.placements[2].pk).update(until_on=cls.today - timedelta(days=1))
    assert ended == 1, ended


# The guard of every stock write (farm.stock.services.refuse_withheld): what a person outside a cell is told of a record
# dated inside it, and nothing more.
GUARD = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
         'void its stock or its feeding.')


class PastCellCountCorrectionTests(TestCase):
    """REVIEW-2 H1: a count correction dated inside a past cell (PastCellStayTests' world). The tank is open today, so a
    person with the stock right may record on it. A recount dated yesterday, inside the cell, was answered from the
    system's book of that day before any guard: "… is more than 10 % of the 95 fish in the book" (the cell's deaths) or
    "No fish of B are in T on D" (the days the batch was not there), one request a day giving the cell's daily stock.
    Now the guard of rows dated inside a cell answers first, with nothing of the day; X's lead is asked, with the 95."""

    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        rights = world.area_perms(actions=('view', 'add'), exclude_apps=('reports',))
        cls.writer = world.person('writer', *rights)                       # outside X
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)       # X's team (X has its lead)

    def refused(self, user, days_ago, count=1_000_000):
        with self.assertRaises(ValidationError) as caught:
            stock_services.record_count_correction(user, unit=self.tank, batch=self.open_batch,
                                                   day=self.today - timedelta(days=days_ago), count_delta=count,
                                                   reason='Counted at the sea transfer')
        return caught.exception.message_dict

    def test_an_outsider_is_given_the_guards_refusal_and_nothing_of_the_day(self):
        self.assertTrue(self.writer.has_perm(stock_services.RECORD))
        before = (StockOperation.objects.count(), StockMovement.objects.count())   # X's escape is an adjustment too
        # yesterday: 95 fish in the book, the cell's deaths among them
        self.assertEqual(self.refused(self.writer, 1), {NON_FIELD_ERRORS: [GUARD]})
        # three days ago: the batch was not in the tank yet (it came in two days ago, inside the cell)
        self.assertEqual(self.refused(self.writer, 3), {NON_FIELD_ERRORS: [GUARD]})
        # refused after its lines were written: nothing of the attempt is left
        self.assertEqual((StockOperation.objects.count(), StockMovement.objects.count()), before)
        self.assertFalse(StockMovement.objects.filter(reason=AdjustmentReason.COUNT_CORRECTION).exists())

    def test_the_dialog_says_nothing_of_the_day_either(self):
        client = Client()
        client.force_login(self.writer)
        sent = client.post(reverse('farm:stock_count', args=[self.tank.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.open_batch.pk),
            'date': (self.today - timedelta(days=1)).isoformat(), 'direction': 'more', 'count': '1000000',
            'reason': 'Counted at the sea transfer'}, headers={'X-Modal': '1'})
        self.assertEqual(sent.status_code, 422)
        self.assertNotContains(sent, 'fish in the book', status_code=422)
        self.assertNotContains(sent, 'No fish of', status_code=422)

    def test_xs_lead_is_asked_with_the_book_of_the_day(self):
        [message] = self.refused(self.member, 1)['large_count_ack']
        self.assertIn('is more than 10 % of the 95 fish in the book', message)
        self.assertEqual(set(self.refused(self.member, 3)), {'count'})

    def test_a_feeding_dated_inside_the_cell_is_refused_before_its_ten_percent_question(self):
        """The same class in the feeding's write: its 10 % question says the biomass estimated at the start of its day
        (farm.feeding.read.threshold_of, as the system); dated inside the cell, it is the cell's. The guard of the
        record just written answers first."""
        from farm.feeding import services as feeding_services

        def fed(user):
            with self.assertRaises(ValidationError) as caught:
                feeding_services.record_feeding(user, unit=self.tank, day=self.today - timedelta(days=1),
                                                feed=self.feed, amount_kg=Decimal('50'))
            return caught.exception.message_dict

        records = FeedingRecord.objects.count()
        self.assertEqual(fed(self.writer), {NON_FIELD_ERRORS: [GUARD]})
        self.assertEqual(FeedingRecord.objects.count(), records)          # refused after its save: nothing left
        [message] = fed(self.member)['high_rate_ack']
        self.assertIn('at the start of that day', message)


def page(test, user, route, look='', **query):
    client = in_look(Client(), look)
    client.force_login(user)
    response = client.get(reverse(route), query)
    test.assertEqual(response.status_code, 200)
    return world.page_text(response)


def monitoring_card(test, user, unit, look='', beside=()):
    """The detailed monitoring card of `unit`, as `user` sees it in `look`, on a page of it and the units `beside`."""
    html = page(test, user, 'monitoring:monitor', look, mode='detailed', full='1',
                units=','.join(str(each.pk) for each in (unit, *beside)))
    found = re.search(rf'<article[^>]*card:{unit.pk}.*?</article>', html, re.S)
    if found is None:
        grid = html[html.find('monitor-grid'):][:3000]
        test.fail(f'no card of {unit.code} for {user.username}: keys {re.findall(r'data-key="([^"]+)"', html)}; '
                  f'grid {grid}')
    return found.group(0)


def build_past_cell_taking(cls):
    """A course of Salmosan in the third tank on the two days before today, wholly inside X's cell that ended yesterday
    (build_past_cell), its medicine from the farm's store (world.build_medicine_store): 0.3 kg of the cabinet's lot
    taken for it on its first day (cls.past_taking)."""
    world.build_medicine_store(cls)
    with withdrawal_gate.opened('test fixture: a course in the third tank inside the cell, written straight in the '
                                'database'):
        cls.past_course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                                   start_date=cls.today - timedelta(days=2),
                                                   end_date=cls.today - timedelta(days=1), notes='XQZ past course')
        cls.past_course.units.set([cls.tank])
    cls.past_taking = world.take_for(cls, cls.past_course, cls.past_course.start_date, Decimal('0.3'))


class PastCellStayTests(TestCase):
    """REVIEW-1 M5: X's third tank was in X's cell until yesterday, and its fish stayed after it. Today the tank is out
    of the cell, so everyone reads its stock: 100 fish came in (moved there two days ago, inside the cell), 95 are
    there. The stay's own figures, "Survival here" and the losses ("5 dead"), were made of every line of the stay as the
    system keeps them: the death inside the cell, which a person outside X may not read, gave the trial's mortality
    away beside a "Batch survival" carefully withheld. Now the stay's figures are withheld the same way, with the
    reason, from whoever may not read every line of the stay; the count of fish there now is the tank's stock, as for
    any tank out of a cell. X's lead reads them: 95.0 %, 5 dead. A course of the third tank inside the cell took its
    medicine from the farm's store (build_past_cell_taking): the taking stays X's after the cell ends."""

    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        build_past_cell_taking(cls)

    def test_an_outsider_is_never_given_the_stays_figures_made_with_hidden_deaths(self):
        drawer = page(self, self.staff, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn(STAY_HIDDEN, drawer)
        self.assertNotIn('95.0 %', drawer)
        self.assertNotIn('5 dead', drawer)
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                listed = page(self, self.staff, 'farm:production_units', look)
                self.assertIn(STAY_HIDDEN, listed)
                self.assertNotIn('95.0 %', listed)
                # (beside the open tank: asked alone, a tank all of whose lines are hidden from the person reads as
                # empty, as stock.read.stock_of finds a unit's batches through the lines they may read: a gap of its own)
                card = monitoring_card(self, self.staff, self.tank, look, beside=[self.open_tank])
                self.assertIn(STAY_HIDDEN, card)
                self.assertNotIn('95.0 %', card)
                self.assertNotIn('5 dead', card)

    def test_the_trials_lead_reads_them(self):
        drawer = page(self, self.lead, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn('95.0 %', drawer)
        self.assertIn('5 dead', drawer)
        self.assertNotIn(STAY_HIDDEN, drawer)
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                card = monitoring_card(self, self.lead, self.tank, look)
                self.assertIn('95.0 %', card)
                self.assertNotIn(STAY_HIDDEN, card)

    def test_a_taking_for_a_course_inside_the_past_cell_stays_hidden(self):
        """plan/medicine-stock/SPEC.md v2, 2.4, 7.2: a taking is sealed with its treatment, and a treatment with the
        days of its course. The cell has ended and the tank is open today, but the course and its taking lie inside
        the cell: someone outside X reads the taking as one anonymous amount in Movements and on the lot's page, and
        the course nowhere; X's lead reads both."""
        for user, shown in ((self.staff, False), (self.lead, True)):
            with self.subTest(user=user.username):
                client = Client()
                client.force_login(user)
                movements = client.get(reverse('inventory:storage'), {'tab': 'movements'})
                rows = movements.context['operations']
                listed = [row['operation'].pk for row in rows if not row.get('anonymous')]
                self.assertEqual(self.past_taking.pk in listed, shown)
                self.assertEqual([(row['date'], row['quantity']) for row in rows if row.get('anonymous')],
                                 [] if shown else [(self.past_taking.date, Decimal('0.300'))])
                lot = client.get(reverse('inventory:lot', args=[self.medicine_lot.pk]))
                self.assertEqual([row['quantity'] for row in lot.context['anonymous']],
                                 [] if shown else [Decimal('0.300')])
                treatments = client.get(reverse('farm:treatments')).context['rows']
                self.assertEqual(self.past_course in [row['treatment'] for row in treatments], shown)
                if not shown:
                    for response in (movements, lot):
                        self.assertNotIn(world.CANARY, world.page_text(response))

    def test_the_stays_figure_is_its_readers_whenever_it_is_read(self):
        """Which lines the person reads is asked when a figure first needs it, as who the stock was read for: read later
        in another context (the system's), it is still withheld."""
        from farm.stock import read as stock_read
        with sealing.as_viewer(self.staff):
            stock = stock_read.stock_of([self.open_tank, self.tank])
        with sealing.system('a test: the figure read after the stock'):
            self.assertIsNone(stock[self.tank.pk].survival)
            self.assertFalse(stock[self.tank.pk].stay_seen)
