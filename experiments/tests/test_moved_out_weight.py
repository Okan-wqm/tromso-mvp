"""FED-LATE-1: fish fed in a trial's tank and moved out since weigh the same for whoever reads them in the open tank. The
trial's table is assigned to its tank over days that meet its cell, so the row is hidden from whoever may not read the
trial; the feeding walk read it as the person, and the feedings of the tank before the cell, open to everyone, grew
nothing: a projected weight too low, with a board that said the fish had no table on those days. And fish that ate inside
the cell and left it weighed what they weighed as stocked. The weight is the stock's (farm.feeding.read.project), as
density reads it; the trial's table, its name, its FCR and the feed given in its cell are said to nobody outside it."""
import re
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import sealing
from farm import withdrawal_gate
from farm.feeding import read as feeding_read
from farm.handling import check
from farm.models import (FeedingProtocol, FeedingRecord, ProductionPlan, ProtocolAssignment, ProtocolBand, ProtocolRate,
                         Tank)
from farm.stock import read as stock_read, services as stock_services
from farm.templatetags.feeding import feed_kg
from farm.templatetags.stock import grams
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit

from . import world
from .test_batch_survival_sealed import build_past_cell, monitoring_card
from .test_confidential import in_look
from .test_filters_named import MANIFEST


def table(cls, name, fcr, sfr, unit, **days):
    """A feeding table of one band assigned to `unit`: `sfr` % a day at any temperature, `fcr`."""
    protocol = FeedingProtocol.objects.create(name=name, species=cls.salmon, expected_fcr=Decimal(fcr), status='active')
    band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed, meals_per_day=4)
    for column in ('0', '30'):
        ProtocolRate.objects.create(band=band, temperature_c=Decimal(column), sfr_pct=Decimal(sfr))
    return ProtocolAssignment.objects.create(protocol=protocol, unit=unit, **days)


@withdrawal_gate.opened('test fixture: feedings written straight in the database')
def fed(cls, unit, days_ago, kilos):
    for ago in days_ago:
        FeedingRecord.objects.create(unit=unit, date=cls.today - timedelta(days=ago), feed=cls.feed, amount_kg=Decimal(kilos))


def moved(cls, source, batch, to, days_ago, count):
    day = cls.today - timedelta(days=days_ago)
    stock_services.record_transfer(
        cls.boss, source=source, batch=batch, day=day, legs=[(to, count)], reason='density',
        handling_ack=check.assess('transport', source, day, batch).fingerprint)


def day_of(unit, day):
    """What the walk keeps of `unit` on `day` for who is looking: [the figures of each share]."""
    found = feeding_read.project([unit.pk], [(unit.pk, day)]).days.get((unit.pk, day))
    return None if found is None else [
        (share.batch_id, share.start_g, share.end_g, share.capped_end_g, share.blind_days, share.outside_days, share.ration_kg,
         share.left_kg) for share in found.shares]


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class MovedOutWeightTests(TestCase):
    """X's third tank is in X's cell from five days ago. E grew in it on X's diet before the cell and was moved to T-02 two
    days before it; F was stocked into it on the cell's first day, fed there on two days and moved to T-03 two days ago;
    both open tanks are fed by the farm's own table."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.trial = cls.sealed_tanks[2]
        cls.before, cls.during = make_unit('T-02', cls.hall), make_unit('T-03', cls.hall)
        long_ago = cls.today - timedelta(days=40)
        table(cls, 'XQZ diet', '0.77', '3.00', cls.trial, valid_from=long_ago)
        for unit in (cls.before, cls.during, cls.open_tank):
            table(cls, f'Farm table {unit.code}', '1.00', '1.00', unit, valid_from=long_ago)
        cls.grown = stock_fish(cls.boss, cls.trial, 200, '50', days_ago=world.BEGAN + 12, species=cls.salmon)
        fed(cls, cls.trial, range(world.BEGAN + 11, world.BEGAN + 3, -1), '0.25')
        moved(cls, cls.trial, cls.grown, cls.before, world.BEGAN + 2, 200)
        cls.eaten = stock_fish(cls.boss, cls.trial, 100, '40', days_ago=world.BEGAN, species=cls.salmon)
        fed(cls, cls.trial, (world.BEGAN - 1, world.BEGAN - 2), '0.1')
        moved(cls, cls.trial, cls.eaten, cls.during, 2, 100)
        for unit in (cls.before, cls.during):
            fed(cls, unit, (1,), '0.02')
        for batch in (cls.grown, cls.eaten):
            ProductionPlan.objects.create(batch=batch, target_weight_g=Decimal(90))
        everything = world.area_perms(exclude_apps=('reports',))
        cls.keeper = world.person('keeper', *everything, 'experiments.oversee_experiment')
        cls.writer = world.person('writer', *everything, *world.area_perms(actions=('add',), exclude_apps=('reports',)))
        cls.outsiders = (cls.staff, cls.researcher, cls.writer)
        cls.insiders = (cls.keeper, cls.lead, cls.boss)
        cls.held = ((cls.before, cls.grown), (cls.during, cls.eaten))

    def page(self, user, look, address, **query):
        client = in_look(Client(), look)
        client.force_login(user)
        response = client.get(address, query)
        self.assertEqual(response.status_code, 200, address)
        return response

    def test_the_figures_are_the_systems_whoever_reads_them(self):
        for unit, batch in self.held:
            system = day_of(unit, self.today)
            stocked = Decimal(50 if batch == self.grown else 40)
            self.assertGreater(system[0][2], stocked * Decimal('1.04'))                  # it grew in X's tank
            for user in (*self.outsiders, *self.insiders):
                with self.subTest(unit=unit.code, user=user.username), sealing.as_viewer(user):
                    self.assertEqual(day_of(unit, self.today), system)
                    # and the one density, the room and the questions read
                    stock = feeding_read.with_estimates(stock_read.stock_of([unit]), user=user)
                    self.assertAlmostEqual(stock[unit.pk].estimate.factors[batch.pk] * system_book(stock[unit.pk]), system[0][3], 9)

    def test_a_page_that_asks_the_estimate_twice_says_what_one_that_asks_it_once_says(self):
        """The company overview counts what needs a look from the rations it walks as the person, and gives its sites the
        estimates of that walk (`with_estimates`): the ones read on their own, as the system, for everyone."""
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                with sealing.as_viewer(user):
                    alone = feeding_read.with_estimates(stock_read.stock_of(list(Tank.objects.all())))
                with sealing.as_viewer(user):
                    counted = stock_read.stock_of(list(Tank.objects.all()))
                    feeding_read.with_estimates(counted, days=feeding_read.rations_today(counted))
                    with mock.patch.object(feeding_read, 'project', side_effect=AssertionError('walked again')):
                        after = feeding_read.with_estimates(stock_read.stock_of(list(Tank.objects.all())))
                self.assertTrue(alone)
                self.assertEqual({pk: item.estimate for pk, item in after.items()}, {pk: item.estimate for pk, item in alone.items()})

    def test_every_page_shows_everyone_the_same_weight_and_nothing_of_the_trial(self):
        for unit, batch in self.held:
            [(_batch, _start, now, *_rest, left)] = day_of(unit, self.today)
            weight = grams(now)
            pages = {
                'the meal board': lambda user, look: self.page(user, look, reverse('farm:meal_board')),
                'by unit and day': lambda user, look: self.page(user, look, reverse('farm:feeding_records'), view='days', unit=unit.pk),
                'production plans': lambda user, look: self.page(user, look, reverse('farm:productionplan_list')),
                'the growth plan': lambda user, look: self.page(user, look, reverse('farm:production_plan', args=[unit.pk, batch.pk])),
                'the drawer': lambda user, look: self.page(user, look, reverse('farm:production_units'), unit=unit.pk),
            }
            for look in ('', 'next'):
                for name, ask in pages.items():
                    for user in (*self.outsiders, *self.insiders):
                        with self.subTest(page=name, look=look or 'classic', unit=unit.code, user=user.username):
                            # a figure on a named line of a cell never breaks from its unit (core.listprops.named)
                            html = world.page_text(ask(user, look)).replace('\u00a0', ' ').replace('\\u00a0', ' ')
                            self.assertIn(weight, html)
                            if user in self.outsiders:             # (the team reads X's tanks without a table too)
                                self.assertNotIn('without an expected FCR', html)
                                self.assertNotIn('XQZ diet', html)
                for user in (*self.outsiders, *self.insiders):
                    with self.subTest(page='the card', look=look or 'classic', unit=unit.code, user=user.username):
                        self.assertIn(feed_kg(left), monitoring_card(self, user, unit, look))

    def test_the_weighing_dialog_compares_with_the_same_weight(self):
        for unit, _batch in self.held:
            weight = day_of(unit, self.today)[0][1]
            for user in (self.writer, self.boss):
                with self.subTest(unit=unit.code, user=user.username):
                    page = self.page(user, '', reverse('farm:stock_weighing', args=[unit.pk]))
                    self.assertEqual(page.context['estimate']['estimated_g'], weight)
                    self.assertEqual(page.context['estimate']['blind_said'], '')

    def test_a_weighing_says_how_far_the_estimate_was_and_to_outsiders_nothing_of_the_trials_fcr(self):
        """The expected FCR since the point before is X's diet's: 0.77, what F's fish ate of it in the cell with it."""
        for unit, batch in self.held:
            estimated = day_of(unit, self.today)[0][1]
            stock_services.record_weighing(self.boss, unit=unit, batch=batch, day=self.today, avg_weight_g=Decimal(60))
            for user in (*self.outsiders, *self.insiders):
                with self.subTest(unit=unit.code, user=user.username), sealing.as_viewer(user):
                    [correction] = feeding_read.project([unit.pk], [(unit.pk, self.today)]).corrections(unit.pk)
                    self.assertEqual((correction.estimated_g, correction.measured_g), (estimated, Decimal(60)))
                    self.assertEqual(correction.expected_fcr is None, user in self.outsiders)
                    self.assertIsNone(correction.realised_fcr)            # (the point before is in another tank)

    def test_feed_eaten_in_the_cell_on_the_day_of_the_move_is_said_without_its_kilos(self):
        stocked = stock_fish(self.boss, self.trial, 100, '40', days_ago=3, species=self.salmon)
        fed(self, self.trial, (0,), '0.05')
        arrived = make_unit('T-04', self.hall)
        table(self, 'Farm table T-04', '1.00', '1.00', arrived, valid_from=self.today - timedelta(days=40))
        moved(self, self.trial, stocked, arrived, 0, 100)
        system = day_of(arrived, self.today)
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                self.assertEqual(day_of(arrived, self.today), system)
                [share] = feeding_read.project([arrived.pk], [(arrived.pk, self.today)]).days[(arrived.pk, self.today)].shares
                self.assertEqual(share.elsewhere_said, 'fed in a restricted unit before the move' if user in self.outsiders
                                 else f'{feed_kg(Decimal("0.05"))} eaten in {self.trial.code} before the move')


def system_book(stock):
    """The measured average of the one batch of `stock`, in grams."""
    [share] = stock.counted
    return share.avg_weight_g


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class PastCellWeightTests(TestCase):
    """X's third tank was in the cell until yesterday (PastCellStayTests' world), its fish fed there yesterday by X's table,
    and is open today: today's weight is one for everybody, and nothing is said of a day inside the cell."""

    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        table(cls, 'XQZ diet', '0.80', '3.00', cls.tank, valid_from=cls.today - timedelta(days=40))
        fed(cls, cls.tank, (1,), '0.1')

    def test_today_is_one_weight_and_a_day_of_the_cell_is_not_said(self):
        today, yesterday = self.today, self.today - timedelta(days=1)
        system = day_of(self.tank, today)
        self.assertGreater(system[0][2], Decimal(50))
        for user in (self.staff, self.researcher, self.lead, self.boss):
            outside = user in (self.staff, self.researcher)
            with self.subTest(user=user.username), sealing.as_viewer(user):
                self.assertEqual([share[:4] for share in day_of(self.tank, today)], [share[:4] for share in system])
                self.assertEqual(day_of(self.tank, yesterday) is None, outside)

    def test_by_unit_and_day_lists_no_day_of_the_cell(self):
        for look in ('', 'next'):
            for user, days in ((self.staff, [self.today]), (self.lead, [self.today - timedelta(days=ago) for ago in range(3)])):
                with self.subTest(look=look or 'classic', user=user.username):
                    client = in_look(Client(), look)
                    client.force_login(user)
                    page = client.get(reverse('farm:feeding_records'), {'view': 'days', 'unit': self.tank.pk})
                    self.assertEqual([row['day'] for row in page.context['day_rows']], days)
                    if user is self.staff:
                        # the tank is open today and its fish eat by the table left on it, which is said (EXP-LATE-1: a
                        # standing row, begun before the cell); of the cell's days nothing
                        text = world.page_text(page)
                        self.assertIn('XQZ diet: 3.00 %', text)
                        self.assertNotIn(world.CANARY, re.sub(r'XQZ-3|XQZ tank XQZ-3|XQZ diet: 3.00 %', '', text))
