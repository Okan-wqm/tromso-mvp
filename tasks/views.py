"""What a person does to a task from its drawer on the Tasks page: start, complete, cancel, reopen, tick a line of
its checklist, add a note. Each is one call of tasks/services.py; completing and cancelling are dialogs (a note,
a reason), the others a button. Afterwards the person is back on the page they came from, with the drawer open
(`next`, a Tasks address only). The overview's tiles are here too."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_POST, require_safe

from core import dialogs, navigation
from core.crud import done
from core.models import EntryKey

from . import read, services
from .forms import CancelForm, CompleteForm, NoteForm
from .models import TaskChecklistItem, Task

VIEW = services.VIEW


def _task(pk):
    return get_object_or_404(Task.objects.select_related(
        'site', 'production_department', 'system', 'unit', 'equipment'), pk=pk)


def _back(request, task):
    """The page to go back to: the `next` it was opened from, when that is a Tasks address; else the task's drawer."""
    base = reverse('tasks:task_list')
    wanted = request.POST.get('next') or request.GET.get('next') or ''
    if wanted.startswith(base) and '//' not in wanted and '\\' not in wanted:
        return wanted
    return f'{base}?task={task.pk}'


def _said_done(request, task):
    """“X” is done, said on the list it was finished from, with the way to the task, where whoever may edit tasks reopens it."""
    messages.success(request, format_html('{} <a href="{}?task={}">{}</a>', _('“%(task)s” is done.') % {'task': task},
                                          reverse('tasks:task_list'), task.pk, _('See the task')))


def _refused(request, error):
    messages.error(request, ' '.join(error.messages))


@require_POST
@permission_required(VIEW, raise_exception=True)
def start(request, pk):
    task = _task(pk)
    try:
        services.start(request.user, task)
    except ValidationError as error:
        _refused(request, error)
    else:
        messages.success(request, _('“%(task)s” is in progress.') % {'task': task})
    return done(request, _back(request, task))


@require_POST
@permission_required(VIEW, raise_exception=True)
def reopen(request, pk):
    task = _task(pk)
    try:
        services.reopen(request.user, task)
    except ValidationError as error:
        _refused(request, error)
    else:
        messages.success(request, _('“%(task)s” is open again.') % {'task': task})
    return done(request, _back(request, task))


@require_POST
@permission_required(VIEW, raise_exception=True)
def tick(request, pk, item):
    task = _task(pk)
    line = get_object_or_404(TaskChecklistItem, pk=item, task=task)
    try:
        services.tick(request.user, line, request.POST.get('done') == '1')
    except ValidationError as error:
        _refused(request, error)
    return done(request, _back(request, task))


@require_POST
@permission_required(VIEW, raise_exception=True)
def add_note(request, pk):
    task = _task(pk)
    form = NoteForm(request.POST)
    if form.is_valid():
        try:
            services.add_note(request.user, task, form.cleaned_data['body'], EntryKey.posted(request.POST))
        except ValidationError as error:
            _refused(request, error)
    else:
        messages.error(request, ' '.join(message for errors in form.errors.values() for message in errors))
    return done(request, _back(request, task))


def _dialog(request, task, form, *, heading, question, submit, danger, field, asks, recorded=None):
    place = navigation.place(VIEW)
    return dialogs.page(request, 'tasks/task_action.html', {
        'title': heading, 'eyebrow': f'{place.section.label} · {place.entry.label}', 'heading': heading,
        'task': task, 'form': form, 'question': question, 'submit': submit, 'danger': danger, 'asks': asks,
        'recorded': recorded,
        'field': form[field], 'back_url': _back(request, task),
    })


def _action(request, pk, *, form_class, call, allowed, heading, question, submit, done_text, danger=False,
            finishes=False):
    task = _task(pk)
    if not allowed(request.user, task):
        raise PermissionDenied
    field = next(iter(form_class.base_fields))
    form = form_class(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            call(request.user, task, form.cleaned_data[field])
        except ValidationError as error:
            for key, found in (error.message_dict if hasattr(error, 'error_dict') else {None: error.messages}).items():
                form.add_error(key if key in form.fields else None, found)
        else:
            messages.success(request, done_text % {'task': task})
            return done(request, _back(request, task))
    return _dialog(request, task, form, heading=heading, question=question % {'task': task}, submit=submit,
                   danger=danger, field=field, asks=services.asks(request.user, task) if finishes else (),
                   recorded=read.record_of(request.user, task) if finishes else None)


def _finish(request, pk):
    """One press on a row of the list (tasks/_row_finish.html): finished by the service the dialog calls, with its right
    and its log. A task that asks something first opens the dialog instead, whatever the list showed when it was drawn."""
    task = _task(pk)
    back = _back(request, task)
    try:
        services.complete(request.user, task, at_once=True)
    except services.Asks:
        return done(request, f"{reverse('tasks:task_complete', args=[task.pk])}?{urlencode({'next': back})}")
    except ValidationError as error:
        _refused(request, error)
    else:
        _said_done(request, task)
    return done(request, back)


@permission_required(VIEW, raise_exception=True)
def complete(request, pk):
    if request.method == 'POST' and 'at_once' in request.POST:
        return _finish(request, pk)
    return _action(request, pk, form_class=CompleteForm, call=services.complete, allowed=services.may_work_on,
                   finishes=True, heading=_('Complete task'), question=gettext_lazy('Mark “%(task)s” as done?'),
                   submit=_('Mark as done'), done_text=_('“%(task)s” is done.'))


@require_safe
@permission_required(VIEW, raise_exception=True)
def recorded(request, pk):
    """Where the form of a task's record goes back to, saved or not (`next`: tasks.resources.record_address). It only reads:
    when one more record is there than when the form was opened (`had`), the person made it and is asked at once whether that
    finishes the task (its Complete dialog, which says the record); else, back to the task. A form that is only opened, or
    left, finishes nothing."""
    task = _task(pk)
    back = _back(request, task)
    record, had = read.record_of(request.user, task), request.GET.get('had', '')
    if (record is not None and had.isdecimal() and record.count > int(had) and task.is_open
            and services.may_work_on(request.user, task)):
        return redirect(f"{reverse('tasks:task_complete', args=[task.pk])}?{urlencode({'next': back})}")
    return redirect(back)


@permission_required(VIEW, raise_exception=True)
def cancel(request, pk):
    return _action(request, pk, form_class=CancelForm, call=services.cancel,
                   allowed=lambda user, task: user.has_perm(services.EDIT),
                   heading=_('Cancel task'), question=gettext_lazy('Cancel “%(task)s”?'),
                   submit=_('Cancel task'), done_text=_('“%(task)s” is cancelled.'), danger=True)


# ---- the production overview -------------------------------------------------------------------------------
def overview_tiles(user):
    """The overview's task tiles: open tasks due today, and overdue ones, each a link to those tasks (Tasks, `?due=`). A read: the
    planned tasks of the recurring ones are made by the task job, never here (`unplanned` says when it is behind)."""
    if not user.has_perm(VIEW):
        return []
    counts = read.counts(Task.objects.all())
    url = reverse('tasks:task_list')
    return [{'key': 'due_today', 'label': _('Tasks due today'), 'count': counts[read.TODAY] - counts['overdue'],
             'url': f'{url}?due={read.DUE_TODAY}'},
            {'key': 'overdue', 'label': _('Overdue tasks'), 'count': counts['overdue'], 'url': f'{url}?due={read.OVERDUE}'}]


def unplanned_count(user):
    """How many recurring tasks have their tasks not made up to today (read.unplanned), for a person who may read tasks;
    0 for anyone else. The pages say it beside the counts it makes incomplete."""
    return len(read.unplanned()) if user.has_perm(VIEW) else 0
