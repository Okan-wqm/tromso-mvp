"""Reading the tasks for the pages, the overview and later the assistants. What is overdue, due today and done
today is worked out on read, each task on the clock of its place's site (farm.models.site.zone_of): a task is
overdue while it is open or in progress and its due date has passed, or it is due today and its due time has
passed. Nothing about it is stored (the source stored OVERDUE on the server's clock, TSK-09), so moving a due
date or completing a task needs no second write.

The page's views (Today, Open, Completed) are each a query of their own, filtered and paged on the server
(the source filtered the first 50 tasks in the browser, TSK-04)."""
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import reduce
from operator import or_

from django.contrib.auth import get_user_model
from django.db.models import (
    BooleanField, Case, Count, Exists, ExpressionWrapper, F, IntegerField, OuterRef, Q, Value, When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext as _

from core import people, sealing
from farm import recording
from farm.clocks import clocks
from farm.models.site import zone_of
from farm.stock.dates import shown_date

from .models import CLOSED_STATUSES, OPEN_STATUSES, PRIORITY_RANK, Status, Task, TaskChecklistItem, TaskSeries

TODAY, OPEN, COMPLETED = 'today', 'open', 'completed'
VIEWS = (TODAY, OPEN, COMPLETED)


def _any(conditions):
    return reduce(or_, conditions, Q(pk__in=[]))


def overdue(now):
    """Open or in progress, and past the due date, or due today with the due time passed, on its site's clock
    (`now`: the clocks). Use on a queryset `with_site()`."""
    return Q(status__in=OPEN_STATUSES) & _any(
        clock.on() & (Q(due_date__lt=clock.today) | Q(due_date=clock.today, due_time__lt=clock.now)) for clock in now)


def due_today(now):
    """Open or in progress and due today on its site's clock, not yet overdue: no due time, or one that has not passed.
    Asked clock by clock, never as "not `overdue`": of a place without a site the database cannot say that it is not on
    another site's clock, and its task was left out of Today once that clock had passed it (COM-9)."""
    return Q(status__in=OPEN_STATUSES) & _any(
        clock.on() & Q(due_date=clock.today) & (Q(due_time__isnull=True) | Q(due_time__gte=clock.now)) for clock in now)


# What the Tasks page's filter on when a task is due offers (`?due=`), and the overview's two task tiles open.
DUE_TODAY, OVERDUE = 'today', 'overdue'
DUE = {DUE_TODAY: due_today, OVERDUE: overdue}


def done_today(now):
    """Completed today on its site's clock."""
    return Q(status=Status.DONE) & _any(clock.on() & Q(completed_at__gte=clock.start) for clock in now)


def to_nobody():
    """Given to nobody: a task without people, or an open one none of whose people can read Tasks any more, whom no page
    tells that it is theirs (a person who left; the recurring tasks' list calls it the same, `reaching`). A finished task
    was theirs, whoever they are today."""
    given = Task.assignees.through.objects.filter(task=OuterRef('pk'))
    return ~Exists(given) | Q(status__in=OPEN_STATUSES) & ~Exists(given.filter(user__in=readers()))


def priority_rank():
    return Case(*(When(priority=value, then=Value(rank)) for value, rank in PRIORITY_RANK.items()),
                default=Value(len(PRIORITY_RANK)), output_field=IntegerField())


def annotated(tasks, now):
    """Tasks with `site_key`, `overdue` and `to_nobody` (flags worked out in the query), their checklist's `lines` and
    `lines_done`, their place and their people."""
    ticked = TaskChecklistItem.objects.filter(task=OuterRef('pk'), done_at__isnull=False)
    every = TaskChecklistItem.objects.filter(task=OuterRef('pk'))
    return (tasks.with_site()
            .annotate(overdue=Case(When(overdue(now), then=Value(True)), default=Value(False),
                                   output_field=BooleanField()),
                      to_nobody=ExpressionWrapper(to_nobody(), output_field=BooleanField()),
                      lines=sealing.count_of(every, 'task'), lines_done=sealing.count_of(ticked, 'task'))
            .select_related('site', 'production_department__site', 'system__site', 'unit__production_department__site',
                            'equipment__production_department__site', 'batch', 'series', 'started_by',
                            'completed_by', 'cancelled_by')
            .prefetch_related('assignees'))


def view(tasks, name, moment=None):
    """The tasks of one view, in its order:
    - Today: the overdue first, then the ones due today by time and priority, then the ones done today;
    - Open: every open one and in progress, by due date, time and priority;
    - Completed: done and cancelled, the latest first."""
    now = clocks(moment)
    tasks = annotated(tasks, now)
    if name == COMPLETED:
        closed = Coalesce('completed_at', 'cancelled_at')
        return tasks.filter(status__in=CLOSED_STATUSES).order_by(closed.desc(), 'title')
    order = [priority_rank(), 'title']
    if name == OPEN:
        return tasks.filter(status__in=OPEN_STATUSES).order_by('due_date', 'due_time', *order)
    late, today, finished = overdue(now), due_today(now), done_today(now)
    rank = Case(When(late, then=Value(0)), When(today, then=Value(1)), default=Value(2), output_field=IntegerField())
    return tasks.filter(late | today | finished).order_by(rank, 'due_date', 'due_time', *order)


def counts(tasks, moment=None):
    """How many tasks each view's tab counts: today's (overdue and due today), open, and of those overdue."""
    now = clocks(moment)
    tasks = tasks.with_site()
    late = overdue(now)
    return {
        TODAY: tasks.filter(late | due_today(now)).count(),
        OPEN: tasks.filter(status__in=OPEN_STATUSES).count(),
        'overdue': tasks.filter(late).count(),
    }


@dataclass(frozen=True)
class UnitTasks:
    """The open tasks of one unit: all of them, those overdue and those due today (not overdue yet), the Tasks
    page's own counts for that place."""
    open: int = 0
    overdue: int = 0
    due_today: int = 0


def per_unit(unit_ids, moment=None):
    """{unit id: UnitTasks} of the units that have an open or in-progress task, one grouped query: the filters of the
    views above (`overdue`, `due_today`) counted per unit, so a card says what the page would list."""
    now = clocks(moment)
    rows = (Task.objects.with_site().filter(unit_id__in=unit_ids, status__in=OPEN_STATUSES).order_by()
            .values('unit_id')
            .annotate(total=Count('pk'), late=Count('pk', filter=overdue(now)),
                      today=Count('pk', filter=due_today(now))))
    return {row['unit_id']: UnitTasks(row['total'], row['late'], row['today']) for row in rows}


# ---- the record a task ends in (Task.record_kind) -------------------------------------------------------------
def record_days(task):
    """The first and the last day a task's record is looked for on, on the clock of its unit's site. A task made by hand:
    from the day it was given (or was due, when that is sooner) to the day it was finished, today while it is open. A
    recurring task's: from its own day to the day before the next one is planned for, so that a day's record never answers
    for another day's task; from the day it was finished, when somebody did it before its day."""
    zone = zone_of(task.place_site)
    closed = task.completed_at or task.cancelled_at
    end = timezone.localdate(closed, zone) if closed else timezone.localdate(timezone=zone)
    if task.series is None:
        first = min(timezone.localdate(task.created_at, zone), task.due_date)
        return first, max(first, end)
    first = min(task.occurrence_date, task.due_date, *([end] if closed else []))
    following = task.series.next_date(task.occurrence_date)
    if following is not None:
        end = min(end, max(following - timedelta(days=1), task.due_date))
    return first, max(first, end)


@dataclass(frozen=True)
class Recorded:
    """Whether the record a task ends in is there, as the person looking may see it: how many of its kind at its unit on its
    days, the last one's day and person. Worked out on read, never kept: a record made without the task counts, and one that
    is voided does not. What the person may not see is not counted and not told apart (core.sealing): the sentence says
    "as far as you may see" to everyone."""
    kind: object
    unit: object
    first: date
    last: date
    may_read: bool
    count: int = 0
    day: date = None
    by: str = ''

    @property
    def missing(self):
        return self.may_read and not self.count

    @property
    def said(self):
        if not self.may_read:
            return _('You may not read records of this kind, so it cannot be said here whether one was made.')
        if not self.count:
            return (_('Not recorded at %(unit)s on %(first)s, as far as you may see.') if self.first == self.last else
                    _('Not recorded at %(unit)s from %(first)s to %(last)s, as far as you may see.')) % {
                        'unit': self.unit.code, 'first': shown_date(self.first), 'last': shown_date(self.last)}
        return (_('Recorded at %(unit)s on %(day)s by %(person)s.') if self.count == 1 else
                _('%(count)s recorded at %(unit)s, the last on %(day)s by %(person)s.')) % {
                    'count': self.count, 'unit': self.unit.code, 'day': shown_date(self.day), 'person': self.by or '—'}

    @property
    def line(self):
        """The same where the task's page does not name the kind beside it (its Complete dialog)."""
        return f'{self.kind.label} · {self.said}'


def records(user, tasks):
    """{task id: Recorded} of those of `tasks` that end in a record, asked once for each kind among them."""
    by_kind, found, last = {}, {}, {}
    for task in tasks:
        if task.record_kind:
            by_kind.setdefault(task.record_kind, []).append((task, *record_days(task)))
    for key, asked in by_kind.items():
        kind = recording.KINDS[key]
        may_read = user.has_perm(kind.read_right)
        there = recording.made(kind, [task.unit for task, _first, _last in asked], min(first for _task, first, _last in asked),
                               max(last for _task, _first, last in asked)) if may_read else []
        for task, first, until in asked:
            mine = [each for each in there if each.unit_id == task.unit_id and first <= each.day <= until]
            found[task.pk] = Recorded(kind, task.unit, first, until, may_read, len(mine), mine[0].day if mine else None)
            if mine:
                last[task.pk] = mine[0].by
    makers = get_user_model().objects.in_bulk(set(last.values()) - {None})
    return {pk: replace(each, by=person(makers[last[pk]])) if last.get(pk) in makers else each for pk, each in found.items()}


def record_of(user, task):
    """The Recorded of one task, None when it ends in no record: a row's own when the list looked them all up at once
    (`look_up_records`)."""
    return task.recorded if hasattr(task, 'recorded') else records(user, [task]).get(task.pk)


def look_up_records(user, tasks):
    """Puts on every row of a list its Recorded (`task.recorded`), in a query for each kind among them and not one a row."""
    found = records(user, tasks)
    for task in tasks:
        task.recorded = found.get(task.pk)


# The places a recurring task's site is read through (TaskSeries.place_site), joined in one query.
SERIES_PLACES = ('site', 'production_department__site', 'system__site', 'unit__production_department__site',
                 'equipment__production_department__site')


def unplanned():
    """The active recurring tasks whose planned tasks do not reach their place's today: the task job (`manage.py
    generate_tasks`, run every hour by the server's jobs) has not made them, so today's tasks of each are missing from
    every count and list. Pages never make them (the data-layering audit, M-3: a read writes nothing, and the landing
    page must not fail on the planning): they say how many are behind, and the job makes them. A recurring task that
    starts after today is not behind, nor one planned up to its last day. Two queries at most, whatever the number of
    tasks."""
    from farm.stock.dates import site_today
    latest = max(clock.today for clock in clocks())
    candidates = (TaskSeries.objects.filter(is_active=True)
                  .filter(Q(generated_until__lt=latest) | Q(generated_until__isnull=True, starts_on__lte=latest))
                  .filter(Q(ends_on__isnull=True) | Q(generated_until__isnull=True) | Q(ends_on__gt=F('generated_until')))
                  .select_related(*SERIES_PLACES))

    def behind(series):
        # up to its place's today (the day tasks.services.materialise plans to), or its last day when that came first
        until = site_today(series.place_site)
        if series.ends_on is not None:
            until = min(until, series.ends_on)
        return series.generated_until < until if series.generated_until else series.starts_on <= until
    return [series for series in candidates if behind(series)]


def readers():
    """The people a task can be for: active users who can read Tasks (the platform admin among them). Someone
    who cannot read Tasks could never see a task given to them (the source mixed in workers without a login,
    TSK-02)."""
    return people.who_can('tasks', 'view_task')


@dataclass(frozen=True)
class Reaching:
    """Whom a task or a recurring task reaches of the people it is for, each a list of users: those who see it, those who
    can no longer read Tasks (deactivated, or without the right), and those who do not see it because confidential work
    they are not part of is done at its place (core.sealing)."""
    seen_by: list
    lost: list
    blind: list


def reaching(records):
    """{id: Reaching} of tasks, or of recurring tasks: a task given to people who never see it is done by nobody, and
    nothing on their pages can say so (12b-G7, G9). It is asked as each person reads (as_viewer), and only for records at
    a place not everyone sees; the caller shows it with records it has read as the person looking, who sees the place."""
    records = list(records)
    if not records:
        return {}
    model, pks = type(records[0]), {record.pk for record in records}
    can_read = set(readers().values_list('pk', flat=True))
    with sealing.as_nobody():
        apart = pks - set(model.objects.filter(pk__in=pks).values_list('pk', flat=True))
    sees = {}
    for user in {user for record in records if record.pk in apart for user in record.assignees.all()}:
        if user.pk in can_read:
            with sealing.as_viewer(user):
                sees[user.pk] = set(model.objects.filter(pk__in=apart).values_list('pk', flat=True))
    found = {}
    for record in records:
        given = list(record.assignees.all())
        able = [user for user in given if user.pk in can_read]
        blind = [user for user in able if record.pk in apart and record.pk not in sees[user.pk]]
        found[record.pk] = Reaching([user for user in able if user not in blind],
                                    [user for user in given if user.pk not in can_read], blind)
    return found


def out_of_sight_at(units, systems=()):
    """[(record, the people it is for who do not see it)]: the active recurring tasks and the open tasks made by hand at
    these units and systems, as whoever is looking sees them (the pages that start a trial there, or change it, say it)."""
    here = Q(unit__in=units) | Q(system__in=systems)
    found = []
    for records in (TaskSeries.objects.filter(here, is_active=True),
                    Task.objects.filter(here, status__in=OPEN_STATUSES, series__isnull=True)):
        records = list(records.prefetch_related('assignees').order_by('title', 'pk'))
        reached = reaching(records)
        found += [(record, reached[record.pk].blind) for record in records if reached[record.pk].blind]
    return found


def lying_on(placed, booked, today):
    """[record]: the active recurring tasks and the open tasks made by hand that lie on these bookings, on their days
    (querysets of rows with a `unit` or a `system`, `from_on` and `until_on`), as whoever is looking sees them. It is what
    the bookings' cells will seal once they are cells (tasks/sealing.py: a recurring task by its days, a task by its due
    date, one without a date today)."""
    def meets(first, last):
        days = {'from_on__lte': last, 'until_on__gte': first}
        return Exists(placed.filter(unit=OuterRef('unit'), **days)) | Exists(booked.filter(system=OuterRef('system'), **days))
    due = Coalesce(OuterRef('due_date'), Value(today))
    return [record for records in (
        TaskSeries.objects.filter(meets(OuterRef('starts_on'), Coalesce(OuterRef('ends_on'), Value(date.max))), is_active=True),
        Task.objects.filter(meets(due, due), status__in=OPEN_STATUSES, series__isnull=True))
        for record in records.prefetch_related('assignees').order_by('title', 'pk')]


person = people.person_name


def names(users):
    """The people in one line, in the order they are chosen in (core.people.who_can): the database gives them in none."""
    return ', '.join(map(person, sorted(users, key=lambda user: (user.first_name, user.last_name, user.username))))
