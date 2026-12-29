"""Was a course given as planned (the owner's suggestions, A8; farm.health.read.last_day_open): the last day may be planned four
weeks ahead, and nothing asked on that day, so a course stopped early kept the planned day. From its last day on it is asked, on
Treatments and with every reader of `last_days_open`, until somebody says; the withdrawal counts from the planned day meanwhile."""
import re
from datetime import timedelta
from html import unescape

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog

from .. import withdrawal_gate
from ..health import read, services
from ..models import Treatment
from .helpers import role
from .test_health import HealthTestCase


def shown(response):
    return re.sub(r'\\u([0-9a-f]{4})', lambda found: chr(int(found[1], 16)), unescape(response.content.decode()))


class LastDayCase(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.salmosan = self.medicine(days=7)

    @withdrawal_gate.opened('test fixture: a course recorded some days ago')
    def planned(self, first=5, last=0, recorded=5, medicine=None):
        """A course recorded `recorded` days ago, from `first` to `last` days back (planned ahead when that is later)."""
        treatment = self.treat(medicine or self.salmosan, first, last)
        Treatment.objects.filter(pk=treatment.pk).update(created_at=timezone.now() - timedelta(days=recorded))
        treatment.refresh_from_db()
        return treatment

    def open(self):
        return [treatment.pk for treatment in read.last_days_open()]

    def change(self, treatment, day, look='classic', **data):
        return self.client.post(f"{reverse('farm:treatment_last_day', args=[treatment.pk])}?ui={look}",
                                {'end_date': day.isoformat(), **data}, follow=True)


class AskedTests(LastDayCase):
    def test_it_is_asked_from_the_last_day_on_of_a_course_planned_ahead_and_of_nothing_else(self):
        today, past = self.planned(last=0), self.planned(last=2)
        self.planned(last=-1)                                    # its last day is tomorrow
        self.planned(first=0, last=0, recorded=0)                # a bath of today, recorded today
        self.planned(first=5, last=5, recorded=5)                # recorded on its last day
        self.planned(first=6, last=5, recorded=2)                # recorded after it
        gone = self.planned(last=0)
        self.going_on(services.void_treatment, self.user, gone, 'Wrong unit')
        self.assertEqual(self.open(), [past.pk, today.pk])       # the oldest first

    def test_a_treatment_without_a_medicine_is_asked_about_too(self):
        lamps = self.treat(None, 5, -1)
        with withdrawal_gate.opened('test fixture: a course recorded some days ago'):
            Treatment.objects.filter(pk=lamps.pk).update(created_at=timezone.now() - timedelta(days=5), end_date=self.day(1))
        self.assertEqual(self.open(), [lamps.pk])

    def test_treatments_says_it_in_both_looks_and_lists_those_that_wait(self):
        waits, other = self.planned(last=0), self.planned(first=3, last=3, recorded=3)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('farm:treatments'), {'ui': look, 'show': 'last-day'})
                self.assertEqual([row['treatment'].pk for row in page.context['rows']], [waits.pk])
                self.assertIn('Given as planned?', shown(page))
                every = self.client.get(reverse('farm:treatments'), {'ui': look})
                self.assertEqual({row['treatment'].pk: row['last_day_open'] for row in every.context['rows']},
                                 {waits.pk: True, other.pk: False})
                dialog = self.client.get(reverse('farm:treatment_last_day', args=[waits.pk]), {'ui': look})
                for text in ('Was it given as planned?', 'Save the last day', 'the withdrawal counts from the planned day'):
                    self.assertIn(text, shown(dialog))
                still = shown(self.client.get(reverse('farm:treatment_last_day', args=[other.pk]), {'ui': look}))
                self.assertIn('Change the last day', still)
                self.assertNotIn('Was it given as planned?', still)

    def test_whoever_may_not_change_a_treatment_sees_that_it_waits_and_gets_no_way_to_answer(self):
        treatment = self.planned(last=0)
        reader = get_user_model().objects.create_user('reader', password='x')
        reader.groups.add(role('Reads treatments', 'view_treatment'))
        self.client.force_login(reader)
        page = self.client.get(reverse('farm:treatments'))
        self.assertContains(page, 'Given as planned?')
        self.assertNotContains(page, reverse('farm:treatment_last_day', args=[treatment.pk]))
        self.assertEqual(self.client.get(reverse('farm:treatment_last_day', args=[treatment.pk])).status_code, 403)


class AnsweredTests(LastDayCase):
    def logged(self):
        return [set(row.changes) for row in AuditLog.objects.filter(entity_type='treatment', action='update')]

    def test_given_as_planned_is_kept_with_who_and_when_and_moves_nothing(self):
        treatment = self.planned(last=0)
        held = [(each.until, each.last_day) for each in self.held()]
        response = self.change(treatment, self.day(0))
        self.assertIn('The treatment was given as planned, until', shown(response))
        treatment.refresh_from_db()
        self.assertEqual((treatment.end_date, treatment.end_confirmed_by, treatment.version), (self.day(0), self.user, 2))
        self.assertLess(timezone.now() - treatment.end_confirmed_at, timedelta(minutes=5))
        self.assertEqual([(each.until, each.last_day) for each in self.held()], held)
        self.assertEqual(self.open(), [])
        row = AuditLog.objects.get(entity_type='treatment', action='update')
        self.assertEqual(list(row.changes), ['Last day confirmed'])
        for look in ('classic', 'next'):
            page = shown(self.client.get(reverse('farm:treatments'), {'ui': look}))
            self.assertIn(f'last day confirmed by {self.user.get_username()}', page)
            self.assertNotIn('Given as planned?', page)
        services.change_last_day(self.user, treatment, self.day(0))                  # said twice: nothing more
        self.assertEqual(AuditLog.objects.filter(entity_type='treatment', action='update').count(), 1)

    def test_an_old_question_is_still_answered_as_planned_and_not_with_another_day(self):
        treatment = self.old()
        self.assertIn('A last day older than', shown(self.change(treatment, treatment.end_date + timedelta(days=1))))
        self.assertEqual(self.open(), [treatment.pk])
        self.change(treatment, treatment.end_date)
        self.assertEqual(self.open(), [])

    def old(self):
        treatment = self.planned(last=0)
        with withdrawal_gate.opened('test fixture: an old course'):
            Treatment.objects.filter(pk=treatment.pk).update(start_date=self.day(60), end_date=self.day(50),
                                                             created_at=timezone.now() - timedelta(days=60))
        treatment.refresh_from_db()
        return treatment

    def test_stopped_earlier_goes_through_the_withdrawal_guard_and_is_the_answer(self):
        treatment = self.planned(first=9, last=0, recorded=9)
        asked = self.change(treatment, self.day(9))                                  # 7 days from then: its fish are freed
        self.assertEqual(asked.status_code, 422)
        self.assertEqual(self.open(), [treatment.pk])
        self.assertTrue(self.held())
        self.change(treatment, self.day(9), withdrawal_ack=asked.context['form'].withdrawal_change.fingerprint)
        treatment.refresh_from_db()
        self.assertEqual((treatment.end_date, treatment.end_confirmed_by), (self.day(9), self.user))
        self.assertEqual((self.open(), self.held()), ([], []))
        self.assertIn({'Last day'}, self.logged())                                   # beside what the guard was gone past with

    def test_a_course_that_goes_on_is_asked_about_again_on_its_new_last_day(self):
        treatment = self.planned(last=1)
        self.change(treatment, self.day(1))                                          # as planned
        self.change(treatment, self.day(-2))                                         # no: two days more
        treatment.refresh_from_db()
        self.assertEqual((treatment.end_date, treatment.end_confirmed_at, treatment.end_confirmed_by), (self.day(-2), None, None))
        self.assertIn({'Last day', 'Last day confirmed'}, self.logged())            # the answer taken back is told
        self.assertEqual(self.open(), [])
        with withdrawal_gate.opened('test fixture: the new last day has come'):
            Treatment.objects.filter(pk=treatment.pk).update(end_date=self.day(0))
        self.assertEqual(self.open(), [treatment.pk])

    def test_an_answer_names_who_and_when_together(self):
        treatment = self.planned(last=0)
        with self.assertRaises(IntegrityError), transaction.atomic(), withdrawal_gate.opened('test: half an answer'):
            Treatment.objects.filter(pk=treatment.pk).update(end_confirmed_at=timezone.now())
