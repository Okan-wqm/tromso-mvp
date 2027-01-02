"""What the HR pages show, read from the records on the viewer's behalf. Nothing here is stored: a department's
head count, who is present, on leave or late are worked out when a page is read (docs: Human resources)."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, time, timedelta
from decimal import Decimal
from functools import reduce
from operator import or_

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import ValidationError
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone
from django.utils.translation import gettext as _

from core.dates import company_zone, on_clock_or_earlier, weekday_day
from core.models import in_tree_order
from core.navigation import Badge
from core.people import person_name, who_can
from core.query import paged
from farm.clocks import clocks
from farm.models import ProductionDepartment, Site
from farm.models.site import zone_of
from farm.stock.dates import site_today

from . import clock, leave, rules, scope, units
from .names import by_name, person_match
from .placed import placed_on, placements, site_of_day, site_of_posting
from .models import (AttendanceRecord, ClockOutProposal, Employee, LeaveRequest, OfficeDepartment, Posting, SchedulingSettings,
                     ShiftAssignment)
from .models.leave import LeaveStatus
from .scope import OFFICE, PRODUCTION      # the two kinds of department are the two realms


@dataclass
class DepartmentRow:
    """One line of Company › HR › Office departments: an office department (HR's own; the production departments are the farm's,
    under Production). `depth` nests it under its parent."""
    obj: object
    depth: int = 0
    head_count: int = 0     # the people placed in it today that the viewer may reach

    @property
    def name(self):
        return self.obj.name

    @property
    def code(self):
        return self.obj.code

    @property
    def status(self):
        return self.obj.status

    @property
    def manager(self):
        return self.obj.manager

    @property
    def site(self):
        return self.obj.site

    @property
    def parent(self):
        return self.obj.parent

    @property
    def pk(self):
        return self.obj.pk


def head_counts(user, day=None, realm=None):
    """{(kind, department id): people placed in it on `day`} among the people `user` may reach (in `realm`, if given): one
    grouped query."""
    day = day or site_today(None)
    rows = (Posting.objects.filter(scope.covering(day), employee__in=scope.team(user, day, realm).values('pk'))
            .values('production_department', 'office_department').annotate(people=Count('pk')))
    return {(PRODUCTION if row['production_department'] else OFFICE,
             row['production_department'] or row['office_department']): row['people'] for row in rows}


def departments(user=None):
    """Every live office department in tree order, each with the head count the viewer may see. The production departments
    are not here: they are the farm's rows, listed under Production (Setup, and Team's organisation chart)."""
    office = OfficeDepartment.objects.select_related('site', 'manager', 'parent').order_by('name')
    counts = head_counts(user, realm=OFFICE) if user is not None else {}
    return [DepartmentRow(department, department.depth, counts.get((OFFICE, department.pk), 0))
            for department in in_tree_order(office)]


def placement_on(employee, day):
    """The placement that covers `day`, or None."""
    return Posting.objects.filter(scope.covering(day), employee=employee).select_related(
        'production_department__site', 'office_department__site').first()


# ---- the week's roster ------------------------------------------------------------------------------------------
WEEK_MARGIN = 15          # days read either side of a week for the rest across its border and a run of days


def site_on(employee, day):
    """The site whose clock and holidays govern the person on `day`: the site of the department they are placed in
    then; None (the company's clock) when they have none or it has no site."""
    posting = placement_on(employee, day)
    return site_of_posting(posting) if posting is not None else None


def site_of_user(user):
    """(site, words): the site a form starts with for the person, and why: the one they are placed on today, else the only one
    there is; (None, '') when neither says."""
    employee = Employee.objects.filter(user=user).first()
    site = site_on(employee, site_today(None)) if employee is not None else None
    if site is not None:
        return site, _('Your site')
    sites = list(Site.objects.all()[:2])
    return (sites[0], _('The only site')) if len(sites) == 1 else (None, '')


# ---- which day and which site govern a person's moment -----------------------------------------------------------------
@dataclass(frozen=True)
class Governing:
    """What governs a person at a moment (`governing`): the placement, its department's site, the day of the moment on
    that site's clock and the clock's zone; and `company_day`, the day the placement was chosen on, which is the day
    that says whose the moment is (the reach and the realm of a record at that moment are read on it, so the lead and
    the clock always come from the same placement)."""
    posting: object
    site: object
    day: date
    zone: object
    company_day: date


def planned_shifts(shifts, placed, eve_from=None):
    """[rules.Planned] of a person's plan `shifts` ({day: Shift}): each shift as real instants on the clock of the site
    the person is placed on THAT day (`placed`), in day order. The one reading of a planned day, for the rules of a save
    (hr.services.evaluate) and for the week's grid (`week`): a person who moves between sites on different clocks in a
    week is read the same by both. `eve_from`: the hour the evening before a holiday counts from (Shift planning settings)."""
    found = []
    for day, shift in sorted(shifts.items()):
        start, end = clock.span(day, shift, zone_of(site_of_day(placed, day)))
        overnight = shift.ends_at <= shift.starts_at
        found.append(rules.Planned(day, start, end, clock.net_minutes(start, end, shift.break_minutes),
                                   past_midnight=overnight and shift.ends_at > time.min,
                                   into_evening=eve_from is not None and (overnight or shift.ends_at > eve_from),
                                   from_midnight=shift.starts_at.hour * 60 + shift.starts_at.minute))
    return found


def governing_of(placed, moment):
    """THE rule of a person's moment, over their placements `placed` (read beforehand with their departments' sites, at
    least those that may cover the company's day): the placement of the moment's day on the company's clock (never the
    server's UTC day) gives the site and its clock, and the day is the moment's on that clock, so a stretch from 00:30 is
    that day's, at a department move too. A person placed nowhere then, or in a department with no site, is on the
    company's clock. Every HR read and write of a moment asks this, or `governed`, its SQL form: the services' reach and
    employment rule, the Attendance page, the board, the people on shift for the alarms."""
    company_day = timezone.localdate(moment, zone_of(None))
    posting = placed_on(placed, company_day)
    site = site_of_posting(posting) if posting is not None else None
    zone = zone_of(site)
    return Governing(posting, site, timezone.localdate(moment, zone), zone, company_day)


def governing(employee, moment):
    """`governing_of` for one person, reading their placement of the company's day."""
    posting = placement_on(employee, timezone.localdate(moment, zone_of(None)))
    return governing_of([posting] if posting is not None else [], moment)


def presence_days(employee, moments):
    """{moment: the day it is a day's work of} for clock-ins of one person (`presence_days_of`)."""
    return presence_days_of({employee.pk: list(moments)})[employee.pk]


def presence_days_of(moments_of):
    """{employee id: {moment: the day it is a day's work of}} for the clock-ins of several people ({employee id: moments}):
    the day of the planned shift running at that moment (a night shift is its first day's past midnight too, `person_now`),
    else the day on the clock that governs it (`governing_of`). THE day of the employment rule, of one clock-in and of all
    a person has, and of the hours worked: placements and plans are read once for all."""
    company = [timezone.localdate(moment, zone_of(None)) for moments in moments_of.values() for moment in moments]
    if not company:
        return {pk: {} for pk in moments_of}
    first, last = min(company) - timedelta(days=2), max(company) + timedelta(days=1)
    all_placed, plans = placements(list(moments_of), first, last), defaultdict(dict)
    for row in ShiftAssignment.objects.filter(employee__in=list(moments_of), day__range=(first, last),
                                              shift__isnull=False).select_related('shift'):
        plans[row.employee_id][row.day] = row.shift
    found = {}
    for pk, moments in moments_of.items():
        placed, plan, days = all_placed[pk], plans[pk], {}
        for moment in moments:
            day = governing_of(placed, moment).day
            before = day - timedelta(days=1)
            if before in plan:
                start, end = clock.span(before, plan[before], zone_of(site_of_day(placed, before)))
                day = before if start <= moment < end else day
            days[moment] = day
        found[pk] = days
    return found


def governed(objects, moment='clock_in', employee='employee'):
    """`objects` (a person's records at a moment) with `governing` in SQL, for a query of many: `company_day`, the day
    the placement is chosen on (whose the record is: hr.scope.stretches reads the reach on it) and `zone_name`, the time
    zone of that placement's site (the company's when there is none: the clock the record is shown on). Subqueries, not
    a query per row; held to `governing` by a test."""
    placement = Posting.objects.filter(scope.covering(OuterRef('company_day')), employee=OuterRef(employee))
    return objects.annotate(company_day=TruncDate(moment, tzinfo=company_zone())).annotate(zone_name=Coalesce(
        Subquery(placement.values('production_department__site__timezone')[:1]),
        Subquery(placement.values('office_department__site__timezone')[:1]),
        Value(settings.COMPANY_TIME_ZONE)))


def typed_moment(employee, typed):
    """The moment a time typed for a person (`typed`, naive, as a site's wall clock shows it) stands for: read on the clock
    that governs it (`governing`), so it is shown again as it was typed. That clock is looked for among the sites of the
    person's placements of that day and the days either side (a move between clocks around midnight); a time no clock
    governs is read on the clock of their placement that day. An hour the clocks skip was never worked and is refused
    (ValidationError); one they show twice is the first of the two (core.dates.first_taken says it)."""
    tried = []
    for day in (typed.date(), typed.date() - timedelta(days=1), typed.date() + timedelta(days=1)):
        zone = zone_of(site_on(employee, day))
        if zone in tried:
            continue
        tried.append(zone)
        try:
            moment = on_clock_or_earlier(typed, zone)
        except ValidationError:                   # not on this clock: perhaps on another of theirs
            continue
        if governing(employee, moment).zone == zone:
            return moment
    return on_clock_or_earlier(typed, tried[0])


@dataclass
class Cell:
    """One person on one day of the week. `visible` is false on the days the viewer does not reach the person on (a
    person who moved), so the cell says nothing; `findings` are the rules' findings for that day."""
    day: date
    visible: bool = True
    assignment: object = None
    holiday: object = None
    on_leave: bool = False
    findings: list = field(default_factory=list)

    @property
    def shift(self):
        return self.assignment.shift if self.assignment is not None else None

    @property
    def is_off(self):
        return self.assignment is not None and self.assignment.shift_id is None

    @property
    def state(self):
        """The one state of the day, which the schedule and the team overview both read: 'leave' on approved leave (a
        planned shift or day off under it is for someone else to cover), else 'shift', 'off' (planned off) or 'none'."""
        if self.on_leave:
            return 'leave'
        if self.shift is not None:
            return 'shift'
        return 'off' if self.is_off else 'none'

    @property
    def blocks(self):
        return any(item.blocks for item in self.findings)

    @property
    def finding_text(self):
        return ' '.join(rules.text(item) for item in self.findings)


@dataclass
class Row:
    employee: object
    department: object
    cells: list
    planned_minutes: int = 0
    week_findings: list = field(default_factory=list)

    @property
    def week_text(self):
        """What the mark beside the week's total says: the sentences of the week's own findings."""
        return ' '.join(rules.text(item) for item in self.week_findings)

    @property
    def planned_hours(self):
        return Decimal(self.planned_minutes) / 60


@dataclass
class Week:
    start: date
    days: list
    rows: list
    shown: int
    total: int
    page: int
    pages: int

    @property
    def end(self):
        return self.days[-1]

    @property
    def notices(self):
        """[(person, when, what)] of every mark on the page, in words: a mark in a cell has room for a sign only, and its
        sentence behind the pointer is not there on a phone or on paper."""
        found = []
        for row in self.rows:
            found += [(row.employee.full_name, weekday_day(cell.day), cell.finding_text) for cell in row.cells if cell.findings]
            found += [(row.employee.full_name, _('the week'), rules.text(item)) for item in row.week_findings]
        return found

    @property
    def previous(self):
        return self.start - timedelta(days=7)

    @property
    def next(self):
        return self.start + timedelta(days=7)


def week(user, week_start, department=None, page=1, per_page=50, query='', realm=None):
    """The roster of the ISO week starting `week_start` (a Monday) for the people `user` may reach, `per_page` of them:
    each person's cell per day (their shift, planned off, a holiday, or nothing planned) and the rules' findings. The
    queries do not depend on the number of people: the employees of the page, their plan from a fortnight either side,
    their placements and the holidays. With a realm (hr.scope), a person shows only on the days they were in it.
    Production › Team and Company › HR read the same week this way.
    The rules read a fortnight either side of the week (the rest and the runs across its border), of the days the viewer
    reaches there too: a finding never tells of a day they do not. Who is listed, and with which department, is by the
    seven days alone."""
    start = rules.monday(week_start)
    days = [start + timedelta(days=n) for n in range(7)]
    window = (days[0] - timedelta(days=WEEK_MARGIN), days[-1] + timedelta(days=WEEK_MARGIN))
    around = scope.visible_days(user, window[0], window[1], realm)      # every day the viewer reaches each person on
    visible = None if around is None else {
        employee_id: shown for employee_id, reached in around.items() if (shown := reached.intersection(days))}
    people = Employee.objects.filter(joined_on__lte=days[-1]).filter(Q(left_on__isnull=True) | Q(left_on__gte=days[0]))
    if visible is not None:
        people = people.filter(pk__in=list(visible))
    if department is not None:
        field_name = units.field_of(department)
        people = people.filter(pk__in=Posting.objects.filter(
            scope.overlapping(days[0], days[-1]), **{field_name: department}).values('employee'))
    if query:
        people = people.filter(person_match(query))
    people = people.select_related('user', 'working_time_group').order_by(*by_name())
    shown = paged(people, per_page, page)
    employees = list(shown.object_list)
    ids = [employee.pk for employee in employees]
    settings = SchedulingSettings.get()
    plan = {}
    people_of = {employee.pk: employee for employee in employees}
    for row in ShiftAssignment.objects.filter(employee__in=ids, day__range=window).select_related('shift'):
        row.employee = people_of[row.employee_id]          # whose plan it is, asked of every cell: not read again
        plan.setdefault(row.employee_id, {})[row.day] = row
    postings = placements(ids, window[0], window[1])
    holidays = leave.holiday_table([days[0]], [days[-1] + timedelta(days=1)])        # the day after: its eve is Sunday
    on_leave = leave.approved_days(ids, window[0], window[1])
    rows = []
    for employee in employees:
        placed = postings.get(employee.pk, [])
        reach = visible.get(employee.pk, set()) if visible is not None else set(days)
        # the department named is that of the first day the viewer reaches the person on, never another team's
        head = placed_on(placed, min(reach) if reach else days[0])
        mine = plan.get(employee.pk, {})
        holiday_of = leave.holidays_on(holidays, placed)
        # only what the viewer reaches goes into the rules, so a finding cannot show a shift of another team's days; each
        # day on the clock of the site the person is placed on that day (planned_shifts)
        planned = planned_shifts({day: assignment.shift for day, assignment in mine.items()
                                  if assignment.shift is not None and (around is None or day in around[employee.pk])},
                                 placed, settings.holiday_eve_from)
        away = on_leave.get(employee.pk, set())
        limits = rules.limits_of(settings, employee.working_time_group)
        found = rules.findings(planned, away, set(holiday_of), limits, [start])
        cells = []
        for day in days:
            cell = Cell(day, visible=day in reach, assignment=mine.get(day) if day in reach else None,
                        holiday=holiday_of.get(day) if day in reach else None, on_leave=day in reach and day in away)
            cell.findings = [item for item in found if item.day == day and day in reach and item.code not in rules.OF_THE_WEEK]
            cells.append(cell)
        total = rules.week_minutes(planned, start, away)      # `planned` holds only the days the viewer reaches
        rows.append(Row(employee, head.department if head is not None else None, cells, total,
                        [item for item in found if item.code in rules.OF_THE_WEEK]))
    return Week(start, days, rows, len(rows), shown.paginator.count, shown.number, shown.paginator.num_pages)


# ---- the crew: what a production worker sees of their colleagues ---------------------------------------------------
@dataclass
class CrewCell:
    """A colleague working on a day: the shift's code, times and tone, and nothing else."""
    day: date
    shift_code: str
    starts_at: object
    ends_at: object
    tone: int


@dataclass
class CrewRow:
    """A colleague's week: their name, the department they share with the viewer, and a cell per day; None where they do not
    work (planned off, on leave, nothing planned, or not in the viewer's department that day: the same empty cell)."""
    name: str
    department: str
    cells: list


@dataclass
class CrewWeek:
    days: list
    rows: list
    placed: bool = True     # the viewer is placed in a production department on a day of the week (else no crew to show)


def crew_week(user, week_start):
    """The week of the viewer's crew (hr.scope.colleagues) for the Crew block of their schedule. Built from plain values, never
    from a plan, a leave request or a punch, so it cannot carry a note, a finding, a leave type, an absence or a number of
    hours, whatever a page does with it; and nothing in it opens a record. In a fixed number of queries."""
    start = rules.monday(week_start)
    days = [start + timedelta(days=n) for n in range(7)]
    if not scope.production_days(user, days[0], days[-1]):
        return CrewWeek(days, [], placed=False)
    crew = scope.colleagues(user, days[0], days[-1])
    if not crew:
        return CrewWeek(days, [])
    people = list(Employee.objects.filter(pk__in=list(crew), joined_on__lte=days[-1]).filter(
        Q(left_on__isnull=True) | Q(left_on__gte=days[0])).select_related('user').order_by(*by_name()))
    ids = [person.pk for person in people]
    plan = {(row.employee_id, row.day): row.shift for row in ShiftAssignment.objects.filter(
        employee__in=ids, day__range=(days[0], days[-1]), shift__isnull=False).select_related('shift')}
    away = leave.approved_days(ids, days[0], days[-1])
    placed = placements(ids, days[0], days[-1])
    rows = []
    for person in people:
        cells = []
        for day in days:
            shift = plan.get((person.pk, day))
            works = day in crew[person.pk] and shift is not None and day not in away.get(person.pk, set())
            cells.append(CrewCell(day, shift.code, shift.starts_at, shift.ends_at, shift.tone) if works else None)
        first = min(crew[person.pk])       # the department they share with the viewer, on the first day they do
        shared = placed_on(placed[person.pk], first)       # a production placement: the crew is of one (scope.colleagues)
        rows.append(CrewRow(person.full_name, shared.production_department.name if shared else '', cells))
    return CrewWeek(days, rows)


# ---- today: who is where ----------------------------------------------------------------------------------------
@dataclass
class BoardRow:
    """One person on today's board: their planned shift (or none: an unplanned presence), the span as instants and their
    standing now."""
    employee: object
    department: object
    shift: object
    span: tuple
    standing: object
    day: date
    zone: object
    open_record: object = None   # the id of the stretch left open, when the state is a forgotten clock-out
    close_url: str = ''          # where the viewer closes it, when they may correct this person's attendance (the view)
    said_left: object = None     # when the person says they left (`said_left`), and where the viewer closes it with that
    confirm_url: str = ''

    @property
    def state(self):
        return self.standing.state

    @property
    def unscheduled(self):
        return self.shift is None and self.span is None


@dataclass(frozen=True)
class Tile:
    key: str            # upcoming, here, not_in, absent, on_leave, done, forgotten
    count: int


# The tiles of the people planned today, each such person in exactly one, so they add up to Planned today; Here now is the
# present and the late (the late are said in it). A forgotten clock-out (rules.forgotten) is a tile of its own, never
# Here now: the page shows it when someone is in it.
TILES = (('upcoming', (rules.UPCOMING,)), ('here', (rules.PRESENT, rules.LATE)), ('not_in', (rules.NOT_IN,)),
         ('absent', (rules.ABSENT,)), ('on_leave', (rules.ON_LEAVE,)), ('done', (rules.DONE,)),
         ('forgotten', (rules.FORGOTTEN,)))


@dataclass
class Board:
    rows: list
    counts: dict           # {state: people planned today in it}
    planned: int
    moment: object
    unplanned: int = 0     # people here now without a plan: listed, counted apart ("Here, not planned")
    unplanned_done: int = 0  # people who came without a plan and clocked out again: listed, not on site
    on_site: int = 0       # every open clock-in on the farm, whoever looks (the muster count: a number, no names)
    muster_sites: tuple = ()  # (site name, open clock-ins) of every site someone is on (`muster`)
    forgotten_open: int = 0   # of them, the forgotten clock-outs (open longer than the setting): counted, and said apart
    forgotten_after_hours: int = 0   # the setting they were judged by, for the sentence
    unplanned_forgotten: int = 0     # people with a forgotten clock-out and no plan today: listed, in no other figure

    def count(self, state):
        return self.counts.get(state, 0)

    @property
    def split_sites(self):
        """`muster_sites` for a line under the on-site figure: nothing when one site holds them all, which would only repeat
        the figure (people who are placed nowhere are said)."""
        one = len(self.muster_sites) == 1 and self.muster_sites[0][0] != _('Not placed')
        return () if one else self.muster_sites

    @property
    def tiles(self):
        return [Tile(key, sum(self.count(state) for state in states)) for key, states in TILES]

    @property
    def here(self):
        return self.count(rules.PRESENT) + self.count(rules.LATE)

    @property
    def late(self):
        return self.count(rules.LATE)


def current_shift(plan, employee_id, today, zone, moment, zone_before=None):
    """The shift a person's plan has running or ahead at `moment`: (shift, its span, its day) of the night that began
    yesterday while it is still running, else of the shift that starts today; None when neither is planned. `plan` is
    {(employee id, day): ShiftAssignment}; `zone` the clock of today, `zone_before` that of yesterday (the same one when
    not given). `Now` is the one reader."""
    options = {}
    for day, clock_of_day in ((today - timedelta(days=1), zone_before or zone), (today, zone)):
        cell = plan.get((employee_id, day))
        if cell is not None and cell.shift is not None:
            options[day] = (cell.shift, clock.span(day, cell.shift, clock_of_day), day)
    yesterday = options.get(today - timedelta(days=1))
    return yesterday if yesterday is not None and yesterday[1][1] > moment else options.get(today)


@dataclass(frozen=True)
class Now:
    """What a person's records say of them at a moment (`person_now`): the placement, site, day and clock that govern it, the
    shift running or ahead with its span and its day, whether they are on approved leave for it, and whether their
    employment is over (`gone`)."""
    governs: Governing
    shift: object
    span: tuple
    day: date
    on_leave: bool
    gone: bool


def person_now(employee, placed, plan, away, moment):
    """THE rule of who is on duty at `moment`, of the board and of `DutyRoster` (so of who an alarm for the people on shift
    reaches). A shift belongs to the day it starts on, past midnight too, as the rules of the plan and the schedule judge
    it (hr.rules.findings, `planned_shifts`): the night begun yesterday is read on yesterday's clock and with yesterday's
    leave, so the last night before a holiday is worked and a night given to someone else stays theirs. A person past
    their last day has nothing but the night begun on it, still governed by the placement that ended with that day.
    `placed`, `plan` and `away` are read from the day before the first day any site's clock reads now."""
    governs = governing_of(placed, moment)
    if governs.posting is None and employee.left_on is not None:
        posting = placed_on(placed, employee.left_on)
        if posting is not None:
            site = site_of_posting(posting)
            zone = zone_of(site)
            governs = Governing(posting, site, timezone.localdate(moment, zone), zone, governs.company_day)
    today = governs.day
    before = placed_on(placed, today - timedelta(days=1))
    chosen = current_shift(plan, employee.pk, today, governs.zone, moment,
                           zone_of(site_of_posting(before)) if before is not None else None)
    shift, span, day = chosen if chosen is not None else (None, None, today)
    gone = employee.left_on is not None and today > employee.left_on
    return Now(governs, shift, span, day, day in away.get(employee.pk, set()), gone)


def _on_duty_reads(employees, low, high):
    """What `person_now` reads for `employees`, from the day before `low` (the night begun then) to `high`: their placements,
    their plan and their days of approved leave, one query each."""
    ids = [employee.pk for employee in employees]
    since = low - timedelta(days=1)
    plan = {(row.employee_id, row.day): row for row in ShiftAssignment.objects.filter(
        employee__in=ids, day__range=(since, high)).select_related('shift')}
    return placements(ids, since, high), plan, leave.approved_days(ids, since, high)


def on_shift(moment=None):
    """The ids of the active accounts whose planned shift runs at `moment` on their site's clock, not on approved leave for
    that shift: who an alarm for the people on shift reaches (alarms/routing.py). `DutyRoster` is the reader; people without
    an account are never in it. In a fixed number of queries whatever the number of people."""
    moment = moment or timezone.now()
    return DutyRoster(moment, people=Employee.objects.filter(user__is_active=True)).on_shift(moment)


# What the plan says of a person at a moment (`DutyRow.plan`), exactly one of them: their shift runs; they have approved leave
# for the day (of that shift); their shift is at other hours (`span`); a day off is planned; nothing at all is planned.
ON, LEAVE, OTHER_HOURS, OFF, NO_PLAN = 'on', 'on_leave', 'other_hours', 'off', 'no_plan'
# Whether they are here (`DutyRow.presence`): clocked in, not clocked in, or clocked in so long ago that nobody knows
# (rules.forgotten). None at a coming moment: no clock says it yet.
IN, OUT, FORGOTTEN = 'in', 'out', rules.FORGOTTEN


@dataclass(frozen=True)
class DutyRow:
    """What is known of one person at a moment (`DutyRoster.at`): what the plan says, the shift with its (start, end) and the
    day it belongs to when there is one, where they work (`posting`: that of the running shift's day, so a night stays at the
    site it was begun on), and whether they are here (`presence`, `since`: the clock-in it is read from)."""
    employee: object
    plan: str
    shift: object
    span: tuple
    day: date
    posting: object
    presence: str | None = None
    since: object = None
    said_left: object = None      # of a forgotten clock-out, when they say they left: read by `on_site` alone
    left_at: object = None        # of who is out while their shift runs, when they clocked out of it: read by `on_site` alone

    @property
    def on_shift(self):
        return self.plan == ON

    @property
    def site(self):
        return site_of_posting(self.posting) if self.posting is not None else None

    @property
    def department(self):
        return self.posting.department if self.posting is not None else None


@dataclass(frozen=True)
class Gap:
    """A stretch in which none of the people asked is on shift. `no_plan`: nothing at all is planned for any of them on its
    days, neither a shift nor a day off: the plan is not made yet, which is not the same as a night left empty."""
    start: object
    end: object
    no_plan: bool


class DutyRoster:
    """THE reader of who is on shift, now or at a coming moment, and where: read once for every moment from `since` to
    `until` (now, and that moment alone), then asked without a query for the plan. `person_now` is its rule, as the board's: a
    shift belongs to the day it starts on, past midnight too, and runs on that day's clock and leave; its hours are real
    hours, so a night the clocks change is 7 or 9 hours long. `people`: a queryset of employees to ask about; everybody by
    default.

    It says what the plan and the clock-ins say and no more: a shift that runs is not a person who came (`presence` is), a
    person who did not clock in is `OUT` even if they stand at the tank, and of a coming moment only the plan of today is
    known. Of everybody asked about, `on_shift` names the accounts, `at` says the reason one is not, `gaps` when there is
    nobody. It knows no viewer: a page that shows names asks its reader's right and reach first (hr.scope)."""

    def __init__(self, since=None, until=None, people=None):
        self.since = since or timezone.now()
        self.until = until or self.since
        self._zones = {each.zone for each in clocks(self.since)}
        low, high = self._days(self.since)[0], self._days(self.until)[1]
        still_in = AttendanceRecord.objects.filter(employee=OuterRef('pk'), clock_out__isnull=True)
        # a person whose last day was yesterday may still be in the night begun on it, and one who left long ago clocked in
        self.people = list((Employee.objects.all() if people is None else people).filter(
            Q(joined_on__lte=high) & (Q(left_on__isnull=True) | Q(left_on__gte=low - timedelta(days=1))) | Exists(still_in))
            .select_related('user').order_by(*by_name()))
        self._placed, self._plan, self._away = _on_duty_reads(self.people, low, high)
        self._known = {}

    def _days(self, moment):
        """The first and the last day the sites' clocks read at `moment`."""
        days = [timezone.localdate(moment, zone) for zone in self._zones]
        return min(days), max(days)

    def _now(self, person, moment):
        return person_now(person, self._placed.get(person.pk, []), self._plan, self._away, moment)

    def _planned(self, moment):
        """[DutyRow] of everybody employed at `moment`, without their presence."""
        if not self.since <= moment <= self.until:
            raise ValueError(f'{moment} is outside the time this roster was read for: {self.since} to {self.until}')
        if moment not in self._known:
            low, high = self._days(moment)
            found = []
            for person in self.people:
                if person.joined_on > high or (person.left_on is not None and person.left_on < low - timedelta(days=1)):
                    continue
                now = self._now(person, moment)
                runs = now.span is not None and now.span[0] <= moment < now.span[1]
                if now.gone and not runs:
                    continue                           # their last day is over, and the night begun on it too
                if now.on_leave:
                    says = LEAVE
                elif now.span is not None:
                    says = ON if runs else OTHER_HOURS
                else:
                    says = OFF if (person.pk, now.day) in self._plan else NO_PLAN
                begun_at = placed_on(self._placed.get(person.pk, []), now.day) if runs else None
                found.append(DutyRow(person, says, now.shift, now.span, now.day, begun_at or now.governs.posting))
            self._known[moment] = found
        return self._known[moment]

    def on_shift(self, moment=None):
        """The ids of the active accounts on shift at `moment`."""
        return {each.employee.user_id for each in self._planned(moment or self.since)
                if each.on_shift and each.employee.user_id is not None and each.employee.user.is_active}

    def at(self, moment=None, site=None, department=None):
        """[DutyRow] at `moment`, by name: everybody employed then, and last whoever is clocked in though they are not (any
        more); at one `site` or in one `department` when given. A person placed nowhere, or in a department without a site,
        is at no site: only a caller that asks without one finds them. At most two queries, for who is clocked in."""
        moment = moment or self.since
        found = self._planned(moment)
        if moment <= timezone.now():                   # of a coming moment the plan is all there is
            inside, listed = self._inside(moment), {each.employee.pk for each in found}
            found = [replace(each, **inside.get(each.employee.pk, {'presence': OUT})) for each in found]
            gone = [(person, self._now(person, moment).governs) for person in self.people
                    if person.pk in inside and person.pk not in listed]
            found += [DutyRow(person, NO_PLAN, None, None, governs.day, governs.posting, **inside[person.pk])
                      for person, governs in gone]
        return [each for each in found if (site is None or each.site == site)
                and (department is None or each.department == department)]

    def _inside(self, moment):
        """{employee id: their presence and since when} of the stretches open at `moment`."""
        limit = SchedulingSettings.get().forgotten_after_hours
        return {record.employee_id: {'presence': FORGOTTEN if rules.forgotten(record.clock_in, record.clock_out, moment, limit)
                                     else IN, 'since': record.clock_in}
                for record in AttendanceRecord.objects.filter(
                    Q(clock_out__isnull=True) | Q(clock_out__gt=moment), clock_in__lte=moment,
                    employee__in=[person.pk for person in self.people])}

    def gaps(self, accounts):
        """[Gap] from `since` to `until`, in order: when none of `accounts` (ids) is on shift, to the minute a shift ends or
        begins. An account no row of `at` names has no person employed in HR and is never on shift. Without a query."""
        accounts, found = set(accounts), []
        moments = self._changes()
        for moment, end in zip(moments, [*moments[1:], self.until]):
            if moment == end or accounts & self.on_shift(moment):
                continue
            no_plan = all(each.plan == NO_PLAN for each in self._planned(moment) if each.employee.user_id in accounts)
            if found and found[-1].end == moment and found[-1].no_plan == no_plan:
                found[-1] = replace(found[-1], end=end)
            else:
                found.append(Gap(moment, end, no_plan))
        return found

    def _changes(self):
        """The moments, `since` first, at which an answer may become another: a shift begins or ends, or a day does on one of
        the clocks (the plan, the leave, the placement and the employment go by days). Between two of them nothing changes."""
        found = {self.since}
        zones = self._zones
        for (_employee, day), cell in self._plan.items():
            if cell.shift is not None:
                found.update(moment for zone in zones for moment in clock.span(day, cell.shift, zone))
        day, last = self._days(self.since)[0], self._days(self.until)[1]
        while day <= last:
            found.update(clock.start_of_day(day, zone) for zone in zones)
            day += timedelta(days=1)
        return sorted(moment for moment in found if self.since <= moment <= self.until)


def _on_the_board(user, low, high, realm):
    """The people today's board may list: those `user` reaches today, and those whose last day was yesterday (or is today
    somewhere, the placement ending with it) reached on that day, the day of the night they may still be in."""
    listed = Q(pk__in=scope.team(user, high, realm).filter(joined_on__lte=high).filter(
        Q(left_on__isnull=True) | Q(left_on__gte=low)).values('pk'))
    day = low - timedelta(days=1)
    while day < high:
        listed |= Q(left_on=day, pk__in=scope.team(user, day, realm).values('pk'))
        day += timedelta(days=1)
    return Employee.objects.filter(listed)


def board(user, moment=None, realm=None):
    """Who is where now, for the people `user` may reach: each person's planned shift today (or the night shift that began
    yesterday and is still running), their punches, their leave for that shift (`person_now`), and the state worked out from
    them (rules.status) on their site's clock. A person past their last day is listed while the night begun on it runs, or
    while their clock-in is open. People planned off, on a holiday or with nothing planned are not listed, unless they are there all the
    same. In a fixed number of queries whatever the number of people. With a realm, only the people in it today.
    Closed stretches are read from two days back; an open clock-in whatever its age: one open longer than HR's limit
    (SchedulingSettings.forgotten_after_hours) is a forgotten clock-out (rules.forgotten), a state of its own with the
    stretch a lead closes on the Attendance page: listed planned or not, never counted as here or done.
    Somebody with nothing planned today is listed for the work of today: a stretch that ended before it is not theirs.
    `on_site` is the muster count: every open clock-in on the farm whoever looks, a number only (no names past the team);
    it keeps the forgotten ones (one may be a person back at work who could not clock in) and says how many they are."""
    moment = moment or timezone.now()
    clocks_now = clocks(moment)            # the days the sites' clocks read now: the placements and the plan to read
    low, high = min(c.today for c in clocks_now), max(c.today for c in clocks_now)
    hr_settings = SchedulingSettings.get()
    people = list(_on_the_board(user, low, high, realm).select_related('user').order_by(*by_name()))
    ids = [employee.pk for employee in people]
    placed, plan, away = _on_duty_reads(people, low, high)
    punches = defaultdict(list)
    for record in AttendanceRecord.objects.filter(Q(clock_in__gte=moment - timedelta(days=2)) | Q(clock_out__isnull=True),
                                                  employee__in=ids, clock_in__lte=moment):
        punches[record.employee_id].append(record)
    rows = []
    counts = defaultdict(int)
    planned = unplanned = unplanned_done = unplanned_forgotten = 0
    for employee in people:
        now = person_now(employee, placed.get(employee.pk, []), plan, away, moment)
        head, zone, shift, span, day = now.governs.posting, now.governs.zone, now.shift, now.span, now.day
        mine = [(record.clock_in, record.clock_out) for record in punches.get(employee.pk, [])]
        if span is None:
            # nothing planned today: work that ended before today is yesterday's; past the last day, only while still in
            mine = [punch for punch in mine if punch[1] is None
                    or (not now.gone and timezone.localdate(punch[1], zone) >= now.governs.day)]
        standing = rules.status(span, mine, now.on_leave, moment, shift.grace_minutes if shift else 0,
                                hr_settings.absent_after_minutes, hr_settings.punch_window_minutes,
                                hr_settings.forgotten_after_hours)
        if standing is None or (span is None and standing.state == rules.ON_LEAVE):
            continue                       # nothing planned and not there: on leave or not, nobody is expected (a person
                                           # who clocked in is present, rules.status: the headcount lists them)
        left_open = standing.state == rules.FORGOTTEN
        open_record = None
        if left_open:
            open_record = next(record.pk for record in punches[employee.pk] if record.clock_out is None)
        rows.append(BoardRow(employee, head.department if head is not None else None, shift, span, standing, day, zone,
                             open_record))
        if span is not None:
            counts[standing.state] += 1
            planned += 1
        elif left_open:
            unplanned_forgotten += 1
        elif standing.state == rules.DONE:
            unplanned_done += 1
        else:
            unplanned += 1
    given = said_left([row.employee.pk for row in rows if row.open_record is not None])
    for row in rows:
        row.said_left = given.get(row.employee.pk)
    on_site, muster_sites, forgotten_open = muster(moment, hr_settings.forgotten_after_hours)
    return Board(rows, dict(counts), planned, moment, unplanned, unplanned_done, on_site, muster_sites, forgotten_open,
                 hr_settings.forgotten_after_hours, unplanned_forgotten)


def said_left(employee_ids):
    """{employee id: when they say they left} of the people with a forgotten clock-out who have given a time nobody has closed
    it with yet (ClockOutProposal). It is what they say, never a clock-out: no figure and no state is read from it."""
    if not employee_ids:
        return {}
    return dict(ClockOutProposal.objects.filter(
        record__employee__in=employee_ids, record__clock_out__isnull=True, record__is_deleted=False).values_list(
        'record__employee_id', 'left_at'))


def muster(moment, forgotten_after_hours):
    """(every open clock-in on the farm at `moment`, ((site name, count), ...) of every site someone is on, one or more, how
    many of them are forgotten clock-outs, rules.forgotten): the emergency headcount, whoever looks, so never names. A forgotten
    one is still counted: the count must never miss a person who is there. Counted from the rows the list by name shows
    (`on_site`), so the two cannot disagree: who is in, and the site they are at, are `DutyRoster`'s."""
    here = [each for each in DutyRoster(moment, people=Employee.all_objects.filter(_still_in(moment))).at() if _here(each)]
    by_site = defaultdict(int)
    for each in here:
        by_site[_site_name(each)] += 1
    return len(here), tuple(sorted(by_site.items())), sum(1 for each in here
                                      if rules.forgotten(each.since, None, moment, forgotten_after_hours))


def _still_in(moment):
    """Employees with a clock-in open at `moment`, whatever became of their own record: nobody who is in is ever missed."""
    return Exists(AttendanceRecord.objects.filter(employee=OuterRef('pk'), clock_out__isnull=True, clock_in__lte=moment))


def _here(row):
    return row.presence in (IN, FORGOTTEN)


def _site_name(row):
    return row.site.name if row.site is not None else _('Not placed')


# The right to every name on the evacuation list; without it a person reads the names they may read elsewhere: of the people
# they reach (hr.scope), for who reads the attendance or the shift schedule.
EVERY_NAME = 'hr.on_site_attendancerecord'
READS_PEOPLE = ('hr.view_attendancerecord', 'hr.view_shiftassignment')     # either opens the list
REACHES_EVERY_NAME = (EVERY_NAME, scope.ALL)                               # and either of these gives every name on it
READERS_NAMED = 3                  # who can read every name is said by name up to so many, else as a number


def reads_every_name(user):
    """Whether `user` reads the name of everybody on the list for an evacuation: THE rule, of the list (`on_site`) and of who is
    said to be able to (`every_name_readers`). A right that opens the list, and Names on site or Everyone's reach."""
    return (any(user.has_perm(each) for each in READS_PEOPLE)
            and any(user.has_perm(each) for each in REACHES_EVERY_NAME))


def every_name_readers(day=None):
    """The accounts beside the platform admins that `reads_every_name` holds for and that can be here to do it on `day` (the
    company's today): active, with a password set (an invitation nobody took up reads nothing), and not of a person whose
    employment has not begun or is over: their account stays (hr.services.leave_company). Worked out when it is asked and
    never stored, so the last one who leaves, is made inactive or loses the role is missed at once."""
    day = day or site_today(None)
    held = [reduce(or_, (Q(pk__in=who_can(*right.split('.')).values('pk')) for right in rights))
            for rights in (READS_PEOPLE, REACHES_EVERY_NAME)]
    away = Employee.objects.filter(Q(joined_on__gt=day) | Q(left_on__lt=day), user=OuterRef('pk'))
    return (get_user_model().objects.filter(*held, ~Exists(away), is_superuser=False)
            .exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX).order_by('first_name', 'last_name', 'username'))


@dataclass(frozen=True)
class SitePeople:
    """One site of the evacuation list (`on_site`): who is clocked in, and whose shift runs though they are not. By name the
    ones the viewer may read ([DutyRow]), the others as a number: never left out without a word."""
    name: str
    zone: object               # the site's clock; the company's for the people placed at no site
    here: list
    here_unnamed: int
    not_in: list
    not_in_unnamed: int

    @property
    def count(self):
        return len(self.here) + self.here_unnamed

    @property
    def not_in_count(self):
        return len(self.not_in) + self.not_in_unnamed


@dataclass(frozen=True)
class OnSite:
    moment: object
    zone: object               # the company's clock, which the list's own time is said on
    sites: list                # [SitePeople] by name, the people placed at no site last
    every_name: bool           # the viewer reads every name (`reads_every_name`)
    readers: int               # how many others than the platform admins do (`every_name_readers`): 0 is said, loudly
    reader_names: list         # who they are, for a viewer who reads a part and may read a colleague's name; [] else

    @property
    def count(self):
        return sum(site.count for site in self.sites)

    @property
    def unnamed(self):
        return sum(site.here_unnamed + site.not_in_unnamed for site in self.sites)


def on_site(user, moment=None):
    """Who is on site at `moment`, site by site, for an evacuation: the people the count of On site now counts (`muster`), and
    beside them the people planned now who are not clocked in, of whom nobody knows. Everybody of the farm, whichever panel it
    is opened from: a list that left some out would be read as whole. The names are those of the board's people (whom the
    viewer reaches today, `_on_the_board`), or every one (`reads_every_name`). Who reads a part is told whom to ask for the
    rest; who reads no colleague's name (a person from outside, alone on their list) is told how many there are."""
    moment = moment or timezone.now()
    roster = DutyRoster(moment, people=Employee.all_objects.filter(Q(is_deleted=False) | _still_in(moment)))
    every_name = reads_every_name(user)
    named, colleague = set(), False
    readers = list(every_name_readers(timezone.localdate(moment, zone_of(None))))
    if not every_name and any(user.has_perm(permission) for permission in READS_PEOPLE):
        low, high = roster._days(moment)
        people = dict(_on_the_board(user, low, high, None).values_list('pk', 'user'))
        named, colleague = set(people), any(account != user.pk for account in people.values()) or _reads_a_crew(user, high)
    sites = {}
    for each in roster.at():
        if _here(each) or (each.on_shift and each.presence == OUT):
            sites.setdefault((each.site is None, _site_name(each)), []).append(each)

    def split(rows):
        shown = [each for each in rows if every_name or each.employee.pk in named]
        return shown, len(rows) - len(shown)
    given = said_left([each.employee.pk for rows in sites.values() for each in rows
                       if each.presence == FORGOTTEN and (every_name or each.employee.pk in named)])
    gone = _clocked_out(split([each for rows in sites.values() for each in rows if not _here(each)])[0], moment)
    found = []
    for (_nowhere, name), rows in sorted(sites.items(), key=lambda each: each[0]):
        here = sorted((replace(each, said_left=given.get(each.employee.pk)) for each in rows if _here(each)),
                      key=lambda each: each.presence == FORGOTTEN)
        away = [replace(each, left_at=gone.get(each.employee.pk)) for each in rows if not _here(each)]
        found.append(SitePeople(name, zone_of(rows[0].site), *split(here), *split(away)))
    return OnSite(moment, zone_of(None), found, every_name, len(readers),
                  [person_name(each) for each in readers] if colleague and len(readers) <= READERS_NAMED else [])


def _clocked_out(rows, moment):
    """{employee id: when they last clocked out of the shift that runs} of `rows`, people on shift who are not clocked in: they
    came and went, which is not the same as never seen. They stay on the list, since who went out and came back unrecorded is
    the one it is for."""
    starts = {each.employee.pk: each.span[0] for each in rows}
    found = AttendanceRecord.objects.filter(employee__in=starts, clock_out__lte=moment, clock_out__gt=min(starts.values())) \
        .order_by('clock_out').values_list('employee_id', 'clock_out') if starts else ()
    return {person: left for person, left in found if left > starts[person]}


def _reads_a_crew(user, day):
    """Whether the viewer reads the names of the people beside them on `day` on the Shift schedule (its Crew block)."""
    return (user.has_perm('hr.view_shiftassignment') and user.has_perm(scope.CREW) and bool(scope.colleagues(user, day, day)))


# ---- the team overview and the organisation chart -------------------------------------------------------------------
@dataclass
class OverviewRow:
    """One person's week in numbers: days working, planned off and on leave, the planned minutes and how they stand against
    the person's own ordinary week (their working time group's, else the company's). For hours averaged over several weeks
    it is the average that is compared (`average_minutes`, over the `averaged` weeks of the period that have a plan)."""
    employee: object
    department: object
    working: int
    off: int
    leave: int
    planned_minutes: int
    over_minutes: int      # planned (or averaged) minutes above the person's ordinary week (negative: below it)
    standard_minutes: int = 0
    average_minutes: int | None = None      # None: the hours are not averaged
    averaged: int = 0
    averaging_weeks: int = 1

    @property
    def planned_hours(self):
        return Decimal(self.planned_minutes) / 60

    @property
    def over(self):
        return self.over_minutes > 0

    @property
    def standard_hours(self):
        return Decimal(self.standard_minutes) / 60

    @property
    def average_hours(self):
        return None if self.average_minutes is None else Decimal(self.average_minutes) / 60


@dataclass
class Overview:
    week: object
    rows: list
    footer: list           # per day: {'working': n, 'off': n, 'leave': n}, over the people shown
    standard_minutes: int

    @property
    def standard_hours(self):
        return Decimal(self.standard_minutes) / 60


def overview(user, week_start, department=None, page=1, per_page=50, query='', realm=None):
    """The week of the viewer's people as numbers: per person the days working, off and on leave and the planned hours against
    the person's ordinary week; per day how many work, are off or are away. Everything comes from `week` (the same cells, the
    same scope), so the two pages cannot disagree, and nothing is stored."""
    plan = week(user, week_start, department, page, per_page, query, realm)
    limits = SchedulingSettings.get()
    standard = limits.standard_week_minutes
    averages = _averages(user, [row.employee for row in plan.rows], plan.start, realm)
    footer = [{'working': 0, 'off': 0, 'leave': 0} for _day in plan.days]
    rows = []
    for row in plan.rows:
        working = off = away = 0
        for index, cell in enumerate(row.cells):
            if not cell.visible:
                continue
            if cell.state == 'leave':
                away += 1
                footer[index]['leave'] += 1
            elif cell.state == 'shift':
                working += 1
                footer[index]['working'] += 1
            elif cell.state == 'off':
                off += 1
                footer[index]['off'] += 1
        own = rules.limits_of(limits, row.employee.working_time_group)
        average, weeks = averages.get(row.employee.pk, (None, 0))
        compared = row.planned_minutes if average is None else average
        rows.append(OverviewRow(row.employee, row.department, working, off, away, row.planned_minutes,
                                compared - own.standard_week_minutes, own.standard_week_minutes, average, weeks,
                                own.averaging_weeks))
    return Overview(plan, rows, footer, standard)


def _averages(user, employees, start, realm):
    """{employee id: (planned minutes a week, over how many weeks)} for the people whose working time group averages their
    hours: over the group's period up to and including the week from `start`, a week with nothing planned left out (a
    period that reaches before the person's first plan is not a short week). Only the days the viewer reaches, approved
    leave out of the hours, as in `week`."""
    periods = {employee.pk: employee.working_time_group.averaging_weeks for employee in employees
               if employee.working_time_group is not None and employee.working_time_group.averaging_weeks > 1}
    if not periods:
        return {}
    first, last = start - timedelta(weeks=max(periods.values()) - 1), start + timedelta(days=6)
    reach = scope.visible_days(user, first, last, realm)
    plans = {pk: {} for pk in periods}
    for row in ShiftAssignment.objects.filter(employee__in=list(periods), day__range=(first, last),
                                              shift__isnull=False).select_related('shift'):
        if reach is None or row.day in reach.get(row.employee_id, ()):
            plans[row.employee_id][row.day] = row.shift
    placed, away = placements(list(periods), first, last), leave.approved_days(list(periods), first, last)
    found = {}
    for pk, weeks in periods.items():
        planned = planned_shifts(plans[pk], placed[pk])
        totals = [rules.week_minutes(planned, week, away.get(pk, set()))
                  for week in {rules.monday(item.day) for item in planned} if week >= start - timedelta(weeks=weeks - 1)]
        found[pk] = (round(sum(totals) / len(totals)) if totals else 0, len(totals))
    return found


# ---- the hours worked ----------------------------------------------------------------------------------------------
@dataclass
class HoursWeek:
    """One person's week of presence: the minutes between clock-in and clock-out of its closed stretches. A stretch still
    open has no time yet and a forgotten clock-out never had one: they are counted beside the minutes, never in them."""
    start: date
    minutes: int = 0
    stretches: int = 0
    open: int = 0
    forgotten: int = 0

    @property
    def hours(self):
        return Decimal(self.minutes) / 60

    @property
    def complete(self):
        return not self.open and not self.forgotten


@dataclass
class HoursRow:
    employee: object
    weeks: list

    @property
    def total(self):
        """The period's sum, as a week is: with what is open or forgotten in it."""
        return HoursWeek(self.weeks[0].start, sum(week.minutes for week in self.weeks),
                         sum(week.stretches for week in self.weeks), sum(week.open for week in self.weeks),
                         sum(week.forgotten for week in self.weeks))


@dataclass
class Hours:
    weeks: list            # the Mondays
    last: date
    rows: list
    total: int
    page: int
    pages: int


def hours_worked(user, first, last, query='', page=1, per_page=50, realm=None):
    """The hours each person was present, a week at a time (the Working Environment Act § 10-7 asks for an overview of what
    each employee has worked), over the whole weeks from the one of `first` to the one of `last`: from the closed stretches
    the viewer reaches (hr.scope.stretches, as the Attendance page), each in the week of the day it is a day's work of
    (`presence_days_of`: a night begun on Sunday is Sunday's). Nothing is stored and breaks are not taken off: a stretch does
    not say whether one was held. `per_page` None: everyone, for the file."""
    first, last = rules.monday(first), rules.monday(last) + timedelta(days=6)
    zone, now = zone_of(None), timezone.now()
    # a day either side: the day a stretch belongs to is the site's or the shift's, not the company's
    records = scope.stretches(user, governed(AttendanceRecord.objects.filter(
        clock_in__gte=clock.start_of_day(first - timedelta(days=1), zone),
        clock_in__lt=clock.start_of_day(last + timedelta(days=3), zone))), realm)
    if query:
        records = records.filter(person_match(query, 'employee__'))
    people = Employee.objects.filter(pk__in=records.values('employee')).select_related('user').order_by(*by_name())
    shown = paged(people, per_page or max(people.count(), 1), page)
    limit, mondays = SchedulingSettings.get().forgotten_after_hours, [
        first + timedelta(weeks=n) for n in range((last - first).days // 7 + 1)]
    stretches = defaultdict(list)
    for pk, start, end in records.filter(employee__in=[person.pk for person in shown]).values_list(
            'employee', 'clock_in', 'clock_out'):
        stretches[pk].append((start, end))
    days = presence_days_of({pk: [start for start, _end in found] for pk, found in stretches.items()})
    rows = []
    for person in shown:
        weeks = {monday: HoursWeek(monday) for monday in mondays}
        for start, end in stretches[person.pk]:
            week = weeks.get(rules.monday(days[person.pk][start]))
            if week is None:
                continue
            week.stretches += 1
            if end is not None:
                week.minutes += clock.minutes(start, end)
            elif rules.forgotten(start, end, now, limit):
                week.forgotten += 1
            else:
                week.open += 1
        rows.append(HoursRow(person, list(weeks.values())))
    return Hours(mondays, last, rows, shown.paginator.count, shown.number, shown.paginator.num_pages)


PRODUCTION_ROOT = 'production_root'
PEOPLE_READER = 'hr.view_employee'     # who may read people at all; names and titles on the chart are for them only


@dataclass
class Person:
    """A card under a department's box: a person placed in it today whom the viewer may reach."""
    name: str
    title: str


@dataclass
class Node:
    """One box of the organisation chart: the company, a site, a department, or Company's one Production box (computed
    here, never a row, so there is nothing to delete). `direct` are the people placed in it, `total` those in it and below
    it, as far as the viewer may count them."""
    kind: str                  # company, site, production, office, production_root
    label: str
    obj: object = None
    manager: object = None
    direct: int = 0
    total: int = 0
    children: list = field(default_factory=list)
    unplaced: int = 0          # of the company (the root): people placed in no department, in no box (`unplaced`)
    people: list = field(default_factory=list)     # [Person], a department's only; empty for who may not read people
    manager_title: str = ''                         # the manager's placement title today, for who may read people


def chart_people(user, realm, day):
    """({(kind, department id): [Person]}, {(user id, kind, department id) or (user id, None, None): title}): the people
    placed in each department on `day` among those `user` may reach in `realm` (the scope of head_counts, so the cards are
    the count), sorted by name, and every placement title of a department manager that day. Two queries,
    and none for a viewer who may not read people."""
    if not user.has_perm(PEOPLE_READER):
        return {}, {}
    people = defaultdict(list)
    placed = (Posting.objects.filter(scope.covering(day), employee__in=scope.team(user, day, realm).values('pk'))
              .select_related('employee__user').order_by(*by_name('employee__')))
    for posting in placed:
        kind = PRODUCTION if posting.production_department_id else OFFICE
        department = posting.production_department_id or posting.office_department_id
        people[(kind, department)].append(Person(posting.employee.full_name, posting.title))
    titles = {}
    managers = Q(employee__user__in=ProductionDepartment.objects.values('manager')) | Q(
        employee__user__in=OfficeDepartment.objects.values('manager'))
    for row in (Posting.objects.filter(managers, scope.covering(day)).exclude(title='')
                .values('employee__user', 'production_department', 'office_department', 'title').order_by('pk')):
        kind = PRODUCTION if row['production_department'] else OFFICE
        titles[(row['employee__user'], kind, row['production_department'] or row['office_department'])] = row['title']
        titles.setdefault((row['employee__user'], None, None), row['title'])
    return people, titles


def manager_title(titles, kind, department):
    """The manager's title: their placement in this department, else any placement of theirs today; '' without one."""
    if department.manager_id is None:
        return ''
    return titles.get((department.manager_id, kind, department.pk)) or titles.get((department.manager_id, None, None), '')


def org_tree(user, realm):
    """The company as a tree for a person to read, as each panel shows it, counted among the people the viewer may reach.
    Production (Production › Team): the sites with their production departments, each with its manager (and title) and,
    for a viewer who may read people, the people placed in it whom they may reach (chart_people). Office (Company ›
    HR): the office departments by their parents, then one Production box with the production people the viewer may count,
    there even with no production department: under the top department when the company has exactly one, beside the top
    departments otherwise. Server-drawn nested lists; no layout algorithm and no script."""
    counts = head_counts(user, realm=realm)
    people, titles = chart_people(user, realm, site_today(None))
    root = Node('company', '')
    if realm == PRODUCTION:
        sites = {}
        for department in ProductionDepartment.objects.select_related('site', 'manager').order_by('name'):
            sites.setdefault(department.site, []).append(department)
        for site in sorted(sites, key=lambda item: (item is None, item.name if item else '')):
            node = Node('site', site.name if site else '', site)
            for department in sites[site]:
                direct = counts.get((PRODUCTION, department.pk), 0)
                node.children.append(Node(PRODUCTION, department.name, department, department.manager, direct, direct,
                                          people=people.get((PRODUCTION, department.pk), []),
                                          manager_title=manager_title(titles, PRODUCTION, department)))
            node.total = sum(child.total for child in node.children)
            root.children.append(node)
    else:
        offices = list(OfficeDepartment.objects.select_related('site', 'manager').order_by('name'))
        by_parent = defaultdict(list)
        for department in offices:
            by_parent[department.parent_id].append(department)

        def build(department):
            direct = counts.get((OFFICE, department.pk), 0)
            node = Node(OFFICE, department.name, department, department.manager, direct, direct,
                        people=people.get((OFFICE, department.pk), []),
                        manager_title=manager_title(titles, OFFICE, department))
            node.children = [build(child) for child in by_parent.get(department.pk, [])]
            node.total = direct + sum(child.total for child in node.children)
            return node

        root.children = [build(department) for department in by_parent.get(None, [])]
        production = sum(head_counts(user, realm=PRODUCTION).values())
        box = Node(PRODUCTION_ROOT, _('Production'), direct=production, total=production)
        if len(root.children) == 1:          # one top of the company (e.g. Management): Production hangs under it
            top = root.children[0]
            top.children.append(box)
            top.total += production
        else:                                # several tops, or none: Production stands beside them
            root.children.append(box)
    root.total = sum(child.total for child in root.children)
    root.unplaced = unplaced(user, realm).count() if user.has_perm(PEOPLE_READER) else 0
    return root


def unplaced(user, realm, day=None):
    """The people `user` may reach who work here on `day` (today) and are placed in no department: on no chart and in no
    department's figures, so the chart says how many they are. An unplaced person is the office's (hr.scope)."""
    day = day or site_today(None)
    return scope.team(user, day, realm).filter(joined_on__lte=day).filter(
        Q(left_on__isnull=True) | Q(left_on__gte=day)).exclude(
        pk__in=Posting.objects.filter(scope.covering(day)).values('employee'))


# ---- deciding leave ------------------------------------------------------------------------------------------------
def leave_impact(user, leave_request):
    """[(day, shift)]: the shifts the person is planned on inside the request's days (as far as the viewer reaches them), for
    the decider to replace. Information only: an approval is never blocked by it (the rules refuse a shift on approved leave
    when the plan is saved, hr.rules)."""
    plans = ShiftAssignment.objects.filter(employee=leave_request.employee, shift__isnull=False,
                                           day__range=(leave_request.first_day, leave_request.last_day))
    return [(row.day, row.shift) for row in scope.by_day(user, plans, 'employee', 'day').select_related('shift')
            .order_by('day')]


def pending_leave(user, realm):
    """How many pending requests of the realm's people the viewer may decide (scope.deciding, the rule of
    hr.services.can_decide)."""
    return scope.deciding(user, LeaveRequest.objects.filter(status=LeaveStatus.PENDING), realm).count()


def pending_leave_badge(user):
    """The number beside Production › Team › Production leave requests (pending_leave of the production people). Not polled."""
    return Badge(pending_leave(user, PRODUCTION), '')


# ---- the rail's foot -----------------------------------------------------------------------------------------------
def rail_foot(user):
    """What the rail's foot says (settings.RAIL_FOOT, core.navigation.rail): the company (settings.COMPANY_NAME) and the
    site of the department the person is placed in today, or the farm's site when it has only one; each left out when
    it is not known, 'Fish farm' when neither is."""
    from farm.models import Site

    person = Employee.objects.filter(user=user).first() if user.is_authenticated else None
    site = site_on(person, site_today(None)) if person is not None else None
    if site is None:
        # The site's Status says whether it is in use, never the column `is_active`, which no page sets.
        sites = [each for each in Site.objects.all() if not each.is_closed_on(site_today(each))]
        site = sites[0] if len(sites) == 1 else None
    parts = [part for part in (settings.COMPANY_NAME, site.name if site is not None else '') if part]
    return ' · '.join(parts) if parts else _('Fish farm')
