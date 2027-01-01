"""What the database cannot hold: rules that look at several rows and change with time. `problems()` reads the HR records and
says what disagrees (`manage.py check_hr` prints it); nothing is repaired here, a person decides. The rules the database can hold
(overlaps, orders, ranges, uniqueness, one department per placement) are constraints and need no check."""
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import F, Q
from django.db.models.functions import Coalesce

from farm.models import ProductionDepartment
from farm.stock.dates import site_today

from . import read, scope
from .models import AttendanceRecord, Employee, LeaveRequest, OfficeDepartment, Posting, ShiftAssignment
from .models.leave import HOLDING


def _outside(rows, first, last):
    """{person: [row, ...]} of `rows` before the person's first day and {person: [row, ...]} after their last one; `first` and
    `last` name the column a row begins on and ends on."""
    early, late = defaultdict(list), defaultdict(list)
    for row in rows.select_related('employee__user').filter(employee__is_deleted=False).filter(
            Q(**{f'{first}__lt': F('employee__joined_on')}) | Q(**{f'{last}__gt': F('employee__left_on')})).order_by(
            'employee__employee_number', first):
        if getattr(row, first) < row.employee.joined_on:
            early[row.employee].append(row)
        if row.employee.left_on is not None and getattr(row, last) > row.employee.left_on:
            late[row.employee].append(row)
    return early, late


def _punches_outside():
    """({person: [day]}, {person: [day]}): the days of the clock-ins before the first day and after the last, each the day the
    employment rule counts it on (hr.read.presence_days_of: a night shift's own, on its site's clock). Only a clock-in near an
    end, or past it, can lie outside."""
    moments, people = defaultdict(list), {}
    for punch in AttendanceRecord.objects.select_related('employee__user').filter(employee__is_deleted=False).filter(
            Q(clock_in__lt=F('employee__joined_on') + timedelta(days=2))
            | Q(clock_in__gte=F('employee__left_on') - timedelta(days=1))).order_by('employee__employee_number', 'clock_in'):
        moments[punch.employee_id].append(punch.clock_in)
        people[punch.employee_id] = punch.employee
    early, late = defaultdict(list), defaultdict(list)
    for pk, days in read.presence_days_of(moments).items():
        for day in days.values():
            if day < people[pk].joined_on:
                early[people[pk]].append(day)
            elif people[pk].left_on is not None and day > people[pk].left_on:
                late[people[pk]].append(day)
    return early, late


def _employment():
    """What lies outside a person's employment: the rule `hr_employment_holds` keeps in the database for whatever is written now
    (hr/0011), read over what was written before it, and the placements, which it leaves to hr.services."""
    found = []
    early, late = _outside(Posting.objects.annotate(ends=Coalesce('valid_until', date.max)), 'valid_from', 'ends')
    found += [('placement_after_last_day', f'{person} left on {person.left_on} but is placed from {posting.valid_from} until '
                                           f'{posting.valid_until or "open"}.')
              for person, postings in late.items() for posting in postings]
    found += [('placement_before_joined', f'{person} is placed from {posting.valid_from} but joined on {person.joined_on}.')
              for person, postings in early.items() for posting in postings]
    early, late = _outside(LeaveRequest.objects.filter(status__in=HOLDING), 'first_day', 'last_day')
    found += [('leave_after_last_day', f'{person} left on {person.left_on} but has leave until {request.last_day}.')
              for person, requests in late.items() for request in requests]
    found += [('leave_before_joined', f'{person} has leave from {request.first_day} but joined on {person.joined_on}.')
              for person, requests in early.items() for request in requests]
    plans, punches = _outside(ShiftAssignment.objects.all(), 'day', 'day'), _punches_outside()
    for code, words, (early, late) in (
            ('plan', 'a planned day', [{person: [row.day for row in rows] for person, rows in each.items()} for each in plans]),
            ('punch', 'a clock-in', punches)):
        for person, days in late.items():
            found.append((f'{code}_after_last_day', f'{person} left on {person.left_on} but has {words} after it: {_days(days)}.'))
        for person, days in early.items():
            found.append((f'{code}_before_joined', f'{person} joined on {person.joined_on} but has {words} before it: {_days(days)}.'))
    return found


def _days(days):
    """Some days in words: each of a few, else the first and the last with their number."""
    days = sorted(set(days))
    return ', '.join(map(str, days)) if len(days) <= 5 else f'{len(days)} days from {days[0]} to {days[-1]}'


def problems(today=None):
    """[(code, text)] for every disagreement found, in a fixed order."""
    today = today or site_today(None)
    found = _employment()
    working = Employee.objects.filter(joined_on__lte=today).filter(Q(left_on__isnull=True) | Q(left_on__gte=today))
    placed = Posting.objects.filter(scope.covering(today)).values('employee')
    for employee in working.exclude(pk__in=placed).select_related('user'):
        found.append(('not_placed', f'{employee} works here but is placed in no department today.'))
    placed_in = Posting.objects.filter(scope.covering(today))
    for model, link in ((OfficeDepartment, 'office_department'), (ProductionDepartment, 'production_department')):
        with_people = model.objects.filter(pk__in=placed_in.filter(**{f'{link}__isnull': False}).values(link))
        if model is OfficeDepartment:                    # a live production department has a site: the database's own rule
            for department in with_people.filter(site__isnull=True):
                found.append(('office_department_without_site',
                              f'{department} has people placed in it but no site, so they are read on the company clock.'))
        for department in with_people.filter(status='inactive'):
            found.append(('inactive_department_with_people', f'{department} is inactive but has people placed in it.'))
    return found
