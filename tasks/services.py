"""The one write path of the tasks besides creating, editing and deleting them on their pages (core.crud):
starting, completing, cancelling and reopening a task, ticking a line of its checklist, adding a note, the
recurring tasks' planned tasks, and the tasks another part of the program makes for the person who asks (`make`). The
pages call these functions; later the API and the assistants call the same ones. Each runs in one transaction with the
task (or the recurring task) locked, and logs what it changed in English (core.audit), so a status changes only here,
with who and when (the source's update could set a task done without either, TSK-10).

Who may do what (owner decision 8: whoever created a task has no rights of their own):
- start, complete, tick: a person the task is for, or whoever may edit tasks;
- cancel, reopen: whoever may edit tasks;
- add a note: whoever may read tasks (the view checks it);
- make tasks from another page: whoever may create tasks;
- the task of a health event's recommendation (`make_of_event`, `follow_event`): it follows the event, so it is made, changed and
  cancelled by whoever may write the event, whose own save asked that (tasks/advice.py).

A refusal raises ValidationError (a dict: 'note', 'reason', 'body' or NON_FIELD_ERRORS) or PermissionDenied;
nothing is written."""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import access, atomic, audit, platform, sealing
from core.models import AuditLog, EntryKey
from core.text import lower
from farm.clocks import clocks
from farm.stock.dates import site_today

from . import places, read
from .models import OPEN_STATUSES, Status, Task, TaskChecklistItem, TaskNote, TaskSeries

# Who may read tasks (every action on a task needs it, as its page does) and edit them; the recurring tasks' rights. Each
# writer below asks itself (core.access.require; the data-layering audit, L-6).
VIEW, ADD, EDIT = 'tasks.view_task', 'tasks.add_task', 'tasks.change_task'
ADD_SERIES, EDIT_SERIES = 'tasks.add_taskseries', 'tasks.change_taskseries'
LOCATION = gettext_lazy('Location')
CHECKLIST = gettext_lazy('Checklist')
NOTE = gettext_lazy('Note')
OUT_OF_SIGHT = gettext_lazy('Do not see it')
# What the activity log keeps of a task, besides its place.
LOGGED = ['title', 'description', 'category', 'record_kind', 'priority', 'status', 'due_date', 'due_time']
LOGGED_AFTER = ['batch', 'assignees', 'started_by', 'completed_by', 'completion_note', 'cancelled_by', 'cancel_reason']
# A person's free text on a task: the log says that it was given, replaced or cleared, never its words (it may name a
# person, and nobody can erase from the log; owner decision F-061, 2026-11-10). A task's note (`add_note`) is kept the
# same way. The words stay on the task, for who reads it: also after a reopening, which clears the completion note and
# the reason on the task and keeps each as a note (`reopen`).
PRIVATE = ('description', 'completion_note', 'cancel_reason')
SERIES_PRIVATE = ('description',)     # a recurring task's description is the same free text
SERIES_LOGGED = ['title', 'description', 'category', 'record_kind', 'priority']
SERIES_LOGGED_AFTER = ['assignees', 'frequency', 'interval', 'weekdays', 'day_of_month', 'due_time', 'starts_on',
                       'ends_on', 'is_active']


# ---- the activity log --------------------------------------------------------------------------------
def place_text(place):
    """A place as the activity log keeps it, in English: "T-01 · Tank 1 (Unit)"."""
    if place is None:
        return None
    return f'{places.label(place)} ({audit.english(places.kind_label(place))})'


def snapshot(task):
    """What the activity log compares for a task; build it inside audit.source_language()."""
    values = audit.snapshot(task, LOGGED, private=PRIVATE)
    values[str(LOCATION)] = place_text(task.place)
    values.update(audit.snapshot(task, LOGGED_AFTER, private=PRIVATE))
    return values


def series_snapshot(series):
    """What the activity log compares for a recurring task; build it inside audit.source_language()."""
    values = audit.snapshot(series, SERIES_LOGGED, private=SERIES_PRIVATE)
    values[str(LOCATION)] = place_text(series.place)
    values.update(audit.snapshot(series, SERIES_LOGGED_AFTER))
    return values


def checklist_text(item):
    """A checklist line as the log keeps it: ☑ done, ☐ not."""
    return f'{"☑" if item.done_at else "☐"} {item.text}'


# ---- who may do what ---------------------------------------------------------------------------------
def is_for(user, task):
    return any(person.pk == user.pk for person in task.assignees.all())     # (a list's rows have theirs loaded)


def may_work_on(user, task):
    """Start, complete or tick: a person the task is for, or whoever may edit tasks."""
    return user.has_perm(EDIT) or is_for(user, task)


def _locked(task):
    """The task as it is now, locked. One that went after its page was read (deleted, or planned again with its recurring
    task) is refused in words (COM-V1)."""
    found = (Task.objects.select_for_update(of=('self',))
             .select_related('site', 'production_department', 'system', 'unit', 'equipment', 'batch')
             .filter(pk=task.pk).first())
    if found is None:
        raise ValidationError({NON_FIELD_ERRORS: _('This task is no longer there: it was deleted, or its recurring task '
                                                   'was changed and planned again. Nothing was saved; look in the list '
                                                   'for the task as it is now.')})
    return found


def checklist_saved(task):
    """The task's own checklist was changed: someone worked on it, so its recurring task no longer plans it anew
    (Task.touched_at). Not an edit of the task: its version stays, and the list logs its own lines."""
    task.touch()
    task.save(update_fields=['touched_at'])


def _changed(user, task, before):
    """Saves a change of the task's own fields as an edit by `user` (a new version) and logs it."""
    task.version += 1
    task.updated_by = user
    task.touch()
    task.save()
    with audit.source_language():
        audit.record_update(user, task, before, snapshot(task))
    return task


def _before(task):
    with audit.source_language():
        return snapshot(task)


# ---- a new task ----------------------------------------------------------------------------------------
def _made(user, place, people, lines=(), **fields):
    """One new task at `place` for `people`, with its checklist, made and logged by `user` (None: the system). Inside its
    caller's transaction."""
    task = Task(created_by=user, updated_by=user, **fields)
    task.set_place(place)
    task.save()
    task.assignees.set(people)
    TaskChecklistItem.objects.bulk_create([TaskChecklistItem(task=task, text=text) for text in lines])
    with audit.source_language():
        audit.record_create(user, task, snapshot(task))
    return task


def make(user, days, people, **fields):
    """The tasks another page offers with its own save (an experiment's start: its weighings): one at each (place, day) of
    `days`, for `people`, who can read tasks, with the same `fields` (title, description, category, record_kind). Ordinary
    tasks from then on: edited, moved, cancelled and deleted on their pages. Returns them. Inside its caller's
    transaction."""
    atomic.required('tasks.services.make')
    access.require(user, ADD)
    people = list(read.readers().filter(pk__in=[each.pk for each in people]))
    if not people:
        raise ValidationError({NON_FIELD_ERRORS: _('Choose who the tasks are for: someone who can read Tasks.')})
    return [_made(user, place, people, due_date=day, **fields) for place, day in days]


def make_of_event(user, event, place, people, **fields):
    """The task of what `event` recommends, for those of `people` who see its place. Inside the event's save."""
    atomic.required('tasks.services.make_of_event')
    task = _made(user, place, people, health_event=event, **fields)
    blind = read.reaching([task])[task.pk].blind
    if blind:
        task.assignees.remove(*blind)
    return task


def follow_event(user, task, cancelled='', place=None, **fields):
    """The open task of a health event as the event is now: cancelled with the reason, or with the words and the place it has
    now. Inside the event's save."""
    atomic.required('tasks.services.follow_event')
    task = _locked(task)
    before = _before(task)
    if cancelled:
        task.status, task.cancelled_at, task.cancelled_by, task.cancel_reason = Status.CANCELLED, timezone.now(), user, cancelled
        task.cancelled_with_event = True
        return _changed(user, task, before)
    was = task.place
    task.set_place(place)
    for name, value in fields.items():
        setattr(task, name, value)
    with audit.source_language():
        same = was == place and snapshot(task) == before and task.description == fields.get('description', task.description)
    return task if same else _changed(user, task, before)


# ---- a task's status ---------------------------------------------------------------------------------
class Asks(Exception):
    """One press would have finished a task that asks something first (`asks`): nothing was written, its dialog asks it."""


def asks(user, task):
    """What a task asks `user` before it is finished, a sentence each: the lines of its checklist nobody ticked, and its
    record (Task.record_kind) when none is there. Its dialog says them (tasks/_action_intro.html) and still finishes it, for
    a job may be done without one; only the one press from the list does not, since nobody would have read them."""
    record = read.record_of(user, task)
    missing = [record.line] if record is not None and not record.count else []
    left = [line.text for line in task.checklist.all() if line.done_at is None]
    if not left:
        return missing
    return [*missing, ngettext('%(count)d line of the checklist is not ticked: %(lines)s',
                     '%(count)d lines of the checklist are not ticked: %(lines)s', len(left)) % {
                         'count': len(left), 'lines': '; '.join(left)}]


def start(user, task):
    """Open → in progress, with who and when."""
    access.require(user, VIEW)
    with transaction.atomic():
        task = _locked(task)
        if not may_work_on(user, task):
            raise PermissionDenied
        if task.status != Status.OPEN:
            raise ValidationError({NON_FIELD_ERRORS: _('Only an open task can be started.')})
        before = _before(task)
        task.status, task.started_at, task.started_by = Status.IN_PROGRESS, timezone.now(), user
        return _changed(user, task, before)


def complete(user, task, note='', at_once=False):
    """Open or in progress → done, with who, when and an optional note. `at_once`: one press in the list, with no dialog
    read before it; a task that asks something as it is now is not finished so (Asks)."""
    access.require(user, VIEW)
    note = note.strip()
    with transaction.atomic():
        task = _locked(task)
        if not may_work_on(user, task):
            raise PermissionDenied
        if task.status not in OPEN_STATUSES:
            raise ValidationError({NON_FIELD_ERRORS: _('This task is already %(status)s.') % {
                'status': lower(task.get_status_display())}})
        if at_once and asks(user, task):
            raise Asks
        before = _before(task)
        task.status, task.completed_at, task.completed_by, task.completion_note = (
            Status.DONE, timezone.now(), user, note)
        return _changed(user, task, before)


def cancel(user, task, reason):
    """Open or in progress → cancelled, with who, when and why. Needs Edit on tasks."""
    access.require(user, VIEW)
    reason = reason.strip()
    with transaction.atomic():
        task = _locked(task)
        if not user.has_perm(EDIT):
            raise PermissionDenied
        if task.status not in OPEN_STATUSES:
            raise ValidationError({NON_FIELD_ERRORS: _('This task is already %(status)s.') % {
                'status': lower(task.get_status_display())}})
        if not reason:
            raise ValidationError({'reason': _('Say why it is cancelled.')})
        before = _before(task)
        task.status, task.cancelled_at, task.cancelled_by, task.cancel_reason = (
            Status.CANCELLED, timezone.now(), user, reason)
        return _changed(user, task, before)


def reopen(user, task):
    """Done or cancelled → open, the completion, the cancellation and the start cleared (the source left the
    completer on a reopened task until it fixed it, FARM-HIGH-056). Needs Edit on tasks. What the person wrote when
    they closed it (the completion note, the reason for cancelling) is not lost with the clearing: each is kept on the
    task as a note by its writer, marked as what it was (TaskNote.kind). The log has only their digests, so this is
    where the words live on; only the erasure procedure removes them (docs/erasure.md)."""
    access.require(user, VIEW)
    with transaction.atomic():
        task = _locked(task)
        if not user.has_perm(EDIT):
            raise PermissionDenied
        if task.status in OPEN_STATUSES:
            raise ValidationError({NON_FIELD_ERRORS: _('This task is open already.')})
        before = _before(task)
        for kind, words, writer in ((TaskNote.Kind.COMPLETION_NOTE, task.completion_note, task.completed_by),
                                    (TaskNote.Kind.CANCEL_REASON, task.cancel_reason, task.cancelled_by)):
            if words.strip():
                TaskNote.objects.create(task=task, author=writer or user, body=words, kind=kind)
        task.status = Status.OPEN
        task.started_at = task.started_by = task.completed_at = task.completed_by = None
        task.cancelled_at = task.cancelled_by = None
        task.completion_note = task.cancel_reason = ''
        task.cancelled_with_event = False
        return _changed(user, task, before)


# ---- the checklist and notes ---------------------------------------------------------------------------
def tick(user, item, done):
    """Sets a line done or not done (an absolute set: sent twice, it changes nothing the second time), with who
    and when; refused on a task that is done or cancelled. Logged on the task."""
    access.require(user, VIEW)
    with transaction.atomic():
        task = _locked(item.task)
        if not may_work_on(user, task):
            raise PermissionDenied
        if task.status not in OPEN_STATUSES:
            raise ValidationError({NON_FIELD_ERRORS: _('The task is %(status)s: its checklist can no longer be '
                                                       'ticked.') % {'status': lower(task.get_status_display())}})
        item = TaskChecklistItem.objects.select_for_update().filter(pk=item.pk, task=task).first()
        if item is None:
            raise ValidationError({NON_FIELD_ERRORS: _('This line is no longer on the checklist: the list was changed '
                                                       'meanwhile. Nothing was ticked; look at the list as it is now.')})
        if bool(item.done_at) == bool(done):
            return item
        before = checklist_text(item)
        item.done_at, item.done_by = (timezone.now(), user) if done else (None, None)
        item.save(update_fields=['done_at', 'done_by'])
        with audit.source_language():
            audit.record(user, AuditLog.Action.UPDATE, task, {str(CHECKLIST): [before, checklist_text(item)]})
        return item


def add_note(user, task, body, key=None):
    """A note on the task, kept on it for good (never edited or removed: task notes are part of the work record). The
    activity log says that a note was added, by whom and when, with the keyed digest of its text and never the text
    (core.audit.private): the words are read on the task, and the log, which nobody can erase from, holds none. `key`: the
    one-time key of the form it was written in (core.models.EntryKey): the same words sent again with it are the note that is
    there, since a note cannot be taken back; other words are a note of their own."""
    access.require(user, VIEW)
    body = body.strip()
    if not body:
        raise ValidationError({'body': _('Write the note first.')})
    if len(body) > TaskNote.MAX_LENGTH:
        raise ValidationError({'body': _('A note is at most %(count)d characters.') % {'count': TaskNote.MAX_LENGTH}})
    with transaction.atomic():
        task = _locked(task)
        first = EntryKey.record_of(key, TaskNote) if key is not None else None
        if first is not None and (first.task_id, first.author_id, first.body) == (task.pk, user.pk, body):
            return first
        note = TaskNote.objects.create(task=task, author=user, body=body)
        if key is not None and first is None:
            EntryKey.note(key, note)
        with audit.source_language():
            audit.record(user, AuditLog.Action.UPDATE, task, {str(NOTE): [None, audit.private(body)]})
        return note


def note_out_of_sight(user, record, people):
    """Logs on a task or a recurring task that it is for people who do not see it, as `user` was told (12b-G7): warned and
    logged, never blocked, for the work may be meant for someone who is given access tomorrow."""
    with audit.source_language():
        audit.record(user, AuditLog.Action.UPDATE, record, {str(OUT_OF_SIGHT): [None, read.names(people)]})


# ---- recurring tasks -------------------------------------------------------------------------------------
def _locked_series(series):
    return (TaskSeries.objects.select_for_update(of=('self',))
            .select_related('site', 'production_department__site', 'system__site', 'unit__production_department__site',
                            'equipment__production_department__site')
            .filter(pk=series.pk).first())


def materialise(series):
    """Makes the tasks of an active recurring task from the day after the last one made (from its first day,
    the first time) up to the platform owner's days (core.platform.task_ahead_days) after its site's today, but never
    more than TASK_BACKFILL_DAYS
    back: missed days after a gap are made and are overdue, which is the truth about them (owner decision 3).
    A day that has a task already, live or deleted, is skipped: a task deleted by a person stays deleted. Each
    task gets the recurring task's title, place, people who can still read tasks, due time and checklist; it is
    made by nobody (`created_by` empty: the recurring task made it) and logged as made by the system. One
    recurring task per transaction, locked, so two pages reading at once make each day once (and the unique key
    of a recurring task's day is the backstop). Returns the tasks made."""
    with transaction.atomic():
        series = _locked_series(series)
        if series is None or not series.is_active:
            return []
        today = site_today(series.place_site)
        last = today + timedelta(days=platform.task_ahead_days())
        first = series.generated_until + timedelta(days=1) if series.generated_until else series.starts_on
        first = max(first, today - timedelta(days=settings.TASK_BACKFILL_DAYS))
        if first > last:
            return []
        days = list(series.dates(first, last))
        # Every day taken, whoever saves the recurring task: one of its tasks moved to a place they do not see has its day
        # all the same, and making the day again was refused by the unique key, a server error (12b-G11).
        with sealing.system('the days of a recurring task that have their task already'):
            taken = set(Task.all_objects.filter(series=series, occurrence_date__in=days)
                        .values_list('occurrence_date', flat=True))
        people = list(read.readers().filter(pk__in=series.assignees.values('pk')))
        lines = list(series.checklist.values_list('text', flat=True))
        made = []
        for day in days:
            if day in taken:
                continue
            made.append(_made(None, series.place, people, lines, title=series.title, description=series.description,
                              category=series.category, record_kind=series.record_kind, priority=series.priority,
                              due_date=day, due_time=series.due_time, series=series, occurrence_date=day))
        series.generated_until = last
        series.save(update_fields=['generated_until'])
        return made


def materialise_due():
    """Makes the planned tasks of every active recurring task that is behind: the task job's work (`manage.py
    generate_tasks`, scheduled on the server). Never called by a page: a page reads (read.unplanned says when the job
    is behind)."""
    latest = max(clock.today for clock in clocks()) + timedelta(days=platform.task_ahead_days())
    behind = TaskSeries.objects.filter(is_active=True).exclude(generated_until__gte=latest)
    return [task for series in behind for task in materialise(series)]


def withdraw(user, series):
    """Removes the tasks of a recurring task that are only its plan (Task.planned: untouched, due today or
    later) and logs each as deleted by `user`. They are its projection: no one did anything with them. Inside its
    caller's transaction (replan's), with the recurring task locked.

    Its open tasks are locked first, in a statement of its own, and judged after it: whoever starts, ticks or writes a
    note on one at this moment (each locks the task) is waited for, and what they did is seen. In one statement the ticks
    and notes would be judged as they were before the wait, and the work was deleted with the task (COM-5).

    Every one of them, whoever changes the rule: one due on a day booked for confidential work is hidden from them
    (tasks/sealing.py), and left as it was it would be the old rule's beside the new one's."""
    atomic.required('tasks.services.withdraw')
    with sealing.system('the plan of a recurring task, made again on every day it has'):
        list(Task.objects.select_for_update(of=('self',)).filter(series=series, status=Status.OPEN).order_by('pk')
             .values_list('pk', flat=True))
        for task in Task.planned(Task.objects.filter(series=series)):
            with audit.source_language():
                audit.record_delete(user, task)
            task.delete()


def replan(user, series, created=False):
    """After a recurring task is created, changed (its checklist too) or paused or resumed: its planned tasks
    from today on follow the rule as it is now. A new one is planned from its first day (and back at most
    TASK_BACKFILL_DAYS); a changed one from today, so a change never makes tasks for days already past, and a
    resumed one does not make the days it was paused. Tasks someone touched stay as they are."""
    access.require_any(user, ADD_SERIES, EDIT_SERIES)
    with transaction.atomic():
        series = _locked_series(series)
        if series is None:
            return
        if not created:
            withdraw(user, series)
            series.generated_until = site_today(series.place_site) - timedelta(days=1)
            series.save(update_fields=['generated_until'])
        materialise(series)
