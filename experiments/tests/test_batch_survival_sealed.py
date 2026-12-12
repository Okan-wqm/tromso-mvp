"""7-G2 and confidentiality: a batch's survival since it was stocked counts the deaths of every unit the batch was in. Part
of the open batch is moved into X's third tank, a sealed cell, and five of those fish die there: a person outside X must
never be given a batch figure made with deaths they may not see (they could take the open tank's own figures from it and
learn the trial's mortality), so the batch's survival is not shown to them, with the reason; X's lead, who sees every
line of the batch, reads it: 1,000 stocked, 5 dead, 99.5 %. The stay's survival in the open tank is the open tank's own
history and is the same for both."""
import re
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from core.island_props import props_of
from farm.stock import services as stock_services
from farm.tests.test_production_plan import MANIFEST

from ..models import ReplicateUnit
from . import world
from .test_confidential import in_look

HIDDEN = 'part of the batch is in confidential work'
# What a stay's own figures say when some of its lines lie in a confidential cell the person may not read (REVIEW-1 M5).
STAY_HIDDEN = 'part of this stay is in confidential work'


class SealedBatchSurvivalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)                         # 100 of the open batch's fish moved into X's third tank
        stock_services.record_mortality(cls.boss, unit=cls.sealed_tanks[2], batch=cls.open_batch,
                                        day=cls.today - timedelta(days=1), count=5, cause='disease')

    def drawer(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('farm:production_units'), {'unit': self.open_tank.pk, 'ui': 'classic'})
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_an_outsider_is_never_given_a_batch_figure_made_with_hidden_deaths(self):
        html = self.drawer(self.staff)
        self.assertIn(HIDDEN, html)
        self.assertNotIn('99.5 %', html)
        self.assertIn('Survival here', html)                       # the open tank's own figure stays

    def test_the_trials_lead_reads_it(self):
        html = self.drawer(self.lead)
        self.assertIn('99.5 %', html)
        self.assertNotIn(HIDDEN, html)

    def test_every_surface_of_the_batch_figure_withholds_it_in_both_looks(self):
        """REVIEW-1 L6: the list's sub under the stay's figure (both looks), the monitoring card (both looks) and the
        batch plan read the same BatchShare.batch_survival; each says the reason, none the figure."""
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                listed = page(self, self.staff, 'farm:production_units', look)
                self.assertNotIn('batch 99.5 %', listed)
                card = monitoring_card(self, self.staff, self.open_tank, look)
                self.assertIn(HIDDEN, card)
                self.assertNotIn('99.5 %', card)
                lead = monitoring_card(self, self.lead, self.open_tank, look)
                self.assertIn('99.5 %', lead)
        with self.settings(ISLANDS_MANIFEST=MANIFEST):
            plan = page(self, self.staff, 'farm:batch_plan', 'next', batch=self.open_batch.pk)
        self.assertIn('Batch survival: not shown, part of the batch is in confidential work.',
                      props_of(plan, 'list-page')['lines'])


def page(test, user, route, look='', **query):
    client = in_look(Client(), look)
    client.force_login(user)
    response = client.get(reverse(route), query)
    test.assertEqual(response.status_code, 200)
    return response.content.decode()


def monitoring_card(test, user, unit, look='', beside=()):
    """The detailed monitoring card of `unit`, as `user` sees it in `look`, on a page of it and the units `beside`."""
    html = page(test, user, 'monitoring:monitor', look, mode='detailed', full='1',
                units=','.join(str(each.pk) for each in (unit, *beside)))
    found = re.search(rf'<article[^>]*card:{unit.pk}.*?</article>', html, re.S)
    if found is None:
        grid = html[html.find('monitor-grid'):][:3000]
        test.fail(f'no card of {unit.code} for {user.username}: keys {re.findall(r'data-key="([^"]+)"', html)}; '
                  f'grid {grid}')
    return found.group(0)


class PastCellStayTests(TestCase):
    """REVIEW-1 M5: X's third tank was in X's cell until yesterday, and its fish stayed after it. Today the tank is out
    of the cell, so everyone reads its stock: 100 fish came in (moved there two days ago, inside the cell), 95 are
    there. The stay's own figures, "Survival here" and the losses ("5 dead"), were made of every line of the stay as the
    system keeps them: the death inside the cell, which a person outside X may not read, gave the trial's mortality
    away beside a "Batch survival" carefully withheld. Now the stay's figures are withheld the same way, with the
    reason, from whoever may not read every line of the stay; the count of fish there now is the tank's stock, as for
    any tank out of a cell. X's lead reads them: 95.0 %, 5 dead."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)                         # 100 of the open batch's fish moved into X's third tank
        cls.tank = cls.sealed_tanks[2]
        stock_services.record_mortality(cls.boss, unit=cls.tank, batch=cls.open_batch,
                                        day=cls.today - timedelta(days=1), count=5, cause='disease')
        with sealing.system('a test: the third tank of X leaves the cell yesterday'):
            ended = ReplicateUnit.objects.filter(pk=cls.placements[2].pk).update(until_on=cls.today - timedelta(days=1))
        assert ended == 1, ended

    def test_an_outsider_is_never_given_the_stays_figures_made_with_hidden_deaths(self):
        drawer = page(self, self.staff, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn(STAY_HIDDEN, drawer)
        self.assertNotIn('95.0 %', drawer)
        self.assertNotIn('5 dead', drawer)
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                listed = page(self, self.staff, 'farm:production_units', look)
                self.assertIn(STAY_HIDDEN, listed)
                self.assertNotIn('95.0 %', listed)
                # (beside the open tank: asked alone, a tank all of whose lines are hidden from the person reads as
                # empty, as stock.read.stock_of finds a unit's batches through the lines they may read: a gap of its own)
                card = monitoring_card(self, self.staff, self.tank, look, beside=[self.open_tank])
                self.assertIn(STAY_HIDDEN, card)
                self.assertNotIn('95.0 %', card)
                self.assertNotIn('5 dead', card)

    def test_the_trials_lead_reads_them(self):
        drawer = page(self, self.lead, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn('95.0 %', drawer)
        self.assertIn('5 dead', drawer)
        self.assertNotIn(STAY_HIDDEN, drawer)
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                card = monitoring_card(self, self.lead, self.tank, look)
                self.assertIn('95.0 %', card)
                self.assertNotIn(STAY_HIDDEN, card)

    def test_the_stays_figure_is_its_readers_whenever_it_is_read(self):
        """Which lines the person reads is asked when a figure first needs it, as who the stock was read for: read later
        in another context (the system's), it is still withheld."""
        from farm.stock import read as stock_read
        with sealing.as_viewer(self.staff):
            stock = stock_read.stock_of([self.open_tank, self.tank])
        with sealing.system('a test: the figure read after the stock'):
            self.assertIsNone(stock[self.tank.pk].survival)
            self.assertFalse(stock[self.tank.pk].stay_seen)
