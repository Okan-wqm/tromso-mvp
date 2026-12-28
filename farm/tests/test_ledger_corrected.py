"""An earlier record corrected after a later one that spoke of every fish in the unit (audit STK-2, STK-4): a grading
weighs the whole lot, a harvest ticked "this empties the unit" leaves none of the batch there. Voiding the deaths before
the grading brought ten fish back at what the graded fish's weights left over of the book (4,050 g each, stocked at
100 g), and voiding those before the harvest filled an empty unit again; neither was said.

Now the change is refused, naming the operation to void and what to do, when it would leave such fish; the fold never
makes a weight up (fish a grading did not weigh keep the average the book had); check_stock names a ledger that holds
such an operation already, and such a ledger stops no other record of its fish.

The fish: T-01, 1,000 salmon of 100 g stocked 10 days ago, 10 recorded dead 5 days ago, and the 990 left graded into T-02
(500 of 70 g) and T-03 (490 of 50 g) 3 days ago, or harvested 2 days ago."""
from decimal import Decimal

from django.urls import reverse

from farm import withdrawal_gate

from ..models import StockOperation, Tank
from ..models.stock import AdjustmentReason
from ..stock import integrity, read, services
from ..stock.fold import fold, unsettled_of
from .helpers import make_facility
from .test_stock import StockTestCase, line, make_unit, op

D = Decimal


class LedgerTestCase(StockTestCase):
    def setUp(self):
        super().setUp()
        self.t3 = make_unit('T-03', self.hall)
        self.t4 = make_unit('T-04', self.hall)
        self.batch = self.stock(count=1000, weight='100', days_ago=10)
        self.dead = self.mortality(self.batch, 10, days_ago=5)

    def share(self, unit=None):
        """(fish, average g) of the batch in the unit now; None when it holds none."""
        stock = read.stock_of([unit or self.t1]).get((unit or self.t1).pk)
        return (stock.count, stock.avg_weight_g) if stock is not None else None

    def grade(self, first=500, second=490, **fields):
        return services.record_grading(self.user, source=self.t1, batch=self.batch, day=self.day(3),
                                       outputs=[(self.t2, first, D(70), 'Large'), (self.t3, second, D(50), 'Small')],
                                       **fields)

    def harvest(self, count=980, **fields):
        fields = {'everything': True, 'measured_weight_kg': D(98), 'facility': make_facility(), **fields}
        return services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=count, **fields)

    def as_before(self, operation):
        """`operation` voided past the service, as a ledger written before the rule holds it."""
        with withdrawal_gate.opened('test fixture: a row as an older version left it'):
            StockOperation.objects.filter(pk=operation.pk).update(is_deleted=True, void_reason='typed on the wrong unit')


class GradedWholeTests(LedgerTestCase):
    def words(self, fish):
        return {'__all__': [f'The grading of {services.shown_date(self.day(3))} weighed every fish of {self.batch.code} in '
                            f'T-01: with this change {fish} fish would stay there with no weight. Void that grading first, '
                            'then enter it again with the weight of the fish that stay.']}

    def test_a_void_that_would_leave_unweighed_fish_names_the_grading(self):
        self.grade()
        self.assertEqual(self.refused(services.void, self.user, self.dead, 'wrong unit'), self.words(10))
        self.assertIsNone(self.share())
        self.assertStockAddsUp()

    def test_the_page_says_it_and_nothing_is_voided(self):
        self.grade()
        answer = self.client.post(reverse('farm:stock_void', args=[self.dead.pk]), {'reason': 'wrong unit'},
                                  headers={'X-Modal': '1'})
        self.assertContains(answer, 'weighed every fish of', status_code=422)
        self.assertTrue(StockOperation.objects.filter(pk=self.dead.pk).exists())

    def test_every_other_way_fish_come_in_before_it_is_refused_too(self):
        moved = services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(4),
                                         legs=[(self.t4, 90)], reason='density')
        self.grade(first=500, second=400)
        self.assertEqual(self.refused(services.record_count_correction, self.user, unit=self.t1, batch=self.batch,
                                      day=self.day(4), count_delta=5, reason='counted again'), self.words(5))
        self.assertEqual(self.refused(services.record_transfer, self.user, source=self.t4, batch=self.batch,
                                      day=self.day(4), legs=[(self.t1, 7)], reason='density'), self.words(7))
        self.assertEqual(self.refused(services.void, self.user, moved, 'wrong unit'), self.words(90))
        self.assertStockAddsUp()

    def test_the_grading_voided_first_and_entered_again_with_the_rest_is_taken(self):
        graded = self.grade()
        services.void(self.user, graded, 'ten more were alive')
        services.void(self.user, self.dead, 'wrong unit')
        self.grade(remainder_avg_weight_g=D(60))
        self.assertEqual(self.share(), (10, 60))
        self.assertStockAddsUp()

    def test_a_grading_that_weighed_the_rest_takes_a_correction_before_it(self):
        self.grade(first=400, second=490, remainder_avg_weight_g=D(60))
        services.void(self.user, self.dead, 'wrong unit')
        self.assertEqual(self.share(), (110, 60))
        self.assertStockAddsUp()

    def test_a_ledger_that_holds_such_a_grading_is_read_with_the_weight_the_book_had(self):
        self.grade()
        self.as_before(self.dead)
        self.assertEqual(self.share(), (10, 100))               # as stocked; 4,050 g before
        stock = read.stock_of([self.t1])[self.t1.pk]
        self.assertEqual((stock.last_weighed, stock.as_stocked), (self.day(10), True))
        [lot] = stock.shares[0].lots
        self.assertEqual((lot.fish, lot.avg_g, lot.measured_on), (10, 100, self.day(10)))
        [problem] = [problem for problem in integrity.problems() if problem.startswith('Batch')]
        self.assertIn('a grading weighed every fish', problem)
        self.assertIn('10 fish are there after it', problem)

    def test_such_a_ledger_stops_no_other_record_of_its_fish(self):
        self.grade()
        self.as_before(self.dead)
        self.mortality(self.batch, 2, days_ago=1)
        self.mortality(self.batch, 3, days_ago=4)               # before the grading: it was there before this record
        services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.today, avg_weight_g=D(110))
        self.assertEqual(self.share(), (5, 110))


class EmptiedByHarvestTests(LedgerTestCase):
    def words(self, fish):
        return {'__all__': [f'The harvest of {services.shown_date(self.day(2))} took every fish of {self.batch.code} out of '
                            f'T-01: with this change {fish} fish would still be there after it. Void that harvest first, '
                            'then enter it again.']}

    def status(self):
        return Tank.objects.get(pk=self.t1.pk).status

    def test_a_void_before_it_brings_no_fish_back_unseen(self):
        harvest = self.harvest()
        self.assertTrue(harvest.harvest_record.emptied)
        self.assertEqual(self.refused(services.void, self.user, self.dead, 'wrong unit'), self.words(10))
        self.assertEqual((self.share(), self.status()), (None, 'fallow'))
        self.assertStockAddsUp()

    def test_a_harvest_that_counted_every_fish_of_the_book_and_was_ticked_is_kept_so_too(self):
        harvest = self.harvest(count=990)
        self.assertFalse(harvest.movements.filter(reason=AdjustmentReason.UNACCOUNTED_LOSS).exists())
        self.assertEqual(self.refused(services.record_count_correction, self.user, unit=self.t1, batch=self.batch,
                                      day=self.day(4), count_delta=5, reason='counted again'), self.words(5))

    def test_one_that_was_not_ticked_says_nothing_of_the_fish_that_stay(self):
        self.harvest(count=990, everything=False)
        services.void(self.user, self.dead, 'wrong unit')
        self.assertEqual((self.share(), self.status()), ((10, 100), 'active'))
        self.assertStockAddsUp()

    def test_fish_of_the_batch_that_come_after_it_are_another_matter(self):
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(4), legs=[(self.t4, 90)],
                                 reason='density')
        self.harvest(count=880)
        services.record_transfer(self.user, source=self.t4, batch=self.batch, day=self.day(1), legs=[(self.t1, 90)],
                                 reason='density')
        self.assertEqual(self.share(), (90, 100))
        self.assertStockAddsUp()

    def test_a_ledger_that_holds_one_with_fish_after_it_is_read_said_and_not_stopped(self):
        self.harvest()
        self.as_before(self.dead)
        self.assertEqual(self.share(), (10, 100))
        [problem] = [problem for problem in integrity.problems() if problem.startswith('Batch')]
        self.assertIn('a harvest emptied the unit of the batch', problem)
        self.mortality(self.batch, 10, days_ago=1)
        self.assertIsNone(self.share())


class UnsettledTests(StockTestCase):
    """The rule on lines alone (farm.stock.fold)."""

    def test_what_is_found(self):
        stocked = line(1, op(1, 'input', 1), 'input', 100, weight='10')
        graded = op(2, 'grading', 3)
        out = [line(2, graded, 'transfer_out', -60, weight='12', pair=1), line(3, graded, 'transfer_in', 60, unit='T2', pair=1)]
        share = fold([stocked, *out])[('T1', 'B1')]
        self.assertEqual((share.count, share.grams), (40, 400))
        self.assertEqual([(found.id, problem.available) for found, problem in unsettled_of([stocked, *out])], [('op2', 40)])
        self.assertEqual(unsettled_of([stocked, *out, line(4, graded, 'weighing', 0, weight='9')]), [])
