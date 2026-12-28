"""What a leave request costs and what a person has left, read from the request, the holidays and the settings: nothing
here is stored (the source stored `totalDays` and mutable balance counters, and charged calendar days: HR-07).

A day is charged when its weekday is one of the company's working weekdays (a setting, Monday to Friday by default) and
it is not a holiday (for every site, or for the site the person is placed on that day). The days of a request that
crosses New Year are split by the year they fall in."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.template.defaultfilters import floatformat
from django.utils.translation import gettext as _

from .models import Holiday, LeaveAllowance, LeaveRequest, LeaveType, SchedulingSettings
from .models.leave import HOLDING, LeaveStatus
from .placed import placements, site_of_day


def each_day(first, last):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def holiday_table(firsts, lasts):
    """Every holiday between the earliest of `firsts` and the latest of `lasts`, read once for several requests."""
    if not firsts:
        return []
    return list(Holiday.objects.filter(day__range=(min(firsts), max(lasts))))


def holidays_on(table, placed):
    """{day: Holiday} of the holidays in `table` (`holiday_table`) that hold for a person: those of every site and those
    of the site they are placed on THAT day (`placed`: their placements, hr.placed; none: the holidays of every site
    only). The one answer to "is this day a holiday for this person", for leave, the rules of a save and the week."""
    return {holiday.day: holiday for holiday in table
            if holiday.site_id in (None, getattr(site_of_day(placed or (), holiday.day), 'pk', None))}


def charged_by_year(first, last, placed, weekdays=None, table=None):
    """{year: days charged} for a request from `first` to `last` of a person placed as `placed` says: each day by the
    holidays of the site they are placed on that day, so a request across a move between sites is charged right."""
    weekdays = set(weekdays if weekdays is not None else SchedulingSettings.get().working_weekdays)
    free = holidays_on(table if table is not None else holiday_table([first], [last]), placed)
    charged = defaultdict(Decimal)
    for day in each_day(first, last):
        if day.weekday() in weekdays and day not in free:
            charged[day.year] += Decimal(1)
    return dict(charged)


def leave_days(first, last, placed, weekdays=None, table=None):
    """The days a request from `first` to `last` is charged for, as a Decimal."""
    return sum(charged_by_year(first, last, placed, weekdays, table).values(), Decimal(0))


def used(employee, leave_type, year, exclude=None):
    """The days of `year` the employee's pending and approved requests of this type are charged for."""
    requests = LeaveRequest.objects.filter(employee=employee, leave_type=leave_type, status__in=HOLDING,
                                           first_day__year__lte=year, last_day__year__gte=year)
    if exclude is not None:
        requests = requests.exclude(pk=exclude.pk)
    requests = list(requests)
    if not requests:
        return Decimal(0)
    first, last = min(item.first_day for item in requests), max(item.last_day for item in requests)
    placed, table = placements([employee.pk], first, last)[employee.pk], holiday_table([first], [last])
    return sum((charged_by_year(item.first_day, item.last_day, placed, table=table).get(year, Decimal(0))
                for item in requests), Decimal(0))


def allowed(employee, leave_type, year):
    """The days of `leave_type` the person may take in `year`, or None when the type has no limit: the one answer, for a
    save and for every page that says what is left: the type's days a year and the person's own extra days of that year
    (LeaveAllowance)."""
    if leave_type.annual_days is None:
        return None
    extra = LeaveAllowance.objects.filter(employee=employee, leave_type=leave_type, year=year).values_list('days', flat=True).first()
    return max(leave_type.annual_days + (extra or 0), Decimal(0))


def balance(employee, leave_type, year):
    """The days left of the person's allowance of the type in `year`, or None when it has no limit."""
    most = allowed(employee, leave_type, year)
    return None if most is None else most - used(employee, leave_type, year)


@dataclass(frozen=True)
class Left:
    """What a person has left of a type in a year, of what they may take: every pending and approved request counted."""
    leave_type: object
    year: int
    allowed: Decimal
    left: Decimal

    def __str__(self):
        numbers = {'left': floatformat(self.left, '-2'), 'allowed': floatformat(self.allowed, '-2')}
        return _('%(kind)s: %(left)s of %(allowed)s days left in %(year)s') % {
            'kind': self.leave_type.name, 'year': self.year, **numbers}


def left(employee, leave_types, years):
    """[Left] of the types among `leave_types` that have a limit, for each year. Who may be told is the caller's to ask
    (hr.scope.sees_type)."""
    found = []
    for year in years:
        for kind in leave_types:
            most = allowed(employee, kind, year)
            if most is not None:
                found.append(Left(kind, year, most, most - used(employee, kind, year)))
    return found


def left_this_year(employee, today):
    """[Left] of the active types this year, for the person's page and the form of a request."""
    return left(employee, LeaveType.objects.filter(status=LeaveType.Status.ACTIVE, annual_days__isnull=False), [today.year])


def left_of(request):
    """[Left] of a request's own type in each year its days fall in, itself counted while it holds them."""
    return left(request.employee, [request.leave_type], range(request.first_day.year, request.last_day.year + 1))


def away_on(day, user_ids):
    """The ids of those among `user_ids` (accounts) who are on approved leave on `day`: away or not, and nothing
    more (no type, no reason), for the places that may only learn that someone is not there."""
    return set(LeaveRequest.objects.filter(
        employee__user__in=user_ids, status=LeaveStatus.APPROVED, first_day__lte=day, last_day__gte=day,
    ).values_list('employee__user', flat=True))


def approved_days(employee_ids, first, last):
    """{employee id: the days between `first` and `last` they are on approved leave}."""
    found = defaultdict(set)
    for request in LeaveRequest.objects.filter(employee__in=employee_ids, status=LeaveStatus.APPROVED,
                                               first_day__lte=last, last_day__gte=first):
        found[request.employee_id].update(each_day(max(request.first_day, first), min(request.last_day, last)))
    return dict(found)
