"""A company with a plan, for the tests of who is on duty, the rules of a plan and what a save says: three shifts (one over
midnight), a lead of department A and an HR administrator (Everyone) with every verb, and Ola, who has an account. The clock
stands at noon on Wednesday 4 March 2026 and the site is on UTC, so a time written here is the time on the wall."""
from datetime import date, datetime, time, timezone as utc
from unittest import mock

from core.testing import FrozenClock
from farm.models import ProductionDepartment

from .. import read, services
from ..models import LeaveType, SchedulingSettings, Shift, ShiftAssignment
from ..scope import PRODUCTION
from .helpers import user
from .helpers_people import PeopleTestCase, employee, place

UTC = utc.utc
MON, TUE, WED = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)
VERBS = ('view_employee', 'add_employee', 'change_employee', 'view_shiftassignment', 'add_shiftassignment',
         'change_shiftassignment', 'delete_shiftassignment', 'view_leaverequest', 'add_leaverequest', 'change_leaverequest',
         'view_attendancerecord', 'add_attendancerecord', 'change_attendancerecord', 'delete_attendancerecord')


def d(n, month=3, year=2026):
    return date(year, month, n)


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def clock(moment):
    """The server's clock at `moment` for a block of a test."""
    return mock.patch('django.utils.timezone.now', return_value=moment)


class PlanCase(FrozenClock, PeopleTestCase):
    NOW = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.early = Shift.objects.create(name='Early', code='EARLY', starts_at=time(6), ends_at=time(14), break_minutes=30)
        self.late = Shift.objects.create(name='Late', code='LATE', starts_at=time(15), ends_at=time(23), break_minutes=30)
        self.night = Shift.objects.create(name='Night', code='NIGHT', starts_at=time(22), ends_at=time(6))
        self.boss = user('boss', *VERBS, 'all_employee', group='Boss role')
        self.lead = user('lead', *VERBS, group='Lead role')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=self.lead)
        self.annual = LeaveType.objects.create(name='Annual', code='AN')
        self.sick = LeaveType.objects.create(name='Sick', code='SICK', needs_approval=False)
        self.ola = user('ola', 'view_attendancerecord', 'view_employee', 'view_leaverequest', 'add_leaverequest')
        self.ola.first_name, self.ola.last_name = 'Ola', 'Haugland'
        self.ola.save()
        self.person = employee('E-50', '', '', user=self.ola)
        place(self.person, self.dept_a, title='Technician')

    def settings(self, **values):
        SchedulingSettings.objects.update(**values)

    def plan(self, day, shift, person=None):
        """A day planned by the lead through the service: (the plan, its warnings)."""
        return services.plan_day(self.lead, person or self.person, day, shift, '')

    def raw(self, day, shift, person=None):
        """A plan written past the rules: what an older version, or a shift edited since, left behind."""
        return ShiftAssignment.objects.create(employee=person or self.person, day=day, shift=shift)

    def leave(self, first, last, kind=None):
        request = services.file_leave(self.lead, self.person, kind or self.annual, first, last)
        return services.decide_leave(self.lead, request, True) if request.status == 'pending' else request

    def board_row(self, moment, viewer=None):
        rows = [row for row in read.board(viewer or self.lead, moment, PRODUCTION).rows if row.employee == self.person]
        return rows[0] if rows else None

    def state(self, moment, viewer=None):
        row = self.board_row(moment, viewer)
        return row.state if row else None

    def week_row(self, monday, viewer=None, realm=PRODUCTION):
        return next(row for row in read.week(viewer or self.lead, monday, realm=realm).rows if row.employee == self.person)

    def codes(self, monday, viewer=None, realm=PRODUCTION):
        """[(day, code)] of the findings the schedule shows for Ola in the week."""
        return [(cell.day, item.code) for cell in self.week_row(monday, viewer, realm).cells for item in cell.findings]
