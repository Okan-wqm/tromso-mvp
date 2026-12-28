"""Whose a day's feed was when fish left the unit that day (farm/feeding/order.py: FED-2, FED-6, 11-G7). Every figure is
worked out by hand for 10,000 fish of 50 g (500 kg) on a table of 2 % a day and an FCR of 1.00 with nothing uneaten: the
day's ration is 10 kg, and fish that ate it weigh 51 g."""
import random
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from ..feeding import read, services
from ..feeding.fold import Feeding, walk
from ..feeding.projection import Projector
from ..feeding.ration import Policy, StandIn, Table
from ..handling import check
from ..stock import services as stock_services
from ..stock.fold import Line, Op
from .test_protocols import ProtocolTestCase, Row, band, protocol, temperature

D = Decimal
DAY = date(2026, 11, 4)
ALL = ('T1', 'T2', 'T3')
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def feeding_policy(uneaten=None, sfr='2.00', weather=None, without=()):
    """Every unit but those of `without` on one table at 13.2 °C, or at a stand-in (`weather`)."""
    table = Table(protocol(uneaten=uneaten), (band(0, None, table=((12, sfr), (14, sfr))),))
    return Policy([Row('P', unit_id=unit) for unit in ALL if unit not in without], {'P': table},
                  {batch: 'S' for batch in ('B1', 'B2')}, lambda unit_id, day: weather or temperature())


class Farm:
    """A small ledger, in the order it is written: T1 holds 10,000 fish of B1 at 50 g since the day before DAY."""

    def __init__(self, stocked=True, fish=10000, weight='50'):
        self.lines, self.feeds, self.ops = [], [], 0
        if stocked:
            self.input('T1', 'B1', fish, weight, DAY - timedelta(days=1))

    def _op(self, kind, day):
        self.ops += 1
        return Op(f'op{self.ops}', kind, day, self.ops)

    def _line(self, op, unit, batch, kind, delta, weight=None, pair=None):
        self.lines.append(Line(len(self.lines) + 1, op, unit, batch, kind, delta, None if weight is None else D(weight), pair))

    def input(self, unit, batch, fish, weight='50', day=DAY):
        self._line(self._op('input', day), unit, batch, 'input', fish, weight)
        return self

    def move(self, source, target, fish, batch='B1', day=DAY):
        op = self._op('transfer', day)
        self._line(op, source, batch, 'transfer_out', -fish, pair=0)
        self._line(op, target, batch, 'transfer_in', fish, pair=0)
        return self

    def out(self, kind, fish, unit='T1', batch='B1', day=DAY):
        self._line(self._op(kind, day), unit, batch, kind, -fish)
        return self

    def weigh(self, unit, weight, batch='B1', day=DAY):
        self._line(self._op('weighing', day), unit, batch, 'weighing', 0, weight)
        return self

    def feed(self, kilos, unit='T1', meals=4, day=DAY):
        self.feeds.append(Feeding(f'feeding {len(self.feeds)}', unit, day, D(kilos), meals, (len(self.feeds),)))
        return self

    def days(self, policy=None, asked=None, feeds=None):
        asked = [(unit, DAY) for unit in ALL] if asked is None else asked
        projector = Projector(policy or feeding_policy(), asked, names={'T1': 'T-01'})
        walk(self.lines, self.feeds if feeds is None else feeds, asked, projector=projector)
        return projector.days


def figures(share):
    return (share.fish, round(share.end_g, 6), round(share.fed_kg, 6), round(share.left_kg, 6), round(share.over_kg, 6))


class WhoAteTheDaysFeedTests(SimpleTestCase):
    def unit(self, day):
        return day.fed_kg, day.calculated_kg, day.deviation_kg

    def test_a_batch_fed_its_ration_and_then_moved_is_offered_nothing_more(self):
        days = Farm().feed(10).move('T1', 'T2', 10000).days()
        there, share = days[('T2', DAY)], days[('T2', DAY)].shares[0]
        self.assertEqual(figures(share), (10000, D(51), D(10), 0, 0))              # was 50 g, 0 kg fed, 10 kg left
        self.assertEqual((there.left_kg, there.next_meal_kg, there.fed_kg, there.calculated_kg), (0, None, 0, 0))
        self.assertEqual((share.elsewhere_kg, share.fed_meals, share.capped_end_g), (D(10), 4, D(51)))
        self.assertEqual(share.elsewhere_said, '10 kg eaten in T-01 before the move')
        # the unit it left was given its fish's ration: nothing over, nothing missing (it said "calculated none")
        self.assertEqual(self.unit(days[('T1', DAY)]), (D(10), D(10), 0))
        self.assertEqual((days[('T1', DAY)].shares, days[('T1', DAY)].left_kg), ([], None))

    def test_nine_tenths_of_a_batch_moved_after_the_meals_took_nine_tenths_of_them(self):
        """1,000 fish were left with the feed of 10,000: 9 kg "over the ration", and 9 kg more offered in T2. At a stand-in
        temperature, where all feed is growth, the 1,000 weighed 60 g."""
        for weather in (None, StandIn(D(13), 'default')):
            with self.subTest(weather=weather):
                days = Farm().feed(10).move('T1', 'T2', 9000).days(feeding_policy(weather=weather))
                self.assertEqual(figures(days[('T1', DAY)].shares[0]), (1000, D(51), D(1), 0, 0))
                self.assertEqual(figures(days[('T2', DAY)].shares[0]), (9000, D(51), D(9), 0, 0))
                self.assertEqual(self.unit(days[('T1', DAY)]), (D(10), D(10), 0))

    def test_a_batch_moved_in_the_morning_and_fed_afterwards_has_its_ration_and_no_more(self):
        """The ledger has no hour of a move: a ration given to the fish that stayed is theirs."""
        both = Farm().move('T1', 'T2', 5000).feed(5).feed(5, 'T2').days()
        self.assertEqual([figures(both[(unit, DAY)].shares[0]) for unit in ('T1', 'T2')], [(5000, D(51), D(5), 0, 0)] * 2)
        one = Farm().move('T1', 'T2', 5000).feed(5).days()
        self.assertEqual(figures(one[('T1', DAY)].shares[0]), (5000, D(51), D(5), 0, 0))
        self.assertEqual(figures(one[('T2', DAY)].shares[0]), (5000, D(50), 0, D(5), 0))
        self.assertEqual(one[('T2', DAY)].next_meal_kg, D('1.25'))

    def test_the_known_limit_half_a_ration_then_half_of_the_fish(self):
        """5 kg to 10,000 fish and half of them moved: 2.5 kg were eaten by each half, but the day may as well have gone the
        other way round, so the feed counts for those that stayed, up to their ration (docs/behaviour/08-feeding.md)."""
        days = Farm().feed(5, meals=2).move('T1', 'T2', 5000).days()
        self.assertEqual(figures(days[('T1', DAY)].shares[0]), (5000, D(51), D(5), D('0.05'), 0))
        self.assertEqual(figures(days[('T2', DAY)].shares[0]), (5000, D(50), 0, D(5), 0))

    def test_part_of_the_day_eaten_elsewhere_leaves_the_rest_of_it(self):
        moved = Farm().feed(5, meals=2).move('T1', 'T2', 10000)
        share = moved.days()[('T2', DAY)].shares[0]                    # half a day eaten: 50.5 g, half of 10.1 kg to come
        self.assertEqual((figures(share), share.next_meal_kg), ((10000, D('50.5'), D(5), D('5.05'), 0), D('2.525')))
        self.assertEqual((share.fed_meals, share.meals_left), (2, 2))
        share = moved.feed('5.05', 'T2', meals=2).days()[('T2', DAY)].shares[0]
        self.assertEqual((figures(share), share.fed_meals), ((10000, D('51.005'), D('10.05'), 0, 0), 4))
        self.assertEqual((share.elsewhere_kg, share.portions_kg), (D(5), D('5.05')))

    def test_a_harvest_after_the_meals_leaves_the_feed_of_the_fish_harvested_with_them(self):
        """11-G7: 1,000 fish of 100 g fed 1.5 kg (1.5 %, 5 % uneaten) at a stand-in temperature and 900 harvested: those left
        ate 0.15 kg, 101.425 g; they were credited with all of it, 114.25 g."""
        days = Farm(fish=1000, weight='100').feed('1.5').out('harvest', 900).days(
            feeding_policy(uneaten='5', sfr='1.50', weather=StandIn(D(13), 'default')))
        self.assertEqual(figures(days[('T1', DAY)].shares[0]), (100, D('101.425'), D('0.15'), 0, 0))
        self.assertEqual(self.unit(days[('T1', DAY)]), (D('1.5'), D('1.5'), 0))
        everything = Farm().feed(10).out('harvest', 10000).days()
        self.assertEqual(self.unit(everything[('T1', DAY)]), (D(10), D(10), 0))

    def test_a_unit_one_of_two_batches_left_was_given_the_ration_of_both(self):
        """FED-6: 20 kg to two batches of 500 kg, one moved out after: 20 calculated, not 10."""
        days = Farm().input('T1', 'B2', 10000, day=DAY - timedelta(days=1)).feed(20).move('T1', 'T2', 10000, 'B2').days()
        self.assertEqual(self.unit(days[('T1', DAY)]), (D(20), D(20), 0))
        self.assertEqual([figures(days[(unit, DAY)].shares[0]) for unit in ('T1', 'T2')], [(10000, D(51), D(10), 0, 0)] * 2)

    def test_feed_above_everybodys_ration_is_over_it_for_all_who_ate(self):
        days = Farm().feed(12).move('T1', 'T2', 5000).days()                       # 1 kg over for each half
        self.assertEqual([figures(days[(unit, DAY)].shares[0]) for unit in ('T1', 'T2')], [(5000, D(51), D(6), 0, D(1))] * 2)
        self.assertEqual(self.unit(days[('T1', DAY)]), (D(12), D(10), D(2)))

    def test_moved_on_and_moved_back(self):
        on = Farm().feed(10).move('T1', 'T2', 10000).move('T2', 'T3', 4000).days()
        self.assertEqual([figures(on[(unit, DAY)].shares[0]) for unit in ('T2', 'T3')],
                         [(6000, D(51), D(6), 0, 0), (4000, D(51), D(4), 0, 0)])
        back = Farm().feed(10).move('T1', 'T2', 10000).move('T2', 'T1', 10000).days()
        self.assertEqual(figures(back[('T1', DAY)].shares[0]), (10000, D(51), D(10), 0, 0))
        self.assertEqual(back[('T1', DAY)].shares[0].elsewhere, ())

    def test_dead_fish_are_gone_before_the_meals(self):
        days = Farm().feed(10).out('mortality', 5000).days()
        self.assertEqual(figures(days[('T1', DAY)].shares[0]), (5000, D(51), D(10), 0, D(5)))

    def test_without_a_table_where_they_ate_their_ration_here_says_how_much_of_their_day_it_was(self):
        days = Farm().feed(10).move('T1', 'T2', 10000).days(feeding_policy(without=('T1',)))
        share = days[('T2', DAY)].shares[0]
        # nothing says what 10 kg grew there: no growth, the estimate incomplete, and nothing more to give today
        self.assertEqual((figures(share), share.blind_days), ((10000, D(50), D(10), 0, 0), 1))
        self.assertIsNone(days[('T1', DAY)].calculated_kg)

    def test_nothing_depends_on_the_days_a_page_asks_for_and_no_kilo_is_lost(self):
        """Random farms: every kilo given is eaten once, and a page that asks one unit's day alone says what one that asks
        them all says, from every feeding or only those since its measured point (read._measured_from)."""
        for seed in range(25):
            rnd = random.Random(seed)
            farm, held = Farm(stocked=False), {}
            for batch in ('B1', 'B2'):
                held[('T1', batch)] = rnd.randrange(1000, 5000)
                farm.input('T1', batch, held[('T1', batch)], rnd.randrange(40, 90), DAY)
            span = [DAY + timedelta(days=n) for n in range(1, 5)]
            for day in span:
                for _ in range(rnd.randrange(4)):
                    (unit, batch), fish = rnd.choice(sorted(key for key in held.items() if key[1] > 20))
                    some = rnd.choice((fish, rnd.randrange(1, fish)))
                    if rnd.random() < 0.2:
                        farm.weigh(unit, rnd.randrange(40, 90), batch, day)
                        continue
                    to = rnd.choice([other for other in ALL if other != unit])
                    farm.move(unit, to, some, batch, day)
                    held[(unit, batch)] -= some
                    held[(to, batch)] = held.get((to, batch), 0) + some
                for unit in ALL:
                    for _ in range(rnd.randrange(3)):
                        farm.feed(rnd.randrange(1, 60), unit, rnd.choice((None, 1, 2)), day)
            orphans = {feeding.id for feeding in walk(farm.lines, farm.feeds).orphans}
            farm.feeds = [feeding for feeding in farm.feeds if feeding.id not in orphans]
            policy, asked = feeding_policy(without=('T3',) if seed % 5 == 0 else ()), [(unit, day) for day in span for unit in ALL]
            found = farm.days(policy, asked)
            for day in span:
                given = sum(feeding.amount_kg for feeding in farm.feeds if feeding.date == day)
                eaten = sum(share.fed_kg for unit in ALL if (unit, day) in found for share in found[(unit, day)].shares)
                self.assertAlmostEqual(given, eaten, places=12, msg=f'farm {seed}, {day}')
            for key in found:
                since = read._measured_from(farm.lines, [key])
                alone = farm.days(policy, [key], [feeding for feeding in farm.feeds if since is None or feeding.date >= since])
                for one, among in zip(alone[key].shares, found[key].shares):
                    for name in ('end_g', 'capped_end_g', 'fed_kg', 'left_kg', 'over_kg', 'fed_since_kg', 'blind_days'):
                        self.assertAlmostEqual(getattr(one, name), getattr(among, name), places=9, msg=f'farm {seed}, {key}, {name}')


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class FedThenMovedPagesTests(ProtocolTestCase):
    """10,000 salmon of 50 g in T-01, the same 2 % table on T-01 and T-02, both at 13 °C."""

    def setUp(self):
        super().setUp()
        table = self.make_protocol(bands=((0, None, None),), sfr=(('2.00', '2.00'),))
        for unit in (self.t1, self.t2):
            self.assign(table, unit=unit)
            self.water('13', unit=unit)

    def move(self, fish, batch=None):
        batch = batch or self.batch
        return stock_services.record_transfer(
            self.user, source=self.t1, batch=batch, day=self.today, legs=[(self.t2, fish)], reason='split', ack=True,
            size_mix_ack=True, handling_ack=check.assess('transport', self.t1, self.today, batch).fingerprint or None)

    def board(self, look='classic'):
        return self.client.get(reverse('farm:meal_board'), {'ui': look})

    def lines(self):
        """{unit code: (left, next meal, estimated weight)} on the board."""
        return {row['unit'].code: (row['lines'][0]['share'].left_kg, row['lines'][0]['share'].next_meal_kg,
                                   round(row['lines'][0]['share'].end_g, 3)) for row in self.board().context['rows']}

    def test_the_board_record_meal_and_records_after_the_move_and_after_its_correction(self):
        fed = self.record(kilos='10', days_ago=0, time=time(0, 0), meals=4)
        self.assertEqual(self.lines(), {'T-01': (0, None, D(51))})
        self.move(10000)
        self.assertEqual(self.lines(), {'T-02': (0, None, D(51))})                 # was 10 kg left, 2.5 the next meal, 50 g
        for look in ('classic', 'next'):
            self.assertContains(self.board(look), '10 kg eaten in T-01 before the move')
        dialog = self.client.get(reverse('farm:feeding_record', args=[self.t2.pk]), {'meal': 'next'}, headers={'X-Modal': '1'})
        self.assertIsNone(dialog.context['meal'])
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t2.pk, 'ui': 'classic'})
        self.assertContains(drawer, '10 kg eaten in T-01 before the move')
        days = self.client.get(reverse('farm:feeding_records'), {'view': 'days', 'batch': str(self.batch.pk)})
        self.assertEqual({row['unit'].code: (row['given_kg'], row['unit_day'].calculated_kg, row['unit_day'].deviation_kg)
                          for row in days.context['day_rows'] if row['day'] == self.today},
                         {'T-01': (D(10), D(10), 0), 'T-02': (0, 0, 0)})
        self.assertContains(days, '10 kg eaten in T-01 before the move')
        # the density, the capacity and the stock's questions read the same estimate
        self.assertEqual(round(read.estimated([self.t2.pk], [(self.t2.pk, self.today)]).days[(self.t2.pk, self.today)]
                               .shares[0].capped_end_g, 6), D(51))
        # the transfer was typed wrong: the fish, their day and their feed are back, then the feeding too
        moved = self.batch.movements.filter(kind='transfer_out').get().operation
        stock_services.void(self.user, moved, 'Test: the wrong unit')
        self.assertEqual(self.lines(), {'T-01': (0, None, D(51))})
        services.void_feeding(self.user, fed, 'Test: typed twice')
        self.assertEqual(self.lines(), {'T-01': (D(10), D('2.5'), D(50))})

    def test_the_sentence_in_the_three_languages(self):
        self.record(kilos='10', days_ago=0, time=time(0, 0), meals=4)
        self.move(9000)
        share = read.project([self.t2.pk], [(self.t2.pk, self.today)]).days[(self.t2.pk, self.today)].shares[0]
        self.assertEqual(share.elsewhere_said, '9 kg eaten in T-01 before the move')
        for language in ('nb', 'tr'):
            with translation.override(language), self.subTest(language=language):
                self.assertIn('T-01', share.elsewhere_said)
                self.assertNotIn('eaten', share.elsewhere_said)
