"""The estimate's cost at the right layer (REVIEW-1 of core-fixes-5, M1). Density, capacity, a dialog's room, the capacity
and size questions of fish arriving and the 10 % feeding acknowledgement read the estimate of today (or of an
operation's day), and the estimate runs from the fish's last measured point (a weighing, a stocking, fish graded in):
feed given before it changes nothing. So the walk that makes it (farm.feeding.read.estimated) reads the feedings from the
oldest measured point the fish asked about run from, never the lineage's whole history, and gives the very figures the
whole walk gives. A dialog without rows of units builds no room; the room is worked out only when a page draws it.

Before, every stock dialog (a mortality entry on a floor tablet included) walked every feeding ever recorded in every
unit that takes fish, once for the page and once for its save, and every feeding write walked its unit's whole history
inside the write's locks."""
import time
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .. import withdrawal_gate
from ..feeding import read as feeding_read, services as feeding_services
from ..feeding.views import next_meal
from ..handling import check
from ..models import Feed, FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate, Tank
from ..stock import services as stock_services
from .helpers import correction_window, make_species, one_sum_of_the_fish, role, stock_fish
from .test_feeding import FEEDING_KEEPER
from .test_protocols import ProtocolTestCase
from .test_stock import STOCK_KEEPER, make_unit

D = Decimal
FIELDS = ('batch_id', 'fish', 'grams', 'end_g', 'capped_start_g', 'capped_end_g', 'measured_on', 'blind_days',
          'outside_days', 'capped_days', 'start_fish', 'fed_since_kg', 'fed_kg', 'ration_kg', 'left_kg', 'next_meal_kg',
          'counted_feedings')


def figures_of(unit_day):
    return sorted((tuple(getattr(share, name) for name in FIELDS) for share in unit_day.shares), key=str)


class TheSameFiguresTests(ProtocolTestCase):
    """A batch weighed, fed, split by plain transfers into a second tank (two lots with different measured points meet
    there), a second batch stocked and graded into a third tank, a recount that finds more fish, a death: the walk from
    the measured points gives what the whole walk gives, on every day asked."""

    def setUp(self):
        super().setUp()
        self.salmon.max_weight_ratio = None
        self.salmon.save()
        self.t3 = make_unit('T-03', self.hall)
        protocol = self.make_protocol()
        for unit in (self.t1, self.t2, self.t3):
            self.assign(protocol, unit=unit, days_ago=20)
        self.water('13', hours=24 * 21)
        A = self.batch
        weigh = stock_services.record_weighing
        weigh(self.user, unit=self.t1, batch=A, day=self.day(18), avg_weight_g=D(52))
        self.second = self.stock(self.t2, count=2000, weight='80', days_ago=14)
        self.move(self.t1, self.t2, A, 1000, 12)
        weigh(self.user, unit=self.t1, batch=A, day=self.day(8), avg_weight_g=D(56))
        self.move(self.t1, self.t2, A, 500, 6)
        stock_services.record_grading(
            self.user, source=self.t2, batch=self.second, day=self.day(4), outputs=[(self.t3, 500, D(90), 'Large')],
            remainder_avg_weight_g=D(85), handling_ack=check.assess('grading', self.t2, self.day(4)).fingerprint)
        stock_services.record_count_correction(self.user, unit=self.t1, batch=A, day=self.day(3), count_delta=100,
                                               reason='Counted at the vaccination')
        self.mortality(A, 50, days_ago=2, unit=self.t2)
        with withdrawal_gate.opened('test fixture: feedings written straight in the database'):
            for unit, kilos, first in ((self.t1, '4', 17), (self.t2, '1', 13), (self.t3, '0.3', 3)):
                for days_ago in range(first, 0, -1):
                    FeedingRecord.objects.create(unit=unit, date=self.day(days_ago), feed=self.feed, amount_kg=D(kilos),
                                                 meals=1)

    def move(self, source, into, batch, count, days_ago):
        day = self.day(days_ago)
        return stock_services.record_transfer(self.user, source=source, batch=batch, day=day, legs=[(into, count)],
                                              reason='split',
                                              handling_ack=check.assess('transport', source, day, batch).fingerprint)

    def test_the_walk_from_the_measured_points_gives_the_whole_walks_figures(self):
        days = [(unit.pk, self.today) for unit in (self.t1, self.t2, self.t3)]
        days += [(self.t1.pk, self.day(5)), (self.t2.pk, self.day(5)), (self.t2.pk, self.day(10))]
        units = [self.t1.pk, self.t2.pk, self.t3.pk]
        whole = feeding_read.project(units, days)
        bounded = feeding_read.estimated(units, days)
        for key in days:
            with self.subTest(unit=key[0], day=key[1]):
                self.assertEqual(figures_of(bounded.days[key]), figures_of(whole.days[key]))
        # and it read the feedings from the oldest measured point of the fish asked about: T-02's lots carry A's
        # weighing of 18 days ago (the older of the two lots that met there), never the stocking of 20 days ago
        with mock.patch.object(feeding_read, 'feedings', wraps=feeding_read.feedings) as read:
            feeding_read.estimated([self.t2.pk], [(self.t2.pk, self.today)])
        self.assertEqual({call.args[1] if len(call.args) > 1 else call.kwargs.get('since')
                          for call in read.call_args_list}, {self.day(18)})


    def test_the_meal_board_says_what_every_feeding_ever_would_say(self):
        """FED-C2: the board reads from the measured points only; every row of it, the lots that met in T-02 too, says what it
        said when it read everything since the fish came in."""
        def rows():
            board = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})
            return {row['unit'].code: figures_of(row['day']) for row in board.context['rows']}
        said = rows()
        with mock.patch.object(feeding_read, '_measured_from', return_value=None):
            whole = rows()
        self.assertEqual(set(said), {'T-01', 'T-02', 'T-03'})
        self.assertEqual(said, whole)


def read_feedings(test, call):
    """(what `call` returns, [the day each read of the feedings starts from: None for every feeding ever])."""
    with mock.patch.object(feeding_read, 'feedings', wraps=feeding_read.feedings) as read:
        found = call()
    return found, [each.args[1] if len(each.args) > 1 else each.kwargs.get('since') for each in read.call_args_list]


class OnlyFromTheMeasuredPointTests(ProtocolTestCase):
    """10,000 salmon in T-01 stocked 20 days ago and weighed 5 days ago, fed every day: the room a dialog gives, the
    capacity question of a transfer in and the 10 % acknowledgement of a feeding read the feed from the weighing on."""

    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        for days_ago in range(19, 0, -1):
            self.record(kilos='5', days_ago=days_ago)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(5), avg_weight_g=D(55))
        self.other = self.stock(self.t2, count=100, weight='50', days_ago=1)

    def test_a_dialog_with_units_reads_the_feed_from_the_last_weighing(self):
        page, since = read_feedings(self, lambda: self.client.get(
            reverse('farm:stock_transfer', args=[self.t2.pk]), headers={'X-Modal': '1'}))
        self.assertContains(page, 'T-01 · Unit T-01 —')
        self.assertTrue(since)
        self.assertNotIn(None, since)
        self.assertEqual(min(since), self.day(5))

    def test_a_dialog_without_units_works_out_no_room(self):
        page, since = read_feedings(self, lambda: self.client.get(
            reverse('farm:stock_mortality', args=[self.t1.pk]), headers={'X-Modal': '1'}))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(since, [])

    def test_a_feeding_write_reads_the_feed_from_the_last_weighing(self):
        _record, since = read_feedings(self, lambda: self.record(kilos='5', days_ago=0))
        self.assertTrue(since)
        self.assertNotIn(None, since)

    def test_the_records_page_reads_the_feed_from_the_last_weighing(self):
        """The records list marks each record fed outside the table (8-G1): from the walk of the listed records' days."""
        page, since = read_feedings(self, lambda: self.client.get(reverse('farm:feeding_records')))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(None, since)

    def test_the_meal_board_and_record_meal_answer_from_the_last_weighing(self):
        """FED-C2. By hand: 10,000 fish of 55 g five days ago and 5 kg on that day and each of the four since, at an FCR of
        1.00: 25 kg more, 575 kg. At 13 °C the table gives 1.20 % of it, 6.90 kg, in four meals of 1.725 kg."""
        self.water('13')
        board, since = read_feedings(self, lambda: self.client.get(reverse('farm:meal_board'), {'ui': 'classic'}))
        self.assertEqual(set(since), {self.day(5)}, 'the board read feedings from before the weighing')
        row = next(row for row in board.context['rows'] if row['unit'] == self.t1)
        share = row['day'].production[0]
        self.assertEqual((share.grams, share.fed_since_kg, share.ration_kg), (D(575000), D(25), D('6.90')))
        self.assertContains(board, '<span class="ui-code">6.9 kg</span>')
        meal, since = read_feedings(self, lambda: next_meal(self.t1))
        self.assertEqual(set(since), {self.day(5)}, 'Record meal read feedings from before the weighing')
        self.assertEqual(meal['amount_kg'], D('1.725'))

    def test_the_capacity_question_reads_the_feed_from_the_last_weighing(self):
        _operation, since = read_feedings(self, lambda: stock_services.record_transfer(
            self.user, source=self.t2, batch=self.other, day=self.today, legs=[(self.t1, 10)], reason='split',
            handling_ack=check.assess('transport', self.t2, self.today, self.other).fingerprint))
        self.assertTrue(since)
        self.assertNotIn(None, since)


# ---- the cost on a large farm --------------------------------------------------------------------------------------
UNITS, DAYS = 40, 400
# Bounds with room for a slow runner; the measured figures are printed (the CI log), the statements are pinned below by
# the constancy test.
MAX_SECONDS, MAX_STATEMENTS = 20.0, 600


def build_farm(cls, units, days):
    """`units` tanks, each with 1,000 salmon of 50 g stocked `days` days ago, weighed 200 and 30 days ago (at half and at
    a tenth of a shorter history), one protocol on every tank, 0.5 kg fed every day since the stocking."""
    from django.contrib.auth import get_user_model

    from ..models import ProductionDepartment, Site
    user = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
    user.groups.add(role('Keeper', *STOCK_KEEPER, *FEEDING_KEEPER))
    cls.user = get_user_model().objects.get(pk=user.pk)
    site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
    cls.hall = ProductionDepartment.objects.create(site=site, name='Hall A', code='HA')
    cls.feed = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower', pellet_size_mm=D(4))
    cls.species = make_species()
    cls.species.max_weight_ratio = None
    cls.species.save()
    cls.protocol = FeedingProtocol.objects.create(name='Grow-out', species=cls.species, expected_fcr=D('1.00'),
                                                  status='active')
    band = ProtocolBand.objects.create(protocol=cls.protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                       meals_per_day=4)
    for column, sfr in (('4', '1.00'), ('20', '2.00')):
        ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(sfr))
    cls.units = []
    add_units(cls, units, days)


def add_units(cls, count, days):
    """`count` more tanks of the farm, each with its fish, weighings, protocol and feedings (`build_farm`)."""
    added = [make_unit(f'T-{number:02d}', cls.hall) for number in range(len(cls.units) + 1, len(cls.units) + count + 1)]
    with correction_window(days + 10):
        for unit in added:
            batch = stock_fish(cls.user, unit, 1000, '50', days_ago=days, species=cls.species)
            today = stock_services.local_today(unit)
            for weighed in (min(200, days // 2), min(30, days // 10)):
                stock_services.record_weighing(cls.user, unit=unit, batch=batch, day=today - timedelta(days=weighed),
                                               avg_weight_g=D(50 + days - weighed))
            ProtocolAssignment.objects.create(protocol=cls.protocol, unit=unit, valid_from=today - timedelta(days=days))
    cls.today = stock_services.local_today(added[0])
    with withdrawal_gate.opened('test fixture: a farm’s history of feedings written straight in the database'):
        FeedingRecord.objects.bulk_create([
            FeedingRecord(unit=unit, date=cls.today - timedelta(days=days_ago), feed=cls.feed, amount_kg=D('0.5'),
                          meals=4)
            for unit in added for days_ago in range(days - 1, 0, -1)])
    cls.units += added


def measure(call):
    """(statements, seconds) of `call`."""
    with CaptureQueriesContext(connection) as log:
        started = time.perf_counter()
        call()
        seconds = time.perf_counter() - started
    return len(log), seconds


class CostCase(TestCase):
    UNITS = DAYS_BACK = None

    @classmethod
    def setUpTestData(cls):
        build_farm(cls, cls.UNITS, cls.DAYS_BACK)

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.user)

    def costs(self):
        """{what: (statements, seconds)} of the pages and the write the estimate is read on, printed (the CI log)."""
        first = self.units[0]
        found = {
            'production units': measure(lambda: self.assertEqual(self.client.get(
                reverse('farm:production_units'), {'ui': 'classic'}).status_code, 200)),
            'transfer dialog': measure(lambda: self.assertEqual(self.client.get(
                reverse('farm:stock_transfer', args=[first.pk]), headers={'X-Modal': '1'}).status_code, 200)),
            'mortality dialog': measure(lambda: self.assertEqual(self.client.get(
                reverse('farm:stock_mortality', args=[first.pk]), headers={'X-Modal': '1'}).status_code, 200)),
            'feeding write': measure(lambda: feeding_services.record_feeding(
                self.user, unit=first, day=self.today, feed=self.feed, amount_kg=D('0.5'), meals=1)),
            'records page': measure(lambda: self.assertEqual(self.client.get(
                reverse('farm:feeding_records')).status_code, 200)),
        }
        print(f'\nM1 cost, {Tank.objects.count()} units, {self.DAYS_BACK} days of feedings '
              f'({FeedingRecord.objects.count()} records): '
              + '; '.join(f'{what} {statements} statements, {seconds:.2f} s'
                          for what, (statements, seconds) in found.items()))
        return found


class LargeFarmTests(CostCase):
    UNITS, DAYS_BACK = UNITS, DAYS

    def test_the_pages_and_a_feeding_write_on_a_large_farm(self):
        for what, (statements, seconds) in self.costs().items():
            with self.subTest(what=what):
                self.assertLess(seconds, MAX_SECONDS)
                self.assertLess(statements, MAX_STATEMENTS)


class ConstancyTests(CostCase):
    UNITS, DAYS_BACK = 6, 60

    @one_sum_of_the_fish
    def test_the_statements_do_not_grow_with_the_units(self):
        """6 units against 24 with the same history: the same statements (measured once first, so what a first
        request reads once, the rights and the settings, is read before either is counted)."""
        self.costs()
        six = {what: statements for what, (statements, _seconds) in self.costs().items()}
        add_units(type(self), 18, self.DAYS_BACK)
        twenty_four = {what: statements for what, (statements, _seconds) in self.costs().items()}
        self.assertEqual(six, twenty_four)
