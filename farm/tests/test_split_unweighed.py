"""A unit split without weighing has no feed conversion until it is weighed twice more (farm/feeding/fold.py `Window.unweighed_move`).
1,000 fish of 100 g fed 30 kg, half of them moved on, each half fed 15 kg more and weighed at 160 g: 60 kg of feed for 60 kg of growth,
an FCR of 1.0. The page said "1.50, 45 kg fed, 30 kg grown": the fish that left took their 15 kg of growth with them unseen."""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from ..feeding import read
from ..feeding.fold import walk
from ..stock import read as stock_read, services as stock_services
from .test_feeding import FeedingTestCase, fed, line, op

D = Decimal


def day(number):
    return date(2026, 10, number)


def split(on=15, **weight):
    """Stocked on the 1st, 2 kg a day to the 14th and 30 kg in all, half moved to T2 on the `on`th, both weighed on the 30th."""
    moved = op(2, 'transfer', day(on))
    lines = [line(1, op(1, 'input', day(1)), 'input', 1000, weight='100'), line(2, moved, 'transfer_out', -500, pair=1),
             line(3, moved, 'transfer_in', 500, unit='T2', pair=1),
             line(4, op(3, 'weighing', day(30)), 'weighing', 0, weight='160'),
             line(5, op(4, 'weighing', day(30)), 'weighing', 0, unit='T2', weight='160')]
    return lines, [fed(day(2), 30), fed(day(20), 15), fed(day(20), 15, unit='T2')]


class WindowTests(SimpleTestCase):
    def stay(self, lines, feedings, unit='T1', **fields):
        return walk(lines, feedings, **fields).stays[(unit, 'B1')][-1]

    def test_the_growth_of_a_unit_split_unweighed_is_not_known(self):
        window = read.window(self.stay(*split()))
        self.assertTrue(window.unweighed_move)
        conversion = read.Conversion([window])
        self.assertEqual((conversion.biological, conversion.economic, conversion.why_no_biological, conversion.why_no_economic),
                         (None, None, read.MOVED_UNWEIGHED, read.MOVED_UNWEIGHED))

    def test_it_starts_again_at_the_first_weighing_after_the_move(self):
        lines, feedings = split()
        lines.append(line(6, op(5, 'weighing', date(2026, 11, 10)), 'weighing', 0, weight='180'))
        window = read.window(self.stay(lines, [*feedings, fed(date(2026, 11, 2), 11)]))
        self.assertEqual((window.start.day, window.feed_kg, window.gain_kg, window.biological), (day(30), 11, 10, D('1.1')))
        bounded = read.window(self.stay(lines, feedings), day(1), date(2026, 11, 10))       # an experiment's own days: as asked, and said
        self.assertEqual(read.Conversion([bounded]).why_no_biological, read.MOVED_UNWEIGHED)

    def test_fish_moved_on_the_day_they_were_weighed_or_before_they_were_fed_leave_at_their_weight(self):
        lines, feedings = split()
        lines.insert(1, line(9, op(1.5, 'weighing', day(15)), 'weighing', 0, weight='130'))
        window = read.window(self.stay(lines, feedings))
        self.assertEqual((window.unweighed_move, window.feed_kg, window.gain_kg, window.biological), (False, 45, 45, 1))
        early, feedings = split(on=2)                   # fed for the first time on the day they left
        self.assertFalse(read.window(self.stay(early, feedings)).unweighed_move)

    def test_fish_that_had_grown_put_in_beside_others_take_the_growth_of_those_too(self):
        moved = op(3, 'transfer', day(10))
        lines = [line(1, op(1, 'input', day(1)), 'input', 500, weight='100'),
                 line(2, op(2, 'input', day(1)), 'input', 500, unit='T2', weight='100'), line(3, moved, 'transfer_out', -500, pair=1),
                 line(4, moved, 'transfer_in', 500, unit='T2', pair=1),
                 line(5, op(4, 'weighing', day(20)), 'weighing', 0, unit='T2', weight='150')]
        feedings = [fed(day(3), 10), fed(day(3), 10, unit='T2')]
        self.assertTrue(read.window(self.stay(lines, feedings, 'T2')).unweighed_move)
        self.assertFalse(read.window(self.stay(lines, feedings[1:], 'T2')).unweighed_move)      # unfed there: as heavy as the book says
        # the feed of the unit they came from was not read: it is not said that they had not grown
        self.assertTrue(read.window(self.stay(lines, feedings[1:], 'T2', fed_from={'T2': day(1)})).unweighed_move)


class PageTests(FeedingTestCase):
    """10,000 fish of 50 g in T-01 since twenty days."""

    def test_the_drawer_the_list_and_the_weighing_say_why(self):
        self.record(kilos='60', days_ago=15, ack=True)
        stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(10), legs=[(self.t2, 5000)],
                                       reason='density', ack=True)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(2), avg_weight_g=D(56))
        figures = read.figures(stock_read.stock_of([self.t1]))[self.t1.pk]
        self.assertEqual((figures.conversion.biological, figures.conversion.why_no_biological), (None, read.MOVED_UNWEIGHED))
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(page, 'Fish were moved out or in unweighed between these weighings')
        self.assertNotContains(page, 'kg grown')
