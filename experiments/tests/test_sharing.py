"""The Sharing page: what a refusal of the service says on it, and the days of a share on the site's clock."""
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format

from core.models import AuditLog
from core.testing import CLOCK, database_now
from farm.models import Site
from farm.tests.helpers import role

from .. import sealing, services
from ..models import Experiment, ExperimentShare
from .test_pages import RESEARCHER, person
from .test_start import StartTestCase


class SealingAStartedOneTests(StartTestCase):
    """EXP-4: sealing a started open experiment whose day 0 has passed is for a person who holds Oversee
    (services._may_seal_past). A lead without it met a server error, not the reason."""

    days_ago = 5

    def test_the_reason_is_said_on_the_form_and_nothing_changes(self):
        self.user.groups.add(role('Researcher', *RESEARCHER))
        self.start()
        url = reverse('experiments:experiment_sharing', args=[self.trial.pk])
        for look in ('classic', 'next'):
            for audience in ('sealed', 'private'):
                with self.subTest(look=look, audience=audience), translation.override('en'):
                    response = self.client.post(f'{url}?ui={look}', {'audience': audience})
                    self.assertContains(response, 'Day 0 has passed', status_code=422)
                    self.assertContains(response, 'a person who holds Oversee does it', status_code=422)
        self.assertEqual(Experiment.objects.get(pk=self.trial.pk).audience, 'open')


class ShareDaysTests(StartTestCase):
    """EXP-14: "at most two years" refused the same date two years on (the share ends with the end of that day), and on a site
    west of UTC the log named another last day for the revoke than for the share."""

    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.trial.site_id).update(timezone='America/Halifax')
        self.trial = Experiment.objects.get(pk=self.trial.pk)
        self.user.groups.add(role('Researcher', *RESEARCHER))
        self.reader = person('reader', 'view_experiment')
        self.url = reverse('experiments:experiment_sharing', args=[self.trial.pk])
        # A share begins on the database's clock and its last day is counted on the code's: one clock on a server, two here when
        # the class's was moved past a midnight (NoMidnightInside), and hours apart they make two years too long.
        clock = mock.patch(CLOCK, return_value=database_now())
        clock.start()
        self.addCleanup(clock.stop)

    def share(self, until):
        with translation.override('en'):
            return self.client.post(self.url, {'person': self.reader.pk, 'parts': ['water'], 'until': until.isoformat(),
                                               'reason': 'Audit'})

    def test_two_whole_years_are_taken_and_a_day_more_is_not(self):
        last = services._two_years_on(sealing.today(self.trial.site))
        response = self.share(last + timedelta(days=1))
        with translation.override('en'):
            day = date_format(last, 'DATE_FORMAT')
        self.assertContains(response, f'A share lasts at most two years: {day} is the last day it can have today.',
                            status_code=422)
        self.assertFalse(ExperimentShare.objects.exists())
        self.assertRedirects(self.share(last), self.url)
        self.assertEqual(ExperimentShare.objects.count(), 1)

    def test_a_29_february_ends_on_the_28th(self):
        from datetime import date
        self.assertEqual(services._two_years_on(date(2028, 2, 29)), date(2030, 2, 28))
        self.assertEqual(services._two_years_on(date(2027, 3, 1)) - date(2027, 3, 1),
                         timedelta(days=731))                                               # the longest: the constraint's days

    def test_the_log_names_one_last_day_for_the_share_and_its_revoke(self):
        until = sealing.today(self.trial.site) + timedelta(days=9)
        self.share(until)
        services.revoke(self.user, ExperimentShare.objects.get())
        said = [entry.changes['Shares'] for entry in AuditLog.objects.filter(
            entity_id=str(self.trial.pk), changes__has_key='Shares').order_by('created_at')]
        text = f'reader: water until {until.isoformat()} (Audit)'
        self.assertEqual(said, [[None, text], [text, None]])
