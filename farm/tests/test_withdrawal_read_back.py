"""The withdrawals of some fish are read back from those fish (farm.health.withdrawal.Reader, farm.stock.read.Spans.upstream):
only the batches a hold can have come from, and the courses given where those were. It decides whether fish may go to food, so
it may read too much and never too little. Each class is a way a hold comes to fish, or does not, with its own right answer
written out; and every unit, every harvest and every write guard of its farm is asked twice: read back, and read with nothing
left out (`whole_farm`: every batch of the farm followed, to the last day), which must be the same words.

The last class holds the other side: a batch no hold can have come from is not read."""
from unittest import mock

from core import sealing
from experiments.tests import world
from experiments.tests.test_withdrawal_words_stored import StoredWordsWorld

from .. import withdrawal_gate as gate
from ..health import services, withdrawal
from ..models import Batch, Feed, FeedingRecord, Tank
from ..stock import read as stock_read, services as stock_services
from ..stock.dates import local_today
from .helpers import going_on
from .test_stock import make_unit
from .test_withdrawal_cleaner_fish import CleanerWithdrawalTestCase
from .test_withdrawal_lots import LotsTestCase


def whole_farm():
    """The readers with nothing left out: every batch there ever was is one a hold can have come from, to the last day."""
    def upstream(spans, batch_ids, last):
        with sealing.system('a test: every batch of the farm'):
            every = set(Batch.all_objects.values_list('pk', flat=True))
        spans.batches(every)
        return dict.fromkeys(every, last)
    return mock.patch.object(stock_read.Spans, 'upstream', upstream)


def said(holds):
    """What a unit's holds say: the lot, whose withdrawal it is, its end and the whole sentence."""
    return sorted((str(hold.unit_id), str(hold.batch_id), str(hold.withdrawal.batch_id), str(hold.until), hold.estimated,
                   withdrawal.source_key(hold.source), withdrawal.describe(hold)) for hold in holds)


class ReadBack:
    """The comparisons every class of this file makes on its farm."""

    def answers(self, days):
        """Everything the reader is asked for, in words: each unit alone and all of them on each of `days`, the harvests
        inside a withdrawal, and for every batch what a guard compares and what a write locks."""
        with sealing.system('a test: the farm’s units and batches'):
            units = list(Tank.objects.select_related('production_department__site').order_by('code'))
            batches = list(Batch.objects.order_by('code'))
        found = {}
        for day in days:
            found['all', day] = {str(pk): said(holds) for pk, holds in withdrawal.of_units(units, day).items()}
            for unit in units:
                found[unit.code, day] = said(withdrawal.of_units([unit], day).get(unit.pk, ()))
                found[unit.code, day, 'every lot'] = said(self.lots_of(unit, day))
        found['inside'] = sorted(each.message() for each in withdrawal.harvests_inside())
        for batch in batches:
            snapshot = withdrawal.snapshot({batch.pk}, max(days))
            found['guard', batch.code] = ({str(lot): said(holds) for lot, holds in snapshot.held.items()},
                                          sorted(each.message() for each in snapshot.inside.values()),
                                          sorted(map(str, snapshot.scope)), snapshot.since,
                                          sorted(map(str, snapshot.stocked)), sorted(map(str, snapshot.transfers)))
            found['locked', batch.code] = sorted(map(str, withdrawal.held_with({batch.pk})))
        return found

    def lots_of(self, unit, day):
        """The Hold of every lot held in the unit on `day`: its line (`of_units`) says a cause once, for the fish the course
        reached, and leaves out those beside them that wait with them."""
        spans, today = stock_read.Spans(), local_today(unit)
        reader = withdrawal.Reader(spans.between([unit.pk], day, day), today, spans, first=min(day, today), last=day)
        return [hold for hold in reader.lots() if hold.unit_id == unit.pk and hold.on(day)]

    def assertReadBack(self, *days):
        found = self.answers(days)
        with whole_farm():
            whole = self.answers(days)
        for key, right in whole.items():
            with self.subTest(asked=key):
                self.assertEqual(found[key], right)

    def assertAsksNothing(self, write, *args, **fields):
        """A write that changes no withdrawal is not asked about one: its guard's two readings compare the same fish."""
        write(self.user, *args, **fields)                          # WithdrawalChanged would be raised


class ChainCase(ReadBack, LotsTestCase):
    """T-01: A. T-02: B. T-03: C. T-04: D, and T-05: E, which meet nobody. Every one stocked nine days ago or more; `bath`
    holds seven days."""

    def setUp(self):
        super().setUp()
        self.t5 = make_unit('T-05', self.hall)
        self.b, self.c, self.d, self.e = (self.stock(unit, count=2000, days_ago=9) for unit in (self.t2, self.t3, self.t4, self.t5))
        self.days = [self.day(ago) for ago in (5, 3, 0, -2, -3)]

    def go(self, batch, source, target, days_ago, count=500):
        return going_on(stock_services.record_transfer, self.user, source=source, batch=batch, day=self.day(days_ago),
                        legs=[(target, count)], reason='density')

    def holders(self, unit):
        """[(the batch held in the unit today, whose withdrawal holds it)]."""
        return sorted({(self.code(hold.batch_id), self.code(hold.withdrawal.batch_id)) for hold in self.lots_of(unit, self.today)})


class MixedBatchesTests(ChainCase):
    """A is bathed five days ago and joins B four days ago; B goes on to C three days ago. C never saw a course, nor A."""

    def setUp(self):
        super().setUp()
        self.course = self.treat(self.bath, 5, 5)
        self.go(self.a, self.t1, self.t2, 4)
        self.moved = self.go(self.b, self.t2, self.t3, 3)

    def test_fish_two_batches_away_from_the_course_are_held_by_it(self):
        self.assertEqual(self.holders(self.t3), [(self.b.code, self.a.code), (self.c.code, self.a.code)])
        self.assertEqual((self.holders(self.t4), self.holders(self.t5)), ([], []))
        self.assertReadBack(*self.days)

    def test_the_harvest_of_them_lies_inside_it(self):
        self.harvest_of(self.t3, self.c)
        [inside] = withdrawal.harvests_inside()
        self.assertEqual((inside.line.batch, inside.batch), (self.c, self.a))
        self.assertReadBack(*self.days)

    def test_a_void_in_the_middle_frees_them_and_only_them(self):
        going_on(stock_services.void, self.user, self.moved, 'typed twice')
        self.assertEqual((self.holders(self.t2), self.holders(self.t3)),
                         ([(self.a.code, self.a.code), (self.b.code, self.a.code)], []))
        self.assertReadBack(*self.days)

    def test_a_voided_course_holds_nobody(self):
        going_on(services.void_treatment, self.user, self.course, 'never given')
        self.assertEqual([self.holders(unit) for unit in (self.t1, self.t2, self.t3)], [[], [], []])
        self.assertReadBack(*self.days)

    def test_a_write_that_changes_no_withdrawal_asks_nothing(self):
        for unit, batch in ((self.t1, self.a), (self.t2, self.a), (self.t2, self.b), (self.t3, self.c), (self.t4, self.d)):
            with self.subTest(unit=unit.code, batch=batch.code):
                self.assertAsksNothing(stock_services.record_mortality, unit=unit, batch=batch, day=self.today, count=1,
                                       cause='disease')

    def test_fish_that_left_before_the_held_ones_came_are_not_followed_to_them(self):
        """D stood beside B in T-02 until five days ago; the held A came the day after. Nothing holds D."""
        self.go(self.d, self.t4, self.t2, 7)
        self.go(self.d, self.t2, self.t4, 5)
        self.assertEqual(self.holders(self.t4), [])
        self.assertReadBack(*self.days)


class LongChainTests(ChainCase):
    """The held fish of A reach B, whose fish reach C, D and E, a unit a day: further than the levels read unit by unit
    (farm.stock.read.Spans.STEPS), forward from the course and back from the last tank."""

    def test_the_last_tank_of_the_chain_is_held_and_read_back(self):
        self.treat(self.bath, 5, 5)
        units, batches = (self.t1, self.t2, self.t3, self.t4, self.t5), (self.a, self.b, self.c, self.d)
        for step, batch in enumerate(batches):
            self.go(batch, units[step], units[step + 1], 4 - step)
        self.assertGreater(len(batches), stock_read.Spans.STEPS + 1)
        self.assertEqual(self.holders(self.t5), [(self.d.code, self.a.code), (self.e.code, self.a.code)])
        self.assertReadBack(*self.days)


class SharedForADayTests(ChainCase):
    """A, bathed five days ago, is put in with B four days ago and taken on to T-05 the same day: at the end of no day were
    they in one unit."""

    def setUp(self):
        super().setUp()
        self.treat(self.bath, 5, 5)
        self.go(self.a, self.t1, self.t2, 4)
        self.go(self.a, self.t2, self.t5, 4)

    def test_a_day_is_enough(self):
        self.assertEqual(self.holders(self.t2), [(self.b.code, self.a.code)])
        self.assertEqual(self.holders(self.t5), [(self.a.code, self.a.code), (self.e.code, self.a.code)])
        self.assertReadBack(*self.days)

    def test_and_goes_on_with_the_fish(self):
        self.go(self.b, self.t2, self.t3, 1)
        self.assertEqual(self.holders(self.t3), [(self.b.code, self.a.code), (self.c.code, self.a.code)])
        self.assertReadBack(*self.days)


class SplitTests(ChainCase):
    """A part of A goes to C's tank before the bath, another to B's after it; and the bath of a course of three days catches
    the fish that came in during it."""

    def test_the_part_that_left_before_the_course_is_free_and_the_part_after_it_is_held(self):
        self.go(self.a, self.t1, self.t3, 6)
        self.treat(self.bath, 5, 5)
        self.go(self.a, self.t1, self.t2, 4)
        self.assertEqual(self.holders(self.t3), [])
        self.assertEqual(self.holders(self.t2), [(self.a.code, self.a.code), (self.b.code, self.a.code)])
        self.assertReadBack(*self.days)

    def test_the_parts_met_again_are_held_together(self):
        self.go(self.a, self.t1, self.t3, 6)
        self.treat(self.bath, 5, 5)
        self.go(self.a, self.t1, self.t4, 4)
        self.go(self.d, self.t4, self.t3, 2)                       # D stood beside the held part, and takes it to C
        self.assertIn((self.c.code, self.a.code), self.holders(self.t3))
        self.assertReadBack(*self.days)

    def test_fish_that_came_during_the_course_are_exposed_with_the_others(self):
        self.go(self.b, self.t2, self.t1, 4)
        self.treat(self.bath, 5, 3)
        self.go(self.b, self.t1, self.t3, 1)
        self.assertIn((self.c.code, self.b.code), self.holders(self.t3))
        self.assertReadBack(*self.days)

    def test_fish_that_left_before_the_last_day_of_the_course_are_held_as_long(self):
        self.go(self.a, self.t1, self.t3, 4)
        self.treat(self.bath, 5, 2)
        self.assertEqual(self.holders(self.t3), [(self.a.code, self.a.code), (self.c.code, self.a.code)])
        self.assertReadBack(*self.days)


class OldCoursesTests(ChainCase):
    """A course long over by its days still holds: a floor, or no rule to end it by."""

    def test_a_floor_holds_every_batch_the_fish_met_since(self):
        short = self.medicine(name='Short', days=1)
        course = self.treat(short, 8, 8)
        moved = withdrawal.Moved(course, self.a.pk, self.day(-3), withdrawal.end_of(course, self.a.pk))
        services.set_floors([moved], 'landing', 'A new rule.')
        self.go(self.a, self.t1, self.t2, 4)
        self.go(self.b, self.t2, self.t3, 3)
        self.assertEqual({hold.until for hold in self.held(self.t3)}, {self.day(-3)})
        self.assertEqual(self.holders(self.t3), [(self.b.code, self.a.code), (self.c.code, self.a.code)])
        self.assertReadBack(*self.days)

    def test_a_medicine_without_a_row_and_a_medicated_feeding_no_course_covers(self):
        self.treat(self.medicine(name='No row'), 8, 8)
        medicated = Feed.objects.create(name='Med', code='MED', feed_type='medicated', pellet_size_mm=4)
        with gate.opened('test fixture: a medicated feeding straight in the database'):
            FeedingRecord.objects.create(unit=self.t2, date=self.day(6), feed=medicated, amount_kg=1)
        self.go(self.b, self.t2, self.t3, 3)
        self.go(self.a, self.t1, self.t4, 3)
        self.assertEqual(self.holders(self.t3), [(self.b.code, self.b.code), (self.c.code, self.b.code)])
        self.assertEqual(self.holders(self.t4), [(self.a.code, self.a.code), (self.d.code, self.a.code)])
        self.assertReadBack(*self.days)


class CleanerFishTests(ReadBack, CleanerWithdrawalTestCase):
    """Held cleaner fish hold no other fish (the owner's decision 6), so nothing is followed back to them; what holds
    them is."""

    def days(self):
        return [self.day(ago) for ago in (3, 1, 0, -4)]

    def test_nobody_is_held_through_the_cleaner_fish(self):
        self.join(self.bathed_lump)
        self.assertEqual({hold.batch_id for hold in self.lots_of(self.cage, self.today)}, {self.bathed_lump.pk})
        self.assertReadBack(*self.days())

    def test_the_cleaner_fish_are_held_through_the_others(self):
        self.join(self.bathed_salmon)
        self.assertEqual({hold.batch_id for hold in self.lots_of(self.cage, self.today)},
                         {self.bathed_salmon.pk, self.salmon_batch.pk, self.lump_batch.pk})
        self.assertReadBack(*self.days())


class HiddenTrialTests(ReadBack, StoredWordsWorld):
    """X, a trial the outsider may not see, bathed its fish and moved some in with the open tank's: the hold is there for
    everyone, whoever asks, and its words name nothing hidden."""

    def test_the_hold_of_a_hidden_course_is_found_by_whoever_asks(self):
        for user in (None, self.outsider, self.member):
            with self.subTest(user=user), (world.as_person(user) if user else sealing.system('a test')):
                self.assertEqual({hold.batch_id for hold in self.lots_of(self.open_tank, self.today)},
                                 {self.sealed_batch.pk, self.open_batch.pk})
                self.assertReadBack(self.today)


class WhatIsNotReadTests(ChainCase):
    """The other side: the batches and the courses that cannot concern the fish asked are left where they are."""

    def read_for(self, unit):
        """(the codes of the batches followed, the courses read) of the reader of a unit's own line."""
        readers, made = [], withdrawal.Reader.__init__

        def noted(reader, *args, **kwargs):
            made(reader, *args, **kwargs)
            readers.append(reader)
        with mock.patch.object(withdrawal.Reader, '__init__', noted):
            withdrawal.of_units([unit])
        [reader] = readers
        return {self.code(batch_id) for batch_id in reader.matters}, {each.pk for each in reader.treatments}

    def test_only_where_the_fish_and_those_they_met_were(self):
        first, second = self.treat(self.bath, 5, 5), self.treat(self.bath, 4, 4, units=[self.t4])
        self.go(self.a, self.t1, self.t2, 4)
        self.assertEqual(self.read_for(self.t2), ({self.a.code, self.b.code}, {first.pk}))
        self.assertEqual(self.read_for(self.t4), ({self.d.code}, {second.pk}))
        self.assertEqual(self.read_for(self.t5), ({self.e.code}, set()))

    def test_not_what_those_fish_met_after_they_had_parted(self):
        """B stood beside A until three days ago; D, which A met since, is no way to B. C is read: A came to it on the day it
        left B, and the order of two moves of one day is not known."""
        self.go(self.a, self.t1, self.t2, 5)
        self.go(self.a, self.t2, self.t3, 3, count=500)
        self.go(self.d, self.t4, self.t3, 1)
        self.assertEqual(self.read_for(self.t2)[0], {self.a.code, self.b.code, self.c.code})
