"""7-G3 (behaviour catalogue, chapter 7): a stocking with a mean weight is the batch's first measured weight. "Last
weighed" was empty after a plain stocking (only an opening balance counted as measured on its own day), so the drawer,
the meal board and the monitoring card said "as stocked" with no day, and fish moved by a plain transfer lost the day
their weight was measured. Now the day the share's average was last measured is kept for every way fish come into a
unit: the stocking (its mean weight, said "as stocked" with its day, never as a farm weighing), a weighing, fish graded
in (weighed at the grading), an opening balance (its takeover day), and fish moved by a plain transfer bring the day
theirs was measured."""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from ..stock import read, services
from ..stock.fold import Line, Op, fold
from .test_feeding import FeedingTestCase

D = Decimal


def op(seq, kind, day):
    return Op(f'op{seq}', kind, date(2026, 1, day), seq)


def line(line_id, operation, kind, delta, unit='T1', weight=None, pair=None):
    return Line(line_id, operation, unit, 'B1', kind, delta, None if weight is None else D(weight), pair)


STOCKED = line(1, op(1, 'input', 1), 'input', 1000, weight='50')


class FoldTests(SimpleTestCase):
    def test_a_stocking_is_the_first_measured_weight_and_says_it_was_the_stockings(self):
        share = fold([STOCKED])[('T1', 'B1')]
        self.assertEqual(share.last_weighed, date(2026, 1, 1))
        self.assertTrue(share.as_stocked)

    def test_a_weighing_after_it_is_a_weighing(self):
        share = fold([STOCKED, line(2, op(2, 'weighing', 5), 'weighing', 0, weight='60')])[('T1', 'B1')]
        self.assertEqual((share.last_weighed, share.as_stocked), (date(2026, 1, 5), False))

    def test_fish_moved_by_a_plain_transfer_bring_the_day_their_weight_was_measured(self):
        moved = op(3, 'transfer', 8)
        before = fold([STOCKED, line(2, moved, 'transfer_out', -300, pair=1),
                       line(3, moved, 'transfer_in', 300, unit='T2', pair=1)])
        self.assertEqual(before[('T2', 'B1')].last_weighed, date(2026, 1, 1))
        self.assertTrue(before[('T2', 'B1')].as_stocked)
        weighed = fold([STOCKED, line(4, op(2, 'weighing', 5), 'weighing', 0, weight='60'),
                        line(2, moved, 'transfer_out', -300, pair=1), line(3, moved, 'transfer_in', 300, unit='T2', pair=1)])
        self.assertEqual((weighed[('T2', 'B1')].last_weighed, weighed[('T2', 'B1')].as_stocked), (date(2026, 1, 5), False))

    def test_graded_fish_are_weighed_at_the_grading(self):
        graded = op(2, 'grading', 3)
        shares = fold([STOCKED, line(2, graded, 'transfer_out', -300, weight='70', pair=1),
                       line(3, graded, 'transfer_in', 300, unit='T2', pair=1),
                       line(4, graded, 'weighing', 0, weight='45')])
        self.assertEqual((shares[('T2', 'B1')].last_weighed, shares[('T2', 'B1')].as_stocked), (date(2026, 1, 3), False))
        self.assertEqual((shares[('T1', 'B1')].last_weighed, shares[('T1', 'B1')].as_stocked), (date(2026, 1, 3), False))


class PagesTests(FeedingTestCase):
    """The feeding test case's 10,000 salmon of 50 g, stocked into T-01 20 days ago."""

    def test_the_drawer_and_the_meal_board_give_the_stockings_day(self):
        stocked = services.shown_date(self.day(20))
        share = read.stock_of([self.t1])[self.t1.pk].shares[0]
        self.assertEqual(share.last_weighed, self.day(20))
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(drawer, f'as stocked {stocked}')
        self.record(kilos='2', days_ago=1)
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(drawer, 'biomass as stocked 20 days ago')
        board = self.client.get(reverse('farm:meal_board'))
        self.assertContains(board, f'50.0 g as stocked {stocked}')

    def test_after_a_weighing_the_pages_say_weighed(self):
        services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(3), avg_weight_g=D(55))
        self.record(kilos='2', days_ago=1)
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(drawer, f'weighed {services.shown_date(self.day(3))}')
        self.assertContains(drawer, 'biomass as weighed 3 days ago')
        self.assertNotContains(drawer, f'as stocked {services.shown_date(self.day(20))}')
        self.assertNotContains(drawer, 'biomass as stocked')


class SizeLotsTests(SimpleTestCase):
    def test_a_lot_read_from_the_share_says_how_it_was_measured(self):
        """The size check's fallback lot (sizes.Lots._reconciled, when the lots kept do not add up to the share) reads the
        share's last measured day: a stocking's mean weight is a stocked lot, never a weighed one (7-G3)."""
        from ..stock.fold import Share
        from ..stock.sizes import STOCKED, WEIGHED, Lots
        stocked = Share(count=10, grams=D(500), since=date(2026, 1, 1), last_weighed=date(2026, 1, 1), as_stocked=True)
        lot, = Lots._reconciled([], stocked, op(1, 'input', 1))
        self.assertEqual((lot.measured_on, lot.how), (date(2026, 1, 1), STOCKED))
        weighed = Share(count=10, grams=D(600), since=date(2026, 1, 1), last_weighed=date(2026, 1, 5))
        lot, = Lots._reconciled([], weighed, op(2, 'weighing', 5))
        self.assertEqual((lot.measured_on, lot.how), (date(2026, 1, 5), WEIGHED))
