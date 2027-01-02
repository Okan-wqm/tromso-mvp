"""The Sharing page: what a refusal of the service says on it, the days of a share on the site's clock, and what the lead is
told before a share ends."""
import html
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format

from core import platform, sealing as core_sealing
from core.models import AuditLog, PlatformSettings
from core.testing import CLOCK, database_now
from farm.models import Site
from farm.models.site import zone_of
from farm.tests.helpers import role

from .. import read, sealing, services, words
from ..models import Experiment, ExperimentShare, Member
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


class SharesEndingTests(StartTestCase):
    """E5: the lead hears of a share's end some days ahead, on the experiment's page and on the list, and nobody else does."""

    SAID = re.compile('Shares that end soon|Shares end soon by themselves')      # a plate's head; the list's notice

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Researcher', *RESEARCHER))
        self.reader = person('reader', 'view_experiment', first_name='Kari', last_name='Nord')
        self.pages = [f'{reverse(name, args=args)}?ui={look}' for look in ('classic', 'next') for name, args in (
            ('experiments:experiment_detail', [self.trial.pk]), ('experiments:experiment_list', []))]

    def share(self, days, part='water', **to):
        return services.share(self.user, self.trial, None if to else self.reader, [part], database_now() + timedelta(days=days),
                              'Audit', **to)[0]

    def said(self, client=None):
        with translation.override('en'):
            return [bool(self.SAID.search((client or self.client).get(url).content.decode())) for url in self.pages]

    def test_the_lead_reads_who_reads_what_until_when_on_both_pages_in_both_looks(self):
        share = self.share(6)
        self.assertEqual(self.said(), [True] * 4)
        with translation.override('en'):
            day = date_format(core_sealing.day_on(share.valid_until, zone_of(self.trial.site)), 'DATE_FORMAT')
            for url in self.pages:
                page = html.unescape(self.client.get(url).content.decode())
                self.assertIn(f'Kari Nord: Water until {day}', page)
                self.assertIn(f'Sharing of {self.trial.code}', page)
                self.assertIn(reverse('experiments:experiment_sharing', args=[self.trial.pk]), page)

    def test_the_days_are_the_platform_owners_a_week_until_set(self):
        self.assertEqual(platform.share_ending_days(), 7)
        self.share(9)
        self.assertEqual(self.said(), [False] * 4)
        PlatformSettings.objects.update(share_ending_days=10)
        self.assertEqual(self.said(), [True] * 4)

    def test_a_share_renewed_revoked_or_ended_is_said_no_more(self):
        share = self.share(3)
        self.assertEqual(read.shares_ending(self.user), [share])
        self.share(60)                                                                  # renewed: the old one is revoked
        self.assertEqual(read.shares_ending(self.user), [])
        share = self.share(3)
        services.revoke(self.user, share)
        self.assertEqual(read.shares_ending(self.user), [])
        ExperimentShare.objects.create(experiment=self.trial, user=self.reader, part='data', reason='Audit',
                                       valid_from=database_now() - timedelta(days=9),
                                       valid_until=database_now() - timedelta(minutes=1))
        self.assertEqual(read.shares_ending(self.user), [])

    def test_nobody_but_the_lead_is_told(self):
        self.share(3)
        mate = person('mate', *RESEARCHER)
        Member.objects.create(experiment=self.trial, user=mate, role=Member.Role.RESEARCHER)
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        for user in (mate, self.reader, admin):
            with self.subTest(user=user.username):
                client = Client()
                client.force_login(user)
                self.assertEqual(self.said(client), [False] * 4)

    def test_a_share_of_a_role_names_the_role(self):
        self.share(3, group=role('Vets of the farm', 'view_experiment'))
        self.assertEqual([word.split(':')[0] for each in words.shares_ending(read.shares_ending(self.user))
                          for word in each['lines']], ['Vets of the farm'])
