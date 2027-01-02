"""Ending an experiment (D-4, 12c-G1: a trial could only be closed in the database) and what a tank that leaves leaves behind
(D-5): the fish that stay in it and the records that are no longer the experiment's, said in the Release, Replace and End
dialogs before they are confirmed."""
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format

from core import sealing
from core.models import AuditLog
from core.testing import DialogPages, NoMidnightInside
from farm.models import ProtocolAssignment
from farm.models.site import zone_of
from farm.stock import services as stock_services
from farm.tests.helpers import may_record

from .. import read, services
from ..models import Experiment, ExperimentShare, ReplicateUnit
from . import world
from .test_amend import AmendTestCase
from .test_pages import person
from .test_start import StartTestCase


class EndTests(AmendTestCase):
    """A trial that has run some days and is booked for more."""

    def ends(self, last_day=None, reason='The fish are needed elsewhere'):
        return services.end(self.user, self.trial, last_day or self.today, reason, self.version())

    def test_every_tank_leaves_with_its_diet_and_the_experiment_is_closed_for_good(self):
        self.release(self.tanks[1], self.day(1), 'The pump failed')
        ended = self.ends()
        self.assertEqual((ended.status, ended.updated_by), ('closed', self.user))
        self.assertEqual({row.unit.code: (row.until_on, row.left_reason) for row in ReplicateUnit.objects.filter(
            replicate__group__experiment=self.trial).select_related('unit')}, {
                'T-01': (self.today, 'The fish are needed elsewhere'), 'T-02': (self.day(1), 'The pump failed'),
                'T-03': (self.today, 'The fish are needed elsewhere'), 'T-04': (self.today, 'The fish are needed elsewhere')})
        self.assertEqual(set(ProtocolAssignment.objects.filter(notes__startswith=self.trial.code).exclude(
            unit=self.tanks[1]).values_list('valid_until', flat=True)), {self.today})
        entry = AuditLog.objects.filter(entity_id=str(self.trial.pk), changes__has_key='Reason it ended').get()
        self.assertEqual(entry.changes['Reason it ended'], [None, 'The fish are needed elsewhere'])
        self.assertEqual(entry.changes['Status'], [{'msgid': 'Running'}, {'msgid': 'Closed', 'context': 'experiment status'}])
        self.assertIn(f'Control R1: T-01 ({self.first.isoformat()} to {self.today.isoformat()})', entry.changes['Places'][1])
        self.assertEqual(self.refused(self.ends), ['The experiment is not running: only a running experiment is ended.'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Experiment.objects.filter(pk=self.trial.pk).update(status='running')

    def test_its_figures_stay_as_they_were_read_to_the_last_day(self):
        """A running trial's conversion is read to the latest weighing, an ended one's to the weighing of the last day, as the
        dialog says ("weigh the fish of every tank on it"): with it the figures stay, without it none is shown and the
        overview says which tank was not weighed (test_a_figure_without_the_last_weighing_is_said_and_comes_back)."""
        self.weigh_all()

        def figures():
            return [(row.conversion.feed_kg, row.conversion.gain_kg, row.survival) for row in
                    read.overview(Experiment.objects.get(pk=self.trial.pk), self.today)]
        before = figures()
        self.assertEqual([feed for feed, _gain, _survival in before], [26, 26, 26, 26])
        self.ends()
        self.assertEqual(figures(), before)

    def weigh_all(self):
        for tank, batch in zip(self.tanks[:4], self.batches):
            stock_services.record_weighing(self.user, unit=tank, batch=batch, day=self.today, avg_weight_g=Decimal(80))

    def test_a_figure_without_the_last_weighing_is_said_and_comes_back(self):
        self.ends()
        rows = read.overview(Experiment.objects.get(pk=self.trial.pk), self.today)
        self.assertEqual([(row.gain_kg, row.conversion.windows) for row in rows], [(None, [])] * 4)
        for row, code in zip(rows, ('T-01', 'T-02', 'T-03', 'T-04')):
            self.assertIn(f"{code} has no weighing on {date_format(self.today, 'DATE_FORMAT')}, its last day", row.unmeasured)
        self.client.force_login(self.user)
        for look in ('classic', 'next'):                       # on the page, not in a title a phone never shows
            self.assertContains(self.client.get(reverse('experiments:experiment_detail', args=[self.trial.pk]), {'ui': look}),
                                f'notice-cell">{rows[0].unmeasured}')
        self.weigh_all()                                       # recorded after the end, dated the last day
        rows = read.overview(Experiment.objects.get(pk=self.trial.pk), self.today)
        self.assertEqual([row.conversion.feed_kg for row in rows], [26, 26, 26, 26])

    def test_the_last_day_is_today_or_yesterday_and_the_reason_is_asked(self):
        for day, reason, said in (
                (self.day(2), 'x', 'The last day is today or yesterday'), (self.today + timedelta(days=1), 'x',
                                                                        'The last day is today or yesterday'),
                (self.today, ' ', 'Say why: an experiment ended before its last day')):
            with self.subTest(day=day, reason=reason), translation.override('en'):
                [found] = self.refused(self.ends, day, reason)
                self.assertIn(said, found)
        self.assertEqual(Experiment.objects.get(pk=self.trial.pk).status, 'running')
        self.assertEqual(self.placed(self.tanks[0]).until_on, self.end)

    def test_a_tank_that_came_in_today_stays_today_and_a_stale_form_is_refused(self):
        self.replace(self.tanks[0], self.tanks[4])
        [found] = self.refused(self.ends, self.day(1))
        self.assertEqual(found, 'T-05 came into the experiment today: today is its last day at the earliest.')
        with self.assertRaises(Exception):
            services.end(self.user, self.trial, self.today, 'x', self.version() - 1)
        self.ends()
        self.assertEqual(self.placed(self.tanks[4]).until_on, self.today)


class EndedByItsDaysTests(AmendTestCase):
    def test_no_day_and_no_reason_are_asked_once_every_tank_has_had_its_last_day(self):
        for tank in self.tanks[:4]:
            self.release(tank, self.day(1), 'Harvested')
        url = reverse('experiments:experiment_end', args=[self.trial.pk])
        page = self.client.get(url)
        self.assertEqual(list(page.context['form'].fields), ['version', 'reason'])
        self.assertContains(page, 'The days of its tanks have run out.')
        self.assertEqual(self.client.post(url, {'version': self.version(), 'reason': ''}).status_code, 302)
        self.assertEqual(Experiment.objects.get(pk=self.trial.pk).status, 'closed')
        entry = AuditLog.objects.filter(entity_id=str(self.trial.pk)).latest('created_at')
        self.assertEqual(list(entry.changes), ['Status'])


class EndedAheadTests(StartTestCase):
    """Started ahead of its day 0 and given up before it."""

    days_ago = -6

    def stock(self, unit=None, days_ago=10, **fields):
        return super().stock(unit, days_ago=max(days_ago, 0), **fields)

    def test_its_placements_are_taken_back_and_its_tanks_are_free(self):
        may_record(self.user)
        self.start()
        self.trial.refresh_from_db()
        services.end(self.user, self.trial, self.today, 'No permit', self.trial.version)
        self.assertEqual(Experiment.objects.get(pk=self.trial.pk).status, 'closed')
        self.assertFalse(ReplicateUnit.objects.exists())
        self.assertEqual(ReplicateUnit.all_objects.filter(left_reason='No permit', is_deleted=True).count(), 4)
        self.assertFalse(ProtocolAssignment.objects.filter(notes__startswith=self.trial.code).exists())


class EndPageTests(DialogPages, AmendTestCase):
    def test_the_button_is_for_the_team_of_a_running_one_and_the_dialog_ends_it(self):
        url = reverse('experiments:experiment_end', args=[self.trial.pk])
        detail = reverse('experiments:experiment_detail', args=[self.trial.pk])
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(detail, {'ui': look}), url)
        page = self.client.get(url)
        self.assertContains(page, '4 tanks are still booked after today')
        self.assertContains(page, 'Fish that stay in the tank')
        self.assertContains(page, f'T-01: 980 fish of {self.batches[0].code}')
        self.assertEqual(self.client.get(url + '?ui=next').status_code, 200)
        client = Client()
        client.force_login(person('reader', 'view_experiment'))
        self.assertNotContains(client.get(detail), url)
        # Edit in their role and a share of a confidential one: not its team (EXP-12)
        Experiment.objects.filter(pk=self.trial.pk).update(audience='sealed')
        grantee = person('grantee', 'view_experiment', 'change_experiment')
        ExperimentShare.objects.create(experiment=self.trial, user=grantee, part='results', reason='The partner reads it',
                                       valid_until=timezone.now() + timedelta(days=5))
        client.force_login(grantee)
        self.assertNotContains(client.get(detail), url)
        self.assertEqual(client.get(url).status_code, 403)
        Experiment.objects.filter(pk=self.trial.pk).update(audience='open')
        response = self.client.post(url, {'version': self.version(), 'last_day': self.today.isoformat(), 'reason': 'Done'})
        self.assertRedirects(response, detail)
        self.assertNotContains(self.client.get(detail), url)
        self.assertContains(self.client.get(url), 'only a running experiment is ended')
        self.assertEqual(self.client.post(url, {'version': self.version(), 'last_day': self.today.isoformat(),
                                                'reason': 'Again'}).status_code, 422)


class LeavingTests(NoMidnightInside, TestCase):
    """What the dialogs say of a confidential trial's tank before it leaves (D-5)."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)

    def dialog(self, route, *args, look='classic'):
        client = Client()
        client.force_login(self.lead)
        with translation.override('en'):
            response = client.get(reverse(f'experiments:{route}', args=[self.experiment.pk, *args]), {'ui': look})
        self.assertEqual(response.status_code, 200)
        return response

    def test_release_says_the_fish_that_stay_and_what_is_dated_today_or_later(self):
        for look in ('classic', 'next'):
            for route in ('experiment_release', 'experiment_replace'):
                with self.subTest(look=look, route=route):
                    page = self.dialog(route, self.placements[0].pk, look=look)
                    text = world.page_text(page)
                    self.assertIn(f'XQZ-1: 500 fish of {self.sealed_batch.code}', text)
                    self.assertIn('everyone who may read the tank reads these fish', text)
                    self.assertIn('Tasks: 1 (XQZ weigh the trial tank)', text)                       # due today
                    sampled = sealing.day_on(self.sample.measured_at, zone_of(self.site)) == self.today
                    self.assertEqual('Water samples: 1' in text, sampled)                     # three hours ago
                    self.assertNotIn('Feeding records:', text)                                        # yesterday's stays sealed
                    self.assertNotIn('XQZ backwash the trial loop', text)               # the loop stays, with its other tank

    def test_the_loops_records_are_said_with_its_last_tank(self):
        with world.as_person(self.lead):
            services.release_unit(self.lead, self.placements[1], self.today - timedelta(days=1), 'XQZ', self.experiment.version)
        text = world.page_text(self.dialog('experiment_release', self.placements[0].pk))
        self.assertIn('Tasks: 2', text)
        self.assertIn('XQZ backwash the trial loop', text)

    def test_ending_says_them_of_every_tank(self):
        text = world.page_text(self.dialog('experiment_end'))
        for code, fish, batch in (('XQZ-1', 500, self.sealed_batch), ('XQZ-2', 377, self.second_batch)):
            self.assertIn(f'{code}: {fish} fish of {batch.code}', text)
        self.assertIn('XQZ backwash the trial loop', text)

    def test_an_open_experiment_opens_nothing(self):
        with world.as_person(self.lead):
            services.set_audience(self.lead, self.experiment, 'open')
        text = world.page_text(self.dialog('experiment_end'))
        self.assertIn(f'XQZ-1: 500 fish of {self.sealed_batch.code}', text)
        self.assertNotIn('confidential work', text)
        self.assertNotIn('Dated today or later', text)
