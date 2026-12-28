"""What a page or a save reads is bounded by the fish of the days it is about (the ten-year speed work, cause 1): a batch that
left a unit before the days asked is neither found nor folded, nor is what was fed there before. Held here:
- `there_since`, the one answer to "which batches were in these units from a day on", at its edges;
- a page's GET reads a batch's lines once, a write reads them anew."""
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse

from .. import withdrawal_gate
from ..handling import check
from ..models import FeedingRecord
from ..stock import read, services as stock_services
from .test_protocols import ProtocolTestCase
from .test_stock import StockTestCase, make_unit

D = Decimal


class ThereSinceTests(StockTestCase):
    """T-01 held A until six days ago, holds B now; T-02 got a part of A four days ago, voided since."""

    def setUp(self):
        super().setUp()
        self.a = self.stock(count=1000, days_ago=20)
        self.mortality(self.a, 1000, days_ago=6)
        self.b = self.stock(count=500, days_ago=5)

    def since(self, days_ago, units=None):
        return read.batches_since([unit.pk for unit in units or (self.t1, self.t2)], self.day(days_ago))

    def test_a_batch_is_found_up_to_the_day_it_left_and_not_after(self):
        self.assertEqual(self.since(20), {self.a.pk, self.b.pk})
        self.assertEqual(self.since(6), {self.a.pk, self.b.pk})           # it was there until its last line that day
        self.assertEqual(self.since(5), {self.b.pk})
        self.assertEqual(self.since(-30), {self.b.pk})                    # there now: there on every day to come

    def test_a_batch_whose_lines_are_all_older_than_the_day_is_found_while_its_fish_are_there(self):
        self.assertEqual(self.since(0), {self.b.pk})
        self.assertEqual(self.since(0, [self.t2]), set())

    def test_a_voided_operation_neither_puts_a_batch_there_nor_takes_it_away(self):
        moved = stock_services.record_transfer(
            self.user, source=self.t1, batch=self.b, day=self.day(4), legs=[(self.t2, 500)], reason='split',
            handling_ack=check.assess('transport', self.t1, self.day(4), self.b).fingerprint)
        self.assertEqual((self.since(3, [self.t1]), self.since(3, [self.t2])), (set(), {self.b.pk}))
        stock_services.void(self.user, moved, 'typed twice')
        self.assertEqual((self.since(3, [self.t1]), self.since(3, [self.t2])), ({self.b.pk}, set()))

    def test_a_presence_read_since_a_day_says_of_the_days_from_it_what_the_whole_one_says(self):
        whole = read.Presence.of_units([self.t1.pk, self.t2.pk])
        for days_ago in (20, 7, 6, 5, 0):
            since = read.Presence.of_units([self.t1.pk, self.t2.pk], since=self.day(days_ago))
            for on in range(days_ago, -1, -1):
                with self.subTest(since=days_ago, on=on):
                    self.assertEqual(since.batches_in(self.t1.pk, self.day(on)), whole.batches_in(self.t1.pk, self.day(on)))
                    self.assertEqual(since.batches_during(self.t1.pk, self.day(on)),
                                     whole.batches_during(self.t1.pk, self.day(on)))


class MixedFarm(ProtocolTestCase):
    """Two batches that met: A stocked in T-01, weighed, part of it moved to T-02 beside B; B graded into T-03 and gone from
    T-02 since; T-01 emptied by a move to T-04 six days ago. Every unit fed every day it held fish."""

    def setUp(self):
        super().setUp()
        self.salmon.max_weight_ratio = None
        self.salmon.save()
        self.t3, self.t4 = make_unit('T-03', self.hall), make_unit('T-04', self.hall)
        self.units = (self.t1, self.t2, self.t3, self.t4)
        protocol = self.make_protocol()
        for unit in self.units:
            self.assign(protocol, unit=unit, days_ago=20)
        self.water('13', hours=24 * 21)
        a = self.batch
        stock_services.record_weighing(self.user, unit=self.t1, batch=a, day=self.day(17), avg_weight_g=D(52))
        self.b = self.stock(self.t2, count=2000, weight='60', days_ago=16)
        self.move(self.t1, self.t2, a, 1000, 13)
        self.move(self.t2, self.t3, self.b, 2000, 9)
        self.move(self.t1, self.t4, a, 9000, 6)
        stock_services.record_weighing(self.user, unit=self.t3, batch=self.b, day=self.day(5), avg_weight_g=D(70))
        with withdrawal_gate.opened('test fixture: feedings written straight in the database'):
            for unit, kilos, first, last in ((self.t1, '5', 19, 6), (self.t2, '1.5', 15, 1), (self.t3, '1', 9, 2),
                                             (self.t4, '4.5', 6, 0)):
                for days_ago in range(first, last - 1, -1):
                    FeedingRecord.objects.create(unit=unit, date=self.day(days_ago), feed=self.feed, amount_kg=D(kilos),
                                                 meals=1)

    def move(self, source, into, batch, count, days_ago):
        day = self.day(days_ago)
        return stock_services.record_transfer(
            self.user, source=source, batch=batch, day=day, legs=[(into, count)], reason='split',
            handling_ack=check.assess('transport', source, day, batch).fingerprint)


class ReadOnceTests(MixedFarm):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))

    def lines_read(self):
        """The batches whose lines were read from the database, one entry for every read of a batch."""
        found, read_lines = [], read._read_lines

        def noted(batch_ids, include_op=None):
            batch_ids = set(batch_ids)
            found.extend(batch_ids)
            return read_lines(batch_ids, include_op)
        self.enterContext(mock.patch.object(read, '_read_lines', noted))
        return found

    def test_a_page_reads_the_lines_of_a_batch_once(self):
        found = self.lines_read()
        for name in ('farm:production_units', 'core:ui_strip', 'monitoring:cards', 'farm:meal_board', 'production_home'):
            with self.subTest(name=name):
                found.clear()
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
                self.assertTrue(found)
                self.assertEqual(sorted(found, key=str), sorted(set(found), key=str))
        self.assertIsNone(read._KEPT.get())

    def test_the_lines_kept_are_never_handed_out_to_be_changed(self):
        with read.read_once():
            read.ledger([self.b.pk]).clear()
            self.assertEqual(len(read.ledger([self.b.pk])), 4)

    def test_what_is_about_to_be_written_is_read_anew(self):
        """`lock_fish` ends the keeping: after its locks the lines are the database's."""
        with read.read_once(), transaction.atomic():
            before = read.share_on(self.t3.pk, self.b.pk, self.today).count
            stock_services.record_mortality(self.user, unit=self.t3, batch=self.b, day=self.today, count=7, cause='disease')
            self.assertEqual(read.share_on(self.t3.pk, self.b.pk, self.today).count, before - 7)
        self.assertIsNone(read._KEPT.get())

    def test_a_request_that_may_write_keeps_nothing(self):
        seen = []

        def answer(request):
            seen.append(read._KEPT.get())
        from ..stock.middleware import ReadOnceMiddleware
        for method in ('GET', 'HEAD', 'POST'):
            ReadOnceMiddleware(answer)(mock.Mock(method=method))
        self.assertEqual(seen, [{}, {}, None])
