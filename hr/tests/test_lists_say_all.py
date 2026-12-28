"""What the lists of people, plans and leave leave out, or used to: they show the newest and page to the rest, keep the
search on every link, and say what is not on them (HR-12 to HR-19)."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.urls import reverse

from .. import read, services
from ..models import AttendanceRecord, Employee, Holiday, LeaveRequest, ShiftAssignment
from ..resources import LeaveRequestResource, SchedulingSettingsResource
from ..scope import OFFICE, PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d

LOOKS = ('classic', 'next')


class YesterdaysWorkTests(PlanCase):
    """HR-12: finished work belongs to the day it ended on."""

    def worked(self, day, first=6, last=14):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(day, first), clock_out=at(day, last), via='self')

    def test_a_shift_of_yesterday_is_not_on_todays_board(self):
        self.raw(MON, self.early)
        self.worked(MON)
        self.assertEqual(self.state(at(MON, 15)), 'done')
        self.assertIsNone(self.board_row(at(TUE, 8)))
        self.assertEqual(read.board(self.lead, at(TUE, 8), PRODUCTION).unplanned_done, 0)

    def test_unplanned_work_of_today_still_is(self):
        self.worked(WED, 7, 9)
        self.assertEqual(self.state(at(WED, 12)), 'done')
        self.assertEqual(read.board(self.lead, at(WED, 12), PRODUCTION).unplanned_done, 1)

    def test_a_night_that_ended_this_morning_is_of_today(self):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 22), clock_out=at(WED, 6), via='self')
        self.assertEqual(self.state(at(WED, 8)), 'done')


class NotOnTheChartTests(PlanCase):
    """HR-19: the chart draws departments, so it says who is in none, and where they are."""

    def setUp(self):
        super().setUp()
        self.boss.groups.add(self._chart_role())
        self.loose = [employee('E-L1', 'Loose1'), employee('E-L2', 'Loose2')]
        employee('E-JUN', 'June', joined_on=d(1, 6))                      # not here yet
        Employee.objects.filter(pk=employee('E-GON', 'Gone').pk).update(left_on=TUE)

    def _chart_role(self):
        from farm.tests.helpers import role
        return role('Chart', 'view_officedepartment')

    def test_the_office_chart_counts_them_and_leads_to_them(self):
        self.assertEqual(set(read.unplaced(self.boss, OFFICE)), set(self.loose))
        self.client.force_login(self.boss)
        for ui in LOOKS:
            with self.subTest(ui=ui):
                page = self.client.get(reverse('hr:orgchart'), {'ui': ui})
                self.assertContains(page, '2 people are placed in no department, so are not on the chart.')
                url = page.context['unplaced_url']
                self.assertEqual(set(self.client.get(url).context['objects']), set(self.loose))

    def test_a_chart_with_everybody_on_it_says_nothing(self):
        for person in self.loose:
            place(person, self.dept_a)
        self.client.force_login(self.boss)
        for ui in LOOKS:
            self.assertNotContains(self.client.get(reverse('hr:orgchart'), {'ui': ui}), 'placed in no department')

    def test_who_may_not_read_people_is_told_no_number(self):
        reader = user('reader', 'view_officedepartment')
        self.client.force_login(reader)
        self.assertNotContains(self.client.get(reverse('hr:orgchart')), 'placed in no department')
