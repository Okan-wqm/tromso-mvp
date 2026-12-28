"""A leave typed late or changed meanwhile (HR-9, HR-21) and what the list of them costs (HR-C5)."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .. import services
from ..models import LeaveRequest
from .helpers_people import employee, place
from .helpers_plan import PlanCase, at, clock, d


class ALeaveTypedLateTests(PlanCase):
    """HR-9: sick leave filed in March for a week in January is granted at once; a slip in it is put right like any other."""

    def setUp(self):
        super().setUp()
        self.request = services.file_leave(self.ola, self.person, self.sick, d(5, 1), d(9, 1))

    def test_a_decider_shortens_or_cancels_it_and_the_days_are_free_for_the_right_request(self):
        self.assertEqual(self.request.status, 'approved')
        self.assertEqual(services.shorten_leave(self.lead, self.request, d(7, 1)).last_day, d(7, 1))
        self.assertEqual(services.cancel_leave(self.boss, self.request).status, 'cancelled')
        services.file_leave(self.ola, self.person, self.annual, d(5, 1), d(6, 1))

    def test_the_page_offers_it(self):
        self.client.force_login(self.lead)
        row = self.client.get(reverse('hr:production_leaverequest_list'), {'tab': 'approved'}).context['objects'][0]
        self.assertEqual((row['can_cancel'], row['can_shorten']), (True, True))

    def test_the_person_does_not_correct_their_own(self):
        with self.assertRaises(PermissionDenied):
            services.cancel_leave(self.ola, self.request)

    def test_past_the_window_after_the_approval_it_is_history(self):
        for days, refused in ((31, False), (32, True)):
            with self.subTest(days=days), clock(at(d(4), 12) + timedelta(days=days)):
                self.assertEqual(services.past_correction(self.request) is not None, refused)
        with clock(at(d(4), 12) + timedelta(days=32)), self.assertRaisesMessage(ValidationError, 'more than 31 days ago'):
            services.cancel_leave(self.lead, self.request)

    def test_a_leave_granted_long_before_it_ended_counts_from_its_last_day(self):
        LeaveRequest.objects.filter(pk=self.request.pk).update(decided_at=at(d(2, 1), 9))
        self.request.refresh_from_db()
        self.assertIsNotNone(services.past_correction(self.request))              # ended 9 January, today is 4 March


class ChangedBehindTheDialogTests(PlanCase):
    """HR-21: the decision is of the days the dialog showed."""

    def setUp(self):
        super().setUp()
        self.request = services.file_leave(self.lead, self.person, self.annual, d(9), d(9))
        self.client.force_login(self.lead)

    def decide(self, decision, before=lambda: None, ui='classic'):
        url = reverse(f'hr:production_leaverequest_{decision}', args=[self.request.pk])
        page = self.client.get(url, {'ui': ui})
        version = page.context['form']['version'].value()
        self.assertContains(page, 'version')
        before()
        response = self.client.post(url, {'note': '', 'version': version}, follow=True)
        self.request.refresh_from_db()
        return [str(message) for message in response.context['messages']]

    def longer(self):
        services.change_leave(self.boss, self.request, self.annual, d(9), d(30, 4))

    def test_new_days_are_not_decided_unseen(self):
        for decision in ('approve', 'reject'):
            with self.subTest(decision=decision):
                said = self.decide(decision, self.longer)
                self.assertEqual((self.request.status, self.request.last_day), ('pending', d(30, 4)))
                self.assertIn('This request was changed while you were looking at it', ' '.join(said))
                services.change_leave(self.boss, self.request, self.annual, d(9), d(9))

    def test_looked_at_again_it_is_decided(self):
        self.decide('approve', self.longer)
        self.decide('approve', ui='next')
        self.assertEqual(self.request.status, 'approved')

    def test_one_decided_meanwhile_is_said_as_decided(self):
        said = self.decide('approve', lambda: services.decide_leave(self.boss, self.request, True))
        self.assertIn('already approved', ' '.join(said))


class WhatTheListCostsTests(PlanCase):
    def test_the_approved_tab_reads_the_same_for_few_and_many(self):
        """HR-C5: each approved request asked its person's placement again."""
        def cost(number):
            for n in range(number):
                person = employee(f'E-{8000 + 100 * number + n}', f'Many{number}x{n}')
                place(person, self.dept_a)
                services.decide_leave(self.lead, services.file_leave(self.lead, person, self.annual, d(2), d(5)), True)
            self.client.force_login(self.lead)
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse('hr:production_leaverequest_list'), {'tab': 'approved'})
            return len(queries)
        cost(1)                                         # what a first page of the process looks up once
        self.assertEqual(cost(2), cost(20))
