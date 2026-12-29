"""What is left of a yearly allowance, said to the person and to who decides, and to nobody else (1-G2); a sick leave over a
weekend shift (HR-C2); a cancellation that asks first (HR-C12)."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from .. import leave, read, services
from ..models import LeaveRequest, LeaveType
from .helpers import user
from .helpers_plan import PlanCase, at, d

SAT, SUN = d(7), d(8)


class WhatIsLeftTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.holiday = LeaveType.objects.create(name='Holiday', code='HOL', annual_days=Decimal('25'))
        self.request = services.file_leave(self.lead, self.person, self.holiday, d(9), d(11))
        self.left = 'Holiday: 22 of 25 days left in 2026'

    def page(self, who, name, *args, ui='classic', **data):
        self.client.force_login(who)
        return self.client.get(reverse(f'hr:production_{name}', args=args), {'ui': ui, **data}).content.decode()

    def test_the_decider_and_the_person_are_told(self):
        for ui in ('classic', 'next'):
            with self.subTest(ui=ui):
                self.assertIn(self.left, self.page(self.lead, 'leaverequest_approve', self.request.pk, ui=ui))
                self.assertIn(self.left, self.page(self.lead, 'leaverequest_detail', self.request.pk, ui=ui))
                self.assertIn(self.left, self.page(self.ola, 'leaverequest_detail', self.request.pk, ui=ui))
                self.assertIn(self.left, self.page(self.ola, 'leaverequest_create', ui=ui))
                self.assertIn(self.left, self.page(self.lead, 'employee_detail', self.person.pk, ui=ui))
                self.assertIn(self.left, self.page(self.ola, 'employee_detail', self.person.pk, ui=ui))

    def test_who_may_not_read_the_type_is_not(self):
        reader = user('reader', 'view_leaverequest', 'view_employee', 'all_production_employee')
        for name, pk in (('leaverequest_detail', self.request.pk), ('employee_detail', self.person.pk)):
            page = self.page(reader, name, pk)
            self.assertIn('Haugland', page)
            self.assertNotIn('days left', page)

    def test_a_type_without_a_limit_says_nothing(self):
        request = services.file_leave(self.lead, self.person, self.annual, d(16), d(16))
        self.assertNotIn('days left', self.page(self.lead, 'leaverequest_approve', request.pk))

    def test_a_request_over_new_year_is_told_for_both_years(self):
        over = services.file_leave(self.lead, self.person, self.holiday, d(30, 12), d(4, 1, 2027))
        self.assertEqual([(item.year, item.left) for item in leave.left_of(over)],
                         [(2026, Decimal(20)), (2027, Decimal(23))])


class IllOnAWeekendTests(PlanCase):
    """Ola is planned on Saturday and Sunday and falls ill."""

    def setUp(self):
        super().setUp()
        self.plan(SAT, self.early)
        self.plan(SUN, self.early)

    def test_it_is_kept_charged_nothing_and_the_board_knows(self):
        self.assertIn(self.ola.pk, read.on_shift(at(SAT, 8)))
        request = services.file_leave(self.lead, self.person, self.sick, SAT, SUN)
        self.assertEqual((request.status, leave.leave_days(SAT, SUN, [])), ('approved', Decimal(0)))
        self.assertNotIn(self.ola.pk, read.on_shift(at(SAT, 8)))
        self.assertEqual(self.state(at(SAT, 8)), 'on_leave')

    def test_a_limited_type_too_when_there_is_a_shift_to_be_away_from(self):
        LeaveType.objects.filter(pk=self.sick.pk).update(annual_days=10)
        self.sick.refresh_from_db()
        self.assertEqual(services.file_leave(self.lead, self.person, self.sick, SAT, SUN).status, 'approved')

    def test_an_allowance_is_not_asked_for_a_free_weekend(self):
        LeaveType.objects.filter(pk=self.annual.pk).update(annual_days=25)
        self.annual.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'nothing would be charged'):
            services.file_leave(self.lead, self.person, self.annual, d(14), d(15))


class CancellingAsksTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.request = self.leave(d(9), d(10))
        self.client.force_login(self.lead)
        self.url = reverse('hr:production_leaverequest_cancel', args=[self.request.pk])

    def test_the_lists_and_the_page_lead_to_the_question(self):
        for ui in ('classic', 'next'):
            for name, args, data in (('list', [], {'tab': 'approved'}), ('detail', [self.request.pk], {})):
                with self.subTest(ui=ui, page=name):
                    page = self.client.get(reverse(f'hr:production_leaverequest_{name}', args=args), {'ui': ui, **data}).content.decode()
                    self.assertIn(self.url, page)
                    self.assertNotIn(f'action="{self.url}"', page)
            asked = self.client.get(self.url, {'ui': ui})
            self.assertContains(asked, 'Cancel the request of Ola Haugland, 09.03.2026 to 10.03.2026?')
        self.assertEqual(LeaveRequest.objects.get(pk=self.request.pk).status, 'approved')

    def test_the_answer_cancels_what_the_question_showed(self):
        self.client.post(self.url, {'version': self.request.version - 1})
        self.assertEqual(LeaveRequest.objects.get(pk=self.request.pk).status, 'approved')
        self.client.post(self.url, {'version': self.request.version})
        self.assertEqual(LeaveRequest.objects.get(pk=self.request.pk).status, 'cancelled')

    def test_who_may_not_cancel_is_not_asked(self):
        self.client.force_login(user('reader', 'view_leaverequest', 'all_production_employee'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
