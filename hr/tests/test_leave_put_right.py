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
