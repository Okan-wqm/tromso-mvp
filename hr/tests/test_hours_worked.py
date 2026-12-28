"""LAW-19: what each person has worked, a week at a time, from the Attendance page's closed stretches; what is open or forgotten
is said, never added and never left out in silence. LAW-20: extra leave days of one person and year."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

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
