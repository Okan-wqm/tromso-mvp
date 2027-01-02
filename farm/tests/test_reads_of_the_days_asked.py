"""What a page or a save reads is bounded by the fish of the days it is about (the ten-year speed work, cause 1): a batch that
left a unit before the days asked is neither found nor folded, nor is what was fed there before. Held here:
- `there_since`, the one answer to "which batches were in these units from a day on", at its edges;
- the figures of the days asked are those the whole history gives, on a farm whose fish moved, met and left;
- when the fish were last fed, asked of the newest day of each stay instead of every feeding of it;
- a page's GET reads a batch's lines once, a write reads them anew;
- and the guard: years of closed batches added to a small farm add no row to what the pages and the saves of daily work
  read (rows, never time: a machine's hour says nothing)."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from django.utils import timezone

from core import navigation

from .. import withdrawal_gate
from ..feeding import read as feeding_read, services as feeding_services
from ..handling import check
from ..health import controls, services as health_services, views as health_views, withdrawal
from ..models import Batch, FeedingRecord, Medicine, MedicineWithdrawal, Treatment
from ..models.feeding import FeedTarget
from ..stock import read, services as stock_services, views as stock_views
from ..water import services as water_services
from .closed_years import close_batches, rows_read
from .helpers import brought, correction_window, make_facility, point_of
from .test_estimate_walk import figures_of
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

    def test_units_each_from_a_day_of_their_own_are_found_as_each_alone(self):
        stock_services.record_transfer(
            self.user, source=self.t1, batch=self.b, day=self.day(4), legs=[(self.t2, 200)], reason='split',
            handling_ack=check.assess('transport', self.t1, self.day(4), self.b).fingerprint)
        for one in (20, 7, 6, 5, 0):
            for other in (20, 5, 4, 3, -1):
                days = {self.t1.pk: self.day(one), self.t2.pk: self.day(other)}
                with self.subTest(one=one, other=other):
                    self.assertEqual(read.there_since_each(days), set().union(
                        *(read.there_since([unit_id], day) for unit_id, day in days.items())))
        self.assertEqual((read.there_since_each({}), read.batches_since_each({})), (set(), set()))

    def test_whether_fish_were_there_is_said_as_from_every_line(self):
        """`Presence.whether`: one row a stay from the database, for the fish that never came back; here also some that did,
        some that came on two days, some that left the day they came, and a unit nothing was ever in."""
        for source, into, count, days_ago in (
                (self.t1, self.t2, 500, 4), (self.t2, self.t1, 500, 3), (self.t1, self.t2, 500, 3),       # back and gone again
                (self.t2, self.t1, 200, 1), (self.t2, self.t1, 100, 0)):
            stock_services.record_transfer(
                self.user, source=source, batch=self.b, day=self.day(days_ago), legs=[(into, count)], reason='split',
                handling_ack=check.assess('transport', source, self.day(days_ago), self.b).fingerprint)
        empty = make_unit('T-09', self.hall)
        units = [self.t1.pk, self.t2.pk, empty.pk]
        lines, found = read.Presence.of_units(units), read.Presence.whether(units)
        self.assertEqual((found.timelines.keys(), found.units, found.batches), (lines.timelines.keys(), lines.units, lines.batches))
        self.assertEqual(found.only([self.t2.pk]).timelines.keys(), read.Presence.of_units([self.t2.pk]).timelines.keys())
        days = [self.day(n) for n in range(24, -2, -1)]
        for lot in lines.timelines:
            spans = found.days_of([lot])
            self.assertEqual(spans, lines.days_of([lot]))
            for first in days:
                self.assertEqual(found.present(*lot, first), lines.present(*lot, first), (lot, first))
                self.assertEqual(any(came <= first and (left is None or first <= left) for came, left in spans),
                                 lines.present(*lot, first), (lot, first))
                for last in days:
                    self.assertEqual(found.present_between(*lot, first, last), lines.present_between(*lot, first, last),
                                     (lot, first, last))
        self.assertGreater(len(found.days_of([(self.t1.pk, self.b.pk)])), 1)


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

    def a_bath(self):
        with withdrawal_gate.opened('test fixture: a medicine straight in the database'):
            bath = Medicine.objects.create(name='Salmosan vet.', kind='lice', administration='bath',
                                           active_substance='azamethiphos', lice_report_code='AZAMETHIPHOS')
            MedicineWithdrawal.objects.create(medicine=bath, species=None, days=30, safety_margin_pct=0, note='')
        return bath

    def move(self, source, into, batch, count, days_ago):
        day = self.day(days_ago)
        return stock_services.record_transfer(
            self.user, source=source, batch=batch, day=day, legs=[(into, count)], reason='split',
            handling_ack=check.assess('transport', source, day, batch).fingerprint)


class TheSameFiguresTests(MixedFarm):
    def ever(self):
        """The readers as they would be over the farm's whole history: every batch ever in a unit, wherever it went since."""
        def everything(unit_ids, day=None):
            units = set(unit_ids)
            while True:
                batches = read.batches_ever_in(units)
                more = units | set(read.live_lines().filter(batch_id__in=batches).values_list('unit_id', flat=True))
                if more == units:
                    return batches
                units = more
        return mock.patch.multiple(feeding_read, batches_since=everything, batches_since_each=everything,
                                   _measured_from=lambda lines, days: None)

    def test_the_days_asked_are_projected_as_from_the_whole_history(self):
        for unit in self.units:
            for first, last in ((0, 0), (3, 0), (8, 5), (19, 0)):
                days = [(unit.pk, self.day(n)) for n in range(first, last - 1, -1)]
                with self.ever():
                    whole = feeding_read.project([unit.pk], days)
                for measured_from in (False, True):
                    with self.subTest(unit=unit.code, first=first, last=last, measured_from=measured_from):
                        found = feeding_read.project([unit.pk], days, measured_from=measured_from)
                        self.assertEqual({day: figures_of(each) for day, each in found.days.items()},
                                         {day: figures_of(each) for day, each in whole.days.items()})
                        if not measured_from:
                            there = {share.batch_id for each in found.days.values() for share in each.shares}
                            for batch_id in there:
                                self.assertEqual(found.corrections(unit.pk, batch_id), whole.corrections(unit.pk, batch_id))

    def test_what_holds_a_unit_or_a_species_is_said_as_from_every_batch_there_ever_was(self):
        """`held_reached` asks the withdrawals of the fish on the farm now; the batches gone since hold nothing it could name."""
        bath = self.a_bath()
        for unit, days_ago in ((self.t1, 12), (self.t2, 11), (self.t2, 4)):
            course = Treatment(method='bath', medicine=bath, reason='sea_lice', start_date=self.day(days_ago), end_date=self.day(days_ago))
            with withdrawal_gate.opened('test fixture: a course straight in the database'):
                course.save()
                course.units.set([unit])
        every = set(Batch.objects.values_list('pk', flat=True))
        said = 0
        for asked in (*({'unit_ids': [unit.pk]} for unit in self.units), {'species': self.salmon},
                      {'unit_ids': [self.t3.pk], 'left': {self.t1.pk: [(self.day(14), self.day(10))]}}):
            with self.subTest(asked=asked):
                found = withdrawal.held_reached(**asked)
                with mock.patch.object(withdrawal, '_of_the_fish_now', lambda today: withdrawal.Reader(every, today)):
                    self.assertEqual(found, withdrawal.held_reached(**asked))
                said += bool(found)
        self.assertGreater(said, 2)

    def test_a_batch_that_is_only_beside_the_fish_asked_about_says_no_correction(self):
        """B was in T-02 with A and weighed in T-03 since: T-02 today is A's, and what B's weighing corrected is said by
        whoever asks of B."""
        stock_services.record_weighing(self.user, unit=self.t2, batch=self.batch, day=self.day(1), avg_weight_g=D(56))
        found = feeding_read.project([self.t2.pk], [(self.t2.pk, self.today)])
        self.assertEqual({each.batch_id for each in found.corrections(self.t2.pk)}, {self.batch.pk})
        self.assertEqual({each.batch_id for each in feeding_read.project([self.t3.pk], [(self.t3.pk, self.today)])
                         .corrections(self.t3.pk)}, {self.b.pk})

    def test_the_books_the_windows_and_the_stock_of_a_day_are_those_of_the_whole_history(self):
        ids = [unit.pk for unit in self.units]
        for n in (19, 13, 9, 6, 1, 0):
            day = self.day(n)
            with self.subTest(days_ago=n):
                found = (feeding_read.books_on(ids, day), feeding_read.measured_on(ids, day),
                         feeding_read.windows_in(ids, first=day))
                stock = {pk: [(share.batch.pk, share.count, share.grams) for share in item.shares]
                         for pk, item in read.stock_on(self.units, day).items()}
                moved = read.movements(self.units, day, self.today)
                with self.ever(), mock.patch.object(read, 'batches_since', lambda units, day: read.batches_ever_in(units)):
                    self.assertEqual(found, (feeding_read.books_on(ids, day), feeding_read.measured_on(ids, day),
                                             feeding_read.windows_in(ids, first=day)))
                    self.assertEqual(stock, {pk: [(share.batch.pk, share.count, share.grams) for share in item.shares]
                                             for pk, item in read.stock_on(self.units, day).items()})
                    self.assertEqual(moved, read.movements(self.units, day, self.today))

    def test_the_units_lists_conversion_is_that_of_the_feedings_one_by_one(self):
        """The one figure read from a day's feed in one sum (the owner's 21st digit): to nine digits the same."""
        stock_services.record_weighing(self.user, unit=self.t3, batch=self.b, day=self.day(1), avg_weight_g=D('70.7'))
        stock = read.stock_of(self.units)
        found = feeding_read.figures(stock)
        with self.ever(), mock.patch.object(feeding_read, '_fed_by_day', lambda since: feeding_read.feedings(list(since))):
            one_by_one = feeding_read.figures(stock)                            # and of every one there ever was in the units
        for unit_id, figures in found.items():
            for share, whole in zip(figures.shares, one_by_one[unit_id].shares, strict=True):
                self.assertAlmostEqual(share.fed_kg, whole.fed_kg, 9)
                for name in ('biological', 'economic'):
                    self.assertAlmostEqual(getattr(share.conversion, name) or 0, getattr(whole.conversion, name) or 0, 9)
        self.assertTrue(any(share.window for figures in found.values() for share in figures.shares))


class LastFedTests(MixedFarm):
    def fed(self, unit, day=None, batch=None):
        found = feeding_read.last_fed_of([(unit, day or self.today, [(batch or self.batch).pk], None)])[unit.pk]
        return found and (found.record.unit_id, found.record.date)

    def test_two_units_whose_fish_left_a_third_on_different_days_have_each_their_own_last_meal_there(self):
        """The fish of T-02 left T-01 thirteen days ago, those of T-04 six: the newest meal in T-01 is not the newest of
        each."""
        with withdrawal_gate.opened('test fixture'):
            FeedingRecord.objects.filter(unit__in=(self.t2, self.t4)).update(is_deleted=True, void_reason='test')
        asked = [(unit, self.today, [self.batch.pk], None) for unit in (self.t2, self.t4)]
        found = feeding_read.last_fed_of(asked)
        self.assertEqual({unit.code: (found[unit.pk].record.unit_id, found[unit.pk].record.date)
                          for unit in (self.t2, self.t4)},
                         {'T-02': (self.t1.pk, self.day(13)), 'T-04': (self.t1.pk, self.day(6))})

    def test_a_meal_without_a_time_counts_to_the_end_of_its_day_and_a_voided_one_never(self):
        self.assertEqual(self.fed(self.t4), (self.t4.pk, self.today))
        with withdrawal_gate.opened('test fixture'):
            FeedingRecord.objects.filter(unit=self.t4, date=self.today).update(is_deleted=True, void_reason='test')
        self.assertEqual(self.fed(self.t4), (self.t4.pk, self.day(1)))
        self.assertEqual(self.fed(self.t4, self.day(3)), (self.t4.pk, self.day(3)))
        self.assertIsNone(feeding_read.last_fed_of([(self.t4, self.today, [self.batch.pk], None)],
                                                   target=FeedTarget.CLEANER_FISH)[self.t4.pk])

    def test_a_meal_voided_between_the_two_reads_is_asked_again(self):
        """The newest day is one read and its meals another: between them the day's only meal is voided."""
        newest_days, voided = feeding_read._newest_days, []

        def then_void(places, target):
            found = newest_days(places, target)
            if not voided:
                with withdrawal_gate.opened('test fixture'):
                    voided.append(FeedingRecord.objects.filter(unit=self.t4, date=self.today)
                                  .update(is_deleted=True, void_reason='test'))
            return found
        with mock.patch.object(feeding_read, '_newest_days', then_void):
            self.assertEqual(self.fed(self.t4), (self.t4.pk, self.day(1)))
        self.assertEqual(voided, [1])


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

    def test_where_fish_are_is_summed_once_for_many_units(self):
        """The same answers as each question's own sum, by unit, by batch and by both, for every set of units asked."""
        asked = [{}, *({'unit_id__in': [unit.pk for unit in some]} for some in ([], self.units, self.units[:1], self.units[1:3]))]
        by = (('unit_id',), ('batch_id',), ('unit_id', 'batch_id'))

        def answers():
            return [sorted(map(str, ({key: row[key] for key in (*fields, 'fish')} for row in read.fish_now(*fields, **where))))
                    for fields in by for where in asked]
        each = answers()
        self.assertTrue(any(each))
        with mock.patch.object(read, 'MANY', 2), read.read_once(), CaptureQueriesContext(connection) as queries:
            self.assertEqual(answers(), each)
        self.assertEqual(len(queries), 1)
        with read.read_once(), CaptureQueriesContext(connection) as queries:            # one unit's page sums its own lines alone
            read.fish_now('batch_id', unit_id__in=[self.t1.pk])
        self.assertIn(self.t1.pk.hex, queries[0]['sql'])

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


@correction_window(30)
@override_settings(ATTENTION_CACHE_SECONDS=3600)
class ClosedYearsTests(MixedFarm):
    """THE guard: a page of daily work and a save read no more rows on a farm with years of closed batches behind it. The
    farm has two such years from the start (its lists are full), and three older ones are added. The strip's count is kept for the
    whole test: kept 15 seconds as on a farm, a slow machine lost it between the two calls of a count, the strip read the fish
    again and the page shared that read, once in the count before and not in the one after."""

    # What goes back through the years, and how many rows a batch gone it may read. Nothing else does: a new reader here is a page
    # or a save that costs more every year. Ask `batches_since`, not `batches_ever_in`.
    A_BATCH = {
        # a list's filter names every batch there ever was, a row each: the list is read once (core.query.named)
        'core/query.py:named for farm/': 1, 'farm/stock/read.py:every_batch for farm/handling/gone_past.py:': 1,
        # the reports due are asked for every week and month since the site reports: they read a row a stay and its batch,
        # never a row a line or a day (Presence.whether)
        'farm/stock/read.py:whether for reports/due.py': 1, 'reports/due.py:_site for ': 1}

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(self.root)
        self.client.get(reverse('home'), {'ui': 'next'})
        self.enterContext(mock.patch.object(stock_views, 'HISTORY', 1))    # a drawer's list is full of this year's operations
        with withdrawal_gate.opened('test fixture: a medicine straight in the database'):
            self.bath = Medicine.objects.create(name='Salmosan vet.', kind='lice', administration='bath',
                                                active_substance='azamethiphos', lice_report_code='AZAMETHIPHOS')
            MedicineWithdrawal.objects.create(medicine=self.bath, species=None, days=7, safety_margin_pct=0, note='')
        for unit in self.units:                                            # a farm that measures its tanks, last week too
            self.water('13', unit=unit, hours=24 * 7)
        self.close(years=(1, 2))

    def close(self, years, units=None):
        return close_batches(self.user, units or self.units, self.salmon, self.feed, self.today, years)

    def seen(self, unit, day):
        """What the dialog showed of the bath the saves record (`brought`)."""
        given = brought()
        return health_services.handling(
            [unit], day, 'bath', self.bath, 'sea_lice', given['medicine_source'], given['outside_supplier'], last_day=day,
            amount=given['amount_value'], amount_unit=given['amount_unit'], prescribed_by=given['prescribed_by'],
            prescription_ref=given['prescription_ref'], prescribed_degree_days=given['withdrawal_degree_days']).fingerprint

    def assertReadsNoMore(self, works, but=()):
        """`works`: {name: a callable}. Each is done twice (what is kept from one to the next is there), then its rows are
        counted, before and after the older years are added; `but`: the readers of what the page is asked to name one by one."""
        def count():
            found = {}
            for name, work in works.items():
                work()
                with rows_read() as rows:
                    work()
                found[name] = rows
            return found
        before = count()
        batches = len(self.close(years=(3, 4, 5)))
        more = {}
        for name, rows in count().items():
            grown = {reader: count for reader, count in (rows - before[name]).items() if not (but and reader.startswith(but))
                     and count > batches * next((each for start, each in self.A_BATCH.items() if reader.startswith(start)), 0)}
            if grown:
                more[name] = grown
        self.assertFalse(more, 'read more rows because of batches closed years ago:\n' + '\n'.join(
            f'{name}: {readers}' for name, readers in more.items()))

    def test_the_pages_of_daily_work(self):
        def opened(name, *args, **query):
            def work():
                response = self.client.get(reverse(name, args=args), query)
                self.assertEqual(response.status_code, 200)
            return work
        t4 = self.t4.pk
        self.assertReadsNoMore({
            'home': opened('home'), 'production': opened('production_home'), 'strip': opened('core:ui_strip'),
            'alarms': opened('alarms:alarm_list'), 'units': opened('farm:production_units'),
            'a unit': opened('farm:production_units', unit=t4), 'wall': opened('monitoring:monitor'),
            'cards': opened('monitoring:cards'), 'meal board': opened('farm:meal_board'),
            'feeding': opened('farm:feeding_records'), 'feeding days': opened('farm:feeding_records', view='days'),
            'feed plan': opened('inventory:feed_plan'), 'production plans': opened('farm:productionplan_list'),
            'planned harvests': opened('farm:handlingplanitem_list'), 'new batch': opened('farm:stock_input'),
            'record a feeding': opened('farm:feeding_record', t4), 'record deaths': opened('farm:stock_mortality', t4),
            'weigh': opened('farm:stock_weighing', t4), 'move': opened('farm:stock_transfer', t4),
            'lice counts': opened('farm:lice_counts'), 'harvested': opened('farm:harvests'), 'water': opened('farm:water')})

    def test_every_page_of_the_menu(self):
        """The pages above are those of daily work; no other page of the menu costs more a year either (Sites and the Control centre
        read every line their sites ever had, the lists of assignments every batch)."""
        self.enterContext(mock.patch.object(health_views, 'PAGE_SIZE', 10))        # the list of courses is full before the older ones

        def opened(name):
            def work():
                self.assertIn(self.client.get(reverse(name), follow=True).status_code, (200,), name)
            return work
        self.assertReadsNoMore({name: opened(name) for name in sorted({entry.url_name for entry in navigation.entries()})})

    def test_the_saves_of_daily_work(self):
        def saved(save, *args, **fields):
            def work():
                with transaction.atomic():
                    save(self.root, *args, **fields)
                    transaction.set_rollback(True)
            return work
        fish = {'unit': self.t4, 'batch': self.batch, 'day': self.today}
        self.assertReadsNoMore({
            'deaths': saved(stock_services.record_mortality, **fish, count=3, cause='disease'),
            'a weighing': saved(stock_services.record_weighing, **fish, avg_weight_g=D(60)),
            'a move': saved(stock_services.record_transfer, source=self.t4, batch=self.batch, day=self.today,
                            legs=[(self.t1, 100)], reason='split',
                            handling_ack=check.assess('transport', self.t4, self.today, self.batch).fingerprint),
            'the health controls before fish leave': lambda: controls.before_delivery(self.t4, self.today),
            'a feeding': saved(feeding_services.record_feeding, unit=self.t4, day=self.today, feed=self.feed, amount_kg=D(2)),
            'a harvest': saved(stock_services.record_harvest, **fish, count=10, measured_weight_kg=D(1), facility=make_facility(),
                               handling_ack=check.assess('harvest', self.t4, self.today, self.batch).fingerprint),
            'a treatment': saved(health_services.record_treatment, units=[self.t4], method='bath', reason='sea_lice',
                                 start_date=self.today, end_date=self.today, medicine=self.bath, **brought(),
                                 handling_ack=self.seen(self.t4, self.today)),
            'a water sample': saved(water_services.record, point=point_of(self.t4), source='manual', measured_at=timezone.now(),
                                    values={'temperature_c': D(12)}),
        })

    def test_the_first_temperature_of_a_tank_reads_the_fish_it_ever_held_and_the_second_none_of_them(self):
        """The one save that goes back through the years: the first temperature of a tank nobody ever measured counts for every
        day before it, so the withdrawal of every batch that was there is worked out again (farm.water.services.were_there;
        that it can move one of years ago: test_withdrawal_locks, HowFarATemperatureReachesTests). Its cost is some 60 rows a
        batch, its three lines and two courses for the lock and for the guard before and after the write, never the days it was
        fed, and it is paid once."""
        tank = make_unit('T-09', self.hall)
        point = point_of(tank)

        def sampled():
            with transaction.atomic(), rows_read() as rows:
                water_services.record(self.root, point=point, source='manual', measured_at=timezone.now(),
                                      values={'temperature_c': D(12)})
                transaction.set_rollback(True)
            return rows
        self.close((1, 2), [tank])
        few = sampled()
        made = len(self.close((3, 4, 5), [tank]))
        more = sampled() - few
        self.assertEqual(more['farm/stock/read.py:there_since_each for farm/water/services.py:were_there'], 2 * made)
        self.assertLessEqual(max(more.values()), 12 * made, more)
        water_services.record(self.root, point=point, source='manual', measured_at=timezone.now() - timedelta(days=1),
                              values={'temperature_c': D(12)})
        second = sampled()
        self.close((6, 7), [tank])
        self.assertEqual(sampled(), second)

    def test_the_questions_before_a_delete(self):
        """What holds the record is asked of the fish there now, once for all that would go with it, and the years of
        feedings, counts and samples that stay are counted, not read. The treatments are named one by one, so they are read."""
        def asked(name, record, said):
            def work():
                self.assertContains(self.client.get(reverse(f'farm:{name}_delete', args=[record.pk])), said)
            return work
        self.assertReadsNoMore({
            'a unit': asked('tank', self.t4, 'Feeding records'),
            'a department': asked('productiondepartment', self.hall, 'Feeding records'),
            'a site': asked('site', self.hall.site, self.hall.site.name),
            'a species': asked('species', self.salmon, self.salmon.common_name)},
            but=('core/softdelete.py:_collect', 'core/softdelete.py:_hide'))

    def test_what_holds_the_fish_there_now(self):
        """The withdrawals of the units, of a course of today and of the fish harvested, with a course that holds some."""
        course = health_services.record_treatment(self.root, units=[self.t2], method='bath', reason='sea_lice', start_date=self.day(3),
                                                  end_date=self.day(3), medicine=self.bath, **brought(),
                                                  handling_ack=self.seen(self.t2, self.day(3)))
        course = Treatment.objects.prefetch_related('units').get(pk=course.pk)
        self.assertReadsNoMore({
            'the units': lambda: withdrawal.of_units(self.units),
            'the units, two weeks ago': lambda: withdrawal.of_units(self.units, self.day(15)),
            'the course': lambda: withdrawal.of_treatments([course]),
            'the harvests': withdrawal.harvests_inside,
            'what a guard compares': lambda: withdrawal.snapshot({self.batch.pk}, self.today),
            'what a write locks': lambda: withdrawal.held_with({self.batch.pk}, self.today)})
