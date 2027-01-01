"""7-G2 (behaviour catalogue, chapter 7): the survival shown was the stay's, the fish since they came into the unit, never
the batch's, so after a split the tank the fish were moved into read 100 % while the batch had lost 2 % before the move.
Now both are shown, each named: "Survival here" (the stay's, as before) and "Batch survival" (the batch since it was
stocked, in every unit; since the takeover for fish taken over by an opening balance, whose earlier deaths are not
known). Both count deaths only (owner decision Q2). A person who may not see every line of the batch (part of it is in
confidential work) is never given a batch figure made with lines hidden from them.

The walk's numbers (chapter 7): 1,000 salmon of 50 g stocked into T-01; 20 die; 300 are moved into T-02. T-02's stay:
300 in, none dead, 100.0 %; the batch: 20 of 1,000 dead, 98.0 %; T-01's stay: 20 of 1,000, 98.0 %."""
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from random import Random

from django.test import SimpleTestCase
from django.urls import reverse

from core.island_props import props_of

from ..stock import read, services
from ..stock.survival import Samples, survival
from .test_opening_balance import OpeningBalanceTestCase
from .test_production_plan import MANIFEST
from .test_stock import StockTestCase

D = Decimal


class BatchSurvivalTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.t1, count=1000, weight='50', days_ago=10)
        self.mortality(self.batch, 20, days_ago=8)
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(6), legs=[(self.t2, 300)],
                                 reason='split')

    def test_the_stay_and_the_batch_each_have_their_survival(self):
        here = read.stock_of([self.t2])[self.t2.pk].shares[0]
        self.assertEqual(here.survival, 100)
        self.assertEqual(here.batch_survival, 98)
        self.assertEqual((here.batch_life.stocked, here.batch_life.deaths, here.batch_life.since, here.batch_life.opening),
                         (1000, 20, self.day(10), False))
        source = read.stock_of([self.t1])[self.t1.pk].shares[0]
        self.assertEqual((source.survival, source.batch_survival), (98, 98))
        # culled fish are no deaths (Q2), in the stay as in the batch
        services.record_cull(self.user, unit=self.t2, batch=self.batch, day=self.day(2), count=5, reason='deformed')
        here = read.stock_of([self.t2])[self.t2.pk].shares[0]
        self.assertEqual((here.survival, here.batch_survival), (100, 98))

    def test_the_drawer_names_each_and_the_list_gives_the_batchs_beside_the_stays(self):
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t2.pk, 'ui': 'classic'})
        html = drawer.content.decode()
        self.assertIn('Survival here', html)
        self.assertIn('Batch survival', html)
        row = next(row for row in drawer.context['rows'] if row['unit'] == self.t2)
        self.assertEqual(row['stock'].survival, 100)
        self.assertInHTML('<dt><abbr title="Of the fish of the batch since it was stocked, in every unit: dead fish only. '
                          'Fish taken as samples are left out: they are not counted as deaths">'
                          'Batch survival</abbr></dt>', html)
        self.assertIn('<dd>98.0 %</dd>', html)
        self.assertIn('batch 98.0 %', html)                                  # the list's row, under the stay's figure

    def test_the_batch_plan_says_the_batchs_survival(self):
        from .helpers import role
        self.user.groups.add(role('Planner', 'view_productionplan'))
        with self.settings(ISLANDS_MANIFEST=MANIFEST):
            page = self.client.get(reverse('farm:batch_plan'), {'batch': self.batch.pk, 'ui': 'next'})
        self.assertIn(f'Batch survival since its stocking on {services.shown_date(self.day(10))}: 98.0 %',
                      props_of(page.content.decode(), 'list-page')['lines'])

    def test_the_new_look_list_says_the_same(self):
        with self.settings(ISLANDS_MANIFEST=MANIFEST):
            page = self.client.get(reverse('farm:production_units'), {'ui': 'next'})
        props = props_of(page.content.decode(), 'list-page')
        column = next(column for column in props['table']['columns'] if column['key'] == 'survival')
        self.assertEqual(column['label'], 'Survival here')
        row = next(row for row in props['table']['rows'] if row['cells']['unit']['text'] == 'T-02')
        self.assertEqual((row['cells']['survival']['text'], row['cells']['survival']['sub']),
                         ('100.0 %', ['batch 98.0 %']))


class OpeningBalanceSurvivalTests(OpeningBalanceTestCase):
    def test_fish_taken_over_count_from_the_takeover(self):
        # 500 fish taken over two days ago (stocked 400 days ago, their deaths before the takeover unknown); 5 die
        self.open(lines=[(self.t1, 500, D(80))])
        self.mortality(self.batch(), 5, days_ago=1)
        share = read.stock_of([self.t1])[self.t1.pk].shares[0]
        self.assertEqual(share.batch_survival, 99)
        self.assertEqual((share.batch_life.opening, share.batch_life.since), (True, self.day(2)))
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(drawer, f'since the takeover on {services.shown_date(self.day(2))}')


def percent(top, bottom):
    return D(100 * top) / D(bottom)


class SampledFishSurvivalTests(StockTestCase):
    """Fish taken as samples are no deaths and leave the fish there (farm/stock/survival.py): every figure counted by
    hand, "Survival here" of the unit and of the batch in it, and "Batch survival". 100 salmon in T-01 15 days ago."""
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.t1, count=100, weight='50', days_ago=15)

    def cull(self, count, days_ago, reason='sampling', unit=None, batch=None):
        return services.record_cull(self.user, unit=unit or self.t1, batch=batch or self.batch, day=self.day(days_ago),
                                    count=count, reason=reason)

    def survivals(self, unit=None):
        stock = read.stock_of([unit or self.t1])[(unit or self.t1).pk]
        [share] = stock.shares
        return stock.survival, share.survival, share.batch_survival

    def test_a_death_is_one_among_the_fish_left(self):
        taken = self.cull(10, 10)
        self.assertEqual(self.survivals(), (100, 100, 100))
        self.mortality(self.batch, 9, days_ago=5)
        self.assertEqual(self.survivals(), (90, 90, 90))                        # 81 of 90; 91 was read, of 100
        stock = read.stock_of([self.t1])[self.t1.pk]
        self.assertEqual((stock.count, stock.fish_in, stock.deaths, stock.culls, stock.losses), (81, 100, 9, 10, 19))
        services.void(self.user, taken, 'Not taken')
        self.assertEqual(self.survivals(), (91, 91, 91))

    def test_fish_culled_for_another_reason_are_counted_as_before(self):
        for reason in ('small_size', 'deformed', 'sick'):
            with self.subTest(reason=reason):
                taken = self.cull(10, 10, reason)
                dead = self.mortality(self.batch, 9, days_ago=5)
                self.assertEqual(self.survivals(), (91, 91, 91))
                services.void(self.user, dead, 'Again')
                services.void(self.user, taken, 'Again')

    def test_a_sample_after_deaths_moves_nothing(self):
        self.mortality(self.batch, 9, days_ago=10)
        self.cull(10, 8)
        self.assertEqual(self.survivals(), (91, 91, 91))
        self.mortality(self.batch, 9, days_ago=5)                               # of the 81 left
        for said in self.survivals():
            self.assertAlmostEqual(said, percent(91 * 72, 100 * 81), 20)

    def test_on_the_day_they_are_taken_they_are_among_the_fish_there(self):
        self.cull(10, 10)
        self.mortality(self.batch, 5, days_ago=10)                              # 5 of 100
        self.assertEqual(self.survivals(), (95, 95, 95))
        self.mortality(self.batch, 17, days_ago=5)                              # 17 of the 85 left
        self.assertEqual(self.survivals(), (76, 76, 76))

    def test_a_recount_after_the_sample_corrects_the_fish_left(self):
        self.cull(10, 10)
        services.record_count_correction(self.user, unit=self.t1, batch=self.batch, day=self.day(8), count_delta=-10,
                                         reason='Counted again')
        self.mortality(self.batch, 8, days_ago=5)                               # of 80
        self.assertEqual(self.survivals(), (90, 90, 90))

    def test_a_unit_whose_every_fish_was_taken_starts_again(self):
        """40 of the 100 go to T-02; the 60 left in T-01 are all taken; 4 of the 40 die: 90 % there, and of the batch.
        9 of the 36 come back to T-01 and 3 of them die: 67 % there, and of the batch 33 of the 40 never taken live."""
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(12), legs=[(self.t2, 40)],
                                 reason='split')
        self.cull(60, 10)
        self.mortality(self.batch, 4, days_ago=8, unit=self.t2)
        self.assertEqual(self.survivals(self.t2), (90, 90, 90))
        services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.day(6), legs=[(self.t1, 9)],
                                 reason='split')
        self.mortality(self.batch, 3, days_ago=5)
        here, share, batch = self.survivals()
        self.assertAlmostEqual(here, percent(6, 9), 20)
        self.assertEqual((share, batch), (here, D('82.5')))

    def test_a_sample_of_one_batch_leaves_the_units_figure_of_two(self):
        other = self.stock(self.t1, count=300, weight='50', days_ago=14)
        self.mortality(other, 30, days_ago=12)                                  # 30 of the unit's 400
        for step in (lambda: None, lambda: self.cull(50, 10), lambda: self.cull(100, 8, batch=other)):
            step()
            self.assertEqual(read.stock_of([self.t1])[self.t1.pk].survival, D('92.5'))


class SamplesTests(SimpleTestCase):
    def test_it_is_the_product_of_the_days(self):
        """Days of deaths and samples drawn at random: of the fish there on a day the share that lived it, day after day."""
        draw = Random(20261231)
        for _run in range(300):
            stocked = there = draw.randint(1, 60)
            samples, deaths, lived = Samples(), 0, Fraction(1)
            for day in (date(2026, 1, 1) + timedelta(days=n) for n in range(draw.randint(1, 12))):
                dead = draw.randint(0, there) if draw.random() < 0.5 else 0
                taken = draw.randint(0, there - dead) if draw.random() < 0.5 else 0
                samples.until(day, stocked, deaths)
                for _what in range(2):                                          # in two entries of the day
                    if taken:
                        samples.take(day, taken - taken // 2 if _what else taken // 2)
                deaths += dead
                if there:
                    lived *= Fraction(there - dead, there)
                there -= dead + taken
            self.assertAlmostEqual(survival(stocked, deaths, samples), percent(lived.numerator, lived.denominator), 15)
