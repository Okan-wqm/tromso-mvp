"""7-G2 and confidentiality: a batch's survival since it was stocked counts the deaths of every unit the batch was in. Part
of the open batch is moved into X's third tank, a sealed cell, and five of those fish die there: a person outside X must
never be given a batch figure made with deaths they may not see (they could take the open tank's own figures from it and
learn the trial's mortality), so the batch's survival is not shown to them, with the reason; X's lead, who sees every
line of the batch, reads it: 1,000 stocked, 5 dead, 99.5 %. The stay's survival in the open tank is the open tank's own
history and is the same for both."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from farm.stock import services as stock_services

from . import world

HIDDEN = 'part of the batch is in confidential work'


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
