"""7-G2 (behaviour catalogue, chapter 7): the survival shown was the stay's, the fish since they came into the unit, never
the batch's, so after a split the tank the fish were moved into read 100 % while the batch had lost 2 % before the move.
Now both are shown, each named: "Survival here" (the stay's, as before) and "Batch survival" (the batch since it was
stocked, in every unit; since the takeover for fish taken over by an opening balance, whose earlier deaths are not
known). Both count deaths only (owner decision Q2). A person who may not see every line of the batch (part of it is in
confidential work) is never given a batch figure made with lines hidden from them.

The walk's numbers (chapter 7): 1,000 salmon of 50 g stocked into T-01; 20 die; 300 are moved into T-02. T-02's stay:
300 in, none dead, 100.0 %; the batch: 20 of 1,000 dead, 98.0 %; T-01's stay: 20 of 1,000, 98.0 %."""
from decimal import Decimal

from django.urls import reverse

from core.island_props import props_of

from ..stock import read, services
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
        self.assertInHTML('<dt><abbr title="Of the fish of the batch since it was stocked, in every unit: dead fish only">'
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
