"""An alarm at one in the morning reaches the person on the night shift: a critical water sample, a rule "Only while on
shift", the worker's whole pass and the outbox. Who is on duty is hr.read.person_now's rule (hr/tests/test_night_shift.py):
the shift belongs to the day it started on, so the last night before a holiday and the night of a last day are worked, and
a night begun on a day of leave is someone else's."""
from datetime import date, datetime, time, timedelta, timezone as utc

from core.testing import FrozenClock
from hr import services as hr
from hr.models import Employee, LeaveType, Posting, SchedulingSettings, Shift, ShiftAssignment
from hr.tests.helpers import user

from ..models import Alarm, Notification
from . import AlarmsCase
from .doubles import RecordingTransport

TUE, WED = date(2026, 3, 3), date(2026, 3, 4)


class NightCase(FrozenClock, AlarmsCase):
    NOW = datetime(2026, 3, 4, 0, 0, tzinfo=utc.utc)              # 01:00 on Wednesday in Oslo
    reaches_nobody = 'the tests look at who is told, the ones on leave among them'

    def setUp(self):
        super().setUp()
        self.assertEqual(str(self.bergen.timezone), 'Europe/Oslo')
        SchedulingSettings.get()
        self.night = Shift.objects.create(name='Night', code='NIGHT', starts_at=time(22), ends_at=time(6))
        self.boss = user('hrboss', 'view_employee', 'change_employee', 'add_employee', 'all_employee',
                         'add_shiftassignment', 'change_shiftassignment', 'delete_shiftassignment',
                         'view_leaverequest', 'add_leaverequest', 'change_leaverequest', group='HR boss')
        self.annual = LeaveType.objects.create(name='Annual', code='AN')
        self.person = Employee.objects.create(employee_number='N-1', user=self.operator, joined_on=date(2026, 1, 1))
        Posting.objects.create(employee=self.person, production_department=self.hall, valid_from=date(2026, 1, 1))

    def leave(self, first, last):
        request = hr.file_leave(self.boss, self.person, self.annual, first, last)
        return hr.decide_leave(self.boss, request, True)

    def told(self):
        water = Alarm.objects.get(source='water_limit', severity='critical')
        return [(n.recipient.username, n.level) for n in Notification.objects.filter(alarm=water).order_by('level')]

    def sent(self):
        return [n.recipient.username for n in RecordingTransport.sent if n.alarm.source == 'water_limit']

    def test_the_night_worker_is_told_at_one_in_the_morning(self):
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        self.rule(on_shift_only=True)
        self.sample(5.5)
        self.loop()
        self.assertEqual((self.told(), self.sent()), ([('operator', 0)], ['operator']))

    def test_the_last_night_before_a_holiday_is_told(self):
        """Leave from Wednesday, the night of Tuesday planned and being worked."""
        self.leave(WED, date(2026, 3, 13))
        _plan, warnings = hr.plan_day(self.boss, self.person, TUE, self.night, '')
        self.assertEqual(warnings, [])                             # the plan rule finds nothing wrong with it
        self.rule(on_shift_only=True)
        self.sample(5.5)
        self.loop()
        self.assertEqual((self.told(), self.sent()), ([('operator', 0)], ['operator']))

    def test_nobody_waits_for_the_end_of_the_night(self):
        """The same through the whole night, pass by pass: when is anybody told?"""
        self.leave(WED, date(2026, 3, 13))
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        self.rule(on_shift_only=True)
        self.sample(5.5)
        self.loop()
        self.assertEqual(self.told(), [('operator', 0)])            # in the first pass, not at the end of the night
        for minute in range(10, 300, 10):
            self.loop(minutes=minute)
        self.assertEqual(set(self.told()), {('operator', 0)})      # told again while nobody acknowledges, and nobody else

    def test_a_next_level_is_not_told_in_place_of_the_worker(self):
        self.leave(WED, date(2026, 3, 13))
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        self.rule(on_shift_only=True)
        self.rule(level=1, user=self.manager)
        self.sample(5.5)
        self.loop()
        self.assertEqual(self.told(), [('operator', 0)])

    def test_a_person_on_leave_on_the_day_the_night_began_is_not_told(self):
        """Planned first, then leave of the Tuesday only: the shift is somebody else's to cover."""
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        self.leave(TUE, TUE)
        self.rule(on_shift_only=True)
        self.rule(level=1, user=self.manager)
        self.sample(5.5)
        self.loop()
        self.assertEqual(self.told(), [('manager', 1)])

    def test_the_last_night_of_an_employment_is_told(self):
        """Last day Tuesday, the night of Tuesday planned."""
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        hr.leave_company(self.boss, self.person, TUE)
        self.assertEqual(ShiftAssignment.objects.count(), 1)
        self.rule(on_shift_only=True)
        self.sample(5.5)
        self.loop()
        self.assertEqual(self.told(), [('operator', 0)])

    def test_before_midnight_the_same_person_is_told(self):
        hr.plan_day(self.boss, self.person, TUE, self.night, '')
        hr.leave_company(self.boss, self.person, TUE)
        self.now = self.now - timedelta(minutes=90)                # 23:30 on Tuesday
        self.rule(on_shift_only=True)
        self.sample(5.5)
        self.loop()
        self.assertEqual(self.told(), [('operator', 0)])
