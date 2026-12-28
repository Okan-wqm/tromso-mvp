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
