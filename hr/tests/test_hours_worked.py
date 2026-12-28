"""LAW-19: what each person has worked, a week at a time, from the Attendance page's closed stretches; what is open or forgotten
is said, never added and never left out in silence. LAW-20: extra leave days of one person and year."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import softdelete
from core.models import AuditLog
from core.testing import delete_confirmed

from .. import leave, read, services
from ..models import AttendanceRecord, LeaveAllowance, LeaveType
from ..scope import PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d

BEFORE = MON - timedelta(days=7)


class HoursWorkedTests(PlanCase):
    def stretch(self, start, end=None, person=None):
        return AttendanceRecord.objects.create(employee=person or self.person, clock_in=start, clock_out=end, via='self')

    def rows(self, viewer=None, first=BEFORE, last=WED, **more):
        found = read.hours_worked(viewer or self.lead, first, last, realm=PRODUCTION, **more)
        return {row.employee: [(week.start, week.minutes, week.open, week.forgotten) for week in row.weeks] for row in found.rows}

    def test_the_closed_stretches_are_added_by_week_and_the_others_said(self):
        self.stretch(at(d(24, 2), 6), at(d(24, 2), 14))
        self.stretch(at(d(25, 2), 6), at(d(25, 2), 13, 30))
        self.stretch(at(MON, 6), at(MON, 14))
        self.stretch(at(TUE, 6))                                      # never clocked out: 30 hours ago
        self.assertEqual(self.rows()[self.person], [(BEFORE, 930, 0, 0), (MON, 480, 0, 1)])
        AttendanceRecord.objects.filter(clock_out=None).update(clock_out=at(TUE, 14))
        self.stretch(at(WED, 6))                                      # still at work at noon
        self.assertEqual(self.rows()[self.person][1], (MON, 960, 1, 0))

    def test_a_night_from_sunday_to_monday_is_sundays_week(self):
        self.raw(d(1), self.night)
        self.stretch(at(d(1), 21, 55), at(MON, 0, 5))
        self.stretch(at(MON, 0, 10), at(MON, 1))                      # clocked in again on that night: still its work
        self.assertEqual(self.rows()[self.person], [(BEFORE, 130 + 50, 0, 0), (MON, 0, 0, 0)])

    def test_the_page_and_the_file_say_what_is_missing(self):
        self.stretch(at(MON, 6), at(MON, 13, 30))
        self.stretch(at(TUE, 6))
        self.client.force_login(self.lead)
        url = reverse('hr:production_hours')
        for ui in ('classic', 'next'):
            page = self.client.get(url, {'ui': ui})
            self.assertContains(page, 'Ola Haugland')
            self.assertContains(page, '7 h 30 min')
            self.assertContains(page, 'incomplete: 1 clock-out forgotten')
            self.assertContains(self.client.get(reverse('hr:production_attendancerecord_list'), {'ui': ui}), url)
        file = self.client.get(url, {'format': 'csv', 'from': MON.isoformat(), 'to': WED.isoformat()})
        self.assertIn('hours-2026-03-02-2026-03-08.csv', file['Content-Disposition'])
        self.assertEqual(file.content.decode().splitlines(), [
            'employee_number,employee,week,week_start,hours,stretches,still_open,forgotten_clock_out',
            'E-50,Ola Haugland,2026-W10,2026-03-02,7.50,2,0,1'])
        self.assertTrue(self.client.get(url, {'format': 'excel'}).content.startswith(b'\xef\xbb\xbf'))

    def test_the_reach_is_the_attendance_pages(self):
        theirs = employee('E-70', 'Other')
        place(theirs, self.dept_b)
        self.stretch(at(MON, 6), at(MON, 14))
        self.stretch(at(MON, 6), at(MON, 14), theirs)
        self.assertEqual(set(self.rows()), {self.person})
        self.assertEqual(set(self.rows(self.boss)), {self.person, theirs})
        self.assertEqual(set(self.rows(self.ola)), {self.person})     # one's own
        self.assertEqual(set(self.rows(self.boss, query='Haugland')), {self.person})
        self.client.force_login(user('stranger', 'view_employee'))
        self.assertEqual(self.client.get(reverse('hr:production_hours')).status_code, 403)

    def test_at_most_a_year_is_read_and_it_is_said(self):
        self.client.force_login(self.lead)
        page = self.client.get(reverse('hr:production_hours'), {'from': '1926-03-02', 'to': WED.isoformat()})
        self.assertEqual(len(page.context['hours'].weeks), 53)
        self.assertContains(page, 'Only the last 53 weeks of these days are shown.')

    def test_the_queries_do_not_grow_with_the_people(self):
        def count(first, people):
            for n in range(first, first + people):
                person = employee(f'E-8{n:03}', f'Many{n}')
                place(person, self.dept_a)
                self.stretch(at(MON, 6), at(MON, 14), person)
            with CaptureQueriesContext(connection) as queries:
                self.rows()
            return len(queries)
        count(90, 1)                                                  # what a first reading of the process looks up once
        self.assertEqual(count(0, 2), count(10, 20))


class ExtraLeaveTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.holiday = LeaveType.objects.create(name='Holiday', code='HOL', annual_days=Decimal('2'))
        self.keeper = user('keeper', 'view_leaveallowance', 'add_leaveallowance', 'change_leaveallowance', 'delete_leaveallowance',
                           'view_leaverequest', 'view_employee', 'view_schedulingsettings', 'all_employee', group='Keeper role')

    def data(self, **values):
        return {'employee': str(self.person.pk), 'leave_type': str(self.holiday.pk), 'year': '2026', 'days': '3',
                'note': 'Carried over by agreement of 15.12.2025', **values}

    def test_days_carried_over_count_for_that_person_and_year_only(self):
        with self.assertRaisesMessage(ValidationError, 'This is 4 days of Holiday in 2026 and 2 are left.'):
            services.file_leave(self.lead, self.person, self.holiday, d(9), d(12))
        self.client.force_login(self.keeper)
        self.client.post(reverse('hr:leaveallowance_create'), self.data())
        extra = LeaveAllowance.objects.get()
        self.assertEqual((extra.days, extra.note, extra.created_by), (3, 'Carried over by agreement of 15.12.2025', self.keeper))
        services.file_leave(self.lead, self.person, self.holiday, d(9), d(12))                # four days
        self.assertEqual([str(item) for item in leave.left_this_year(self.person, WED)], ['Holiday: 1 of 5 days left in 2026'])
        self.assertEqual(leave.allowed(self.person, self.holiday, 2027), 2)
        self.assertEqual(leave.allowed(self.in_a, self.holiday, 2026), 2)
        self.assertIsNone(leave.allowed(self.person, self.annual, 2026))
        page = self.client.get(reverse('hr:production_employee_detail', args=[self.person.pk]))
        self.assertContains(page, 'Holiday: 1 of 5 days left in 2026')
        self.assertContains(page, f'{reverse("hr:leaveallowance_list")}?q=E-50')

    def test_it_is_changed_and_deleted_and_the_log_keeps_it_for_everyones_readers(self):
        self.client.force_login(self.keeper)
        self.client.post(reverse('hr:leaveallowance_create'), self.data())
        extra = LeaveAllowance.objects.get()
        self.client.post(reverse('hr:leaveallowance_edit', args=[extra.pk]), self.data(days='-1', version='1'))
        extra.refresh_from_db()
        self.assertEqual((extra.days, leave.allowed(self.person, self.holiday, 2026)), (-1, 1))
        for ui in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('hr:leaveallowance_list'), {'ui': ui}), 'Carried over by agreement')
        delete_confirmed(self.client, reverse('hr:leaveallowance_delete', args=[extra.pk]))
        self.assertEqual(leave.allowed(self.person, self.holiday, 2026), 2)
        self.assertEqual(AuditLog.objects.filter(entity_type='extra leave', entity_id=str(extra.pk)).count(), 3)

    def test_without_everyone_there_is_nothing_to_read_or_to_write(self):
        LeaveAllowance.objects.create(employee=self.person, leave_type=self.holiday, year=2026, days=1, note='x')
        self.client.force_login(user('half', 'view_leaveallowance', 'add_leaveallowance', 'change_leaveallowance'))
        self.assertNotContains(self.client.get(reverse('hr:leaveallowance_list')), 'Haugland')
        self.assertEqual(self.client.get(reverse('hr:leaveallowance_create')).status_code, 403)
        self.assertEqual(self.client.post(reverse('hr:leaveallowance_create'), self.data(year='2027')).status_code, 403)
        self.assertEqual(LeaveAllowance.objects.count(), 1)

    def test_the_rules_of_a_row(self):
        self.client.force_login(self.keeper)
        self.assertContains(self.client.post(reverse('hr:leaveallowance_create'), self.data(days='0')), 'Give the number of days, not 0.')
        self.client.post(reverse('hr:leaveallowance_create'), self.data())
        self.assertContains(self.client.post(reverse('hr:leaveallowance_create'), self.data(days='1')),
                            'This person already has extra days of this type for the year')
        with self.assertRaises(IntegrityError), transaction.atomic():
            LeaveAllowance.objects.create(employee=self.person, leave_type=self.holiday, year=2026, days=1, note='x')

    def test_one_row_a_person_type_and_year_however_it_is_entered(self):
        """A second one would count twice. Refused with what to do, in both looks; an edit cannot make a row another person's,
        type's or year's; and a deleted one does not come back beside the one entered since."""
        said = 'This person already has extra days of this type for the year: change those.'
        self.client.force_login(self.keeper)
        self.client.post(reverse('hr:leaveallowance_create'), self.data())
        first = LeaveAllowance.objects.get()
        for ui in ('classic', 'next'):
            answer = self.client.post(f"{reverse('hr:leaveallowance_create')}?ui={ui}", self.data(days='1'))
            self.assertContains(answer, said)
        self.client.post(reverse('hr:leaveallowance_create'), self.data(year='2027'))
        other = LeaveAllowance.objects.get(year=2027)
        for ui in ('classic', 'next'):
            self.client.post(f"{reverse('hr:leaveallowance_edit', args=[other.pk])}?ui={ui}",
                             self.data(year='2026', employee=str(self.in_a.pk), version=str(other.version)))
            other.refresh_from_db()
            self.assertEqual((other.year, other.employee_id), (2027, self.person.pk))
        delete_confirmed(self.client, reverse('hr:leaveallowance_delete', args=[first.pk]))
        self.client.post(reverse('hr:leaveallowance_create'), self.data(days='1'))
        with self.assertRaisesMessage(ValidationError, said):
            softdelete.restore(LeaveAllowance.all_objects.get(pk=first.pk), self.keeper)
        self.assertEqual(leave.allowed(self.person, self.holiday, 2026), 3)

    def test_the_settings_page_leads_to_it(self):
        self.client.force_login(self.keeper)
        for ui in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('hr:schedulingsettings_list'), {'ui': ui}), reverse('hr:leaveallowance_list'))
