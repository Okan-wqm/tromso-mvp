"""A team place's and a share's window are judged on one clock, the database's (experiments.sealing.live): its start
is written by the database (ExperimentShare.valid_from, db_default=Now()) and the seal's statement asks it with Now().
The Python viewer (experiments.sealing.load) read the same windows on the code's clock, so whenever the two clocks
disagreed a share given a moment ago was "not yet valid" and its raw data refused (403; the company midnight check of
run 47710881272, its clock held just after a midnight the database had passed minutes before), and the sharing page
said Live or Ended by the code's clock. Here the code's clock is held deterministically on the other side of the
database's midnight: before it (the share's and the member's window began after the code's "now") and a day after it
(a share that ends within the hour is still live)."""
from datetime import datetime, time, timedelta
from unittest import mock

from django.test import Client, TestCase
from django.urls import reverse

from core.dates import company_zone
from core.testing import CLOCK, database_now

from .. import sealing as experiment_sealing
from ..models import ExperimentShare, Member
from . import world


def before_the_databases_midnight():
    """A second before the midnight that began the database's day on the company's clock: always behind the database's
    now, a day earlier on the calendar."""
    zone = company_zone()
    midnight = datetime.combine(database_now().astimezone(zone).date(), time.min, tzinfo=zone)
    return midnight - timedelta(seconds=1)


class OneClockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def download(self, user):
        client = Client()
        client.force_login(user)
        return client.get(reverse('experiments:experiment_raw_data', args=[self.experiment.pk]))

    def test_a_share_given_a_moment_ago_is_live_while_the_codes_clock_is_before_the_databases_midnight(self):
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='data', reason='Analysis',
                                       valid_until=database_now() + timedelta(days=5))
        with mock.patch(CLOCK, return_value=before_the_databases_midnight()):
            self.assertEqual(self.download(self.researcher).status_code, 200)
            self.assertIn(self.experiment.pk, experiment_sealing.load(self.researcher).granted['data'])

    def test_a_team_place_begun_a_moment_ago_counts_while_the_codes_clock_is_before_it(self):
        Member.objects.create(experiment=self.experiment, user=self.researcher, role=Member.Role.RESEARCHER,
                              valid_from=database_now() - timedelta(minutes=1))
        with mock.patch(CLOCK, return_value=before_the_databases_midnight()):
            self.assertIn(self.experiment.pk, experiment_sealing.load(self.researcher).team)

    def test_the_sharing_page_says_live_by_the_databases_clock(self):
        # the code's clock a day ahead of the database's (the midnight check's held clock): a share that ends within
        # the hour on the database's clock is live, and may be revoked
        share = ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='data',
                                               reason='Analysis', valid_until=database_now() + timedelta(hours=1))
        client = Client()
        client.force_login(self.lead)
        with mock.patch(CLOCK, return_value=database_now() + timedelta(days=1)):
            page = client.get(reverse('experiments:experiment_sharing', args=[self.experiment.pk]), {'ui': 'classic'})
        self.assertContains(page, 'Live')
        self.assertNotContains(page, 'Ended')
        self.assertContains(page, reverse('experiments:experiment_revoke', args=[self.experiment.pk, share.pk]))
