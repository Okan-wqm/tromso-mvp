"""The two tabs of Operations › Tasks, declared on core.crud: the tasks (a list with three views and a drawer,
create, edit, delete) and the recurring tasks. Their list pages only read: the recurring tasks' planned tasks are made
by the task job (tasks.services.materialise_due, `manage.py generate_tasks`), and a page says when it is behind
(tasks.read.unplanned)."""
import uuid
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext, gettext_lazy as _, ngettext, ngettext_lazy

from core import formpanels, listprops as L, platform, ui
from core.crud import Resource, RowList
from core.dates import read_day
from core.query import Sorting, named
from core.widgets import NONE
from farm.clocks import clocks
from farm.health import read as health_read
from farm.models import Tank
from farm.stock.dates import site_today

from . import places, read, services, words
from .forms import STARTED, SeriesChecklistLines, TaskChecklistLines, TaskForm, TaskSeriesForm
from .models import Category, Priority, Status, Task, TaskAssignee, TaskSeries

PRIORITY_CHIPS = {Priority.URGENT: 'critical', Priority.HIGH: 'warning'}   # the new look's marks of a priority
FILTERS = ('view', 'q', 'site', 'location', 'assignee', 'priority', 'category', 'due', 'from', 'to')
ME = 'me'


def say_out_of_sight(request, record):
    """After a task or a recurring task is saved: names the people it is for who do not see it, to the person who gave it
    to them, and logs it (12b-G7). `read` as the person looking: who does not see the place is told nothing of it."""
    record = type(record).objects.filter(pk=record.pk).prefetch_related('assignees').first()
    blind = read.reaching([record])[record.pk].blind if record is not None else []
    if blind:
        services.note_out_of_sight(request.user, record, blind)
        messages.warning(request, gettext(
            'Confidential work is done at this place, and these people do not see it: %(names)s. They will not see “%(task)s” '
            'either. Give it to someone who does, or have them given access to the work.') % {
                'names': read.names(blind), 'task': record})


class TaskChecklist(RowList):
    """A task's checklist, saved as a whole list on its Checklist tab until a line is ticked."""

    key, tab, label = 'checklist', 'checklist', _('Checklist')
    formset = TaskChecklistLines
    # Its panel's words (its form template's).
    title = _('Checklist')
    help_text = _('The steps of the job, one per line, at most 30; each is ticked on the Tasks page with who and when. The '
                  'list can be changed until its first line is ticked. It is saved separately from the task.')
    empty_text = _('No lines yet. Use “Add line” to add one.')
    add_label, save_label = _('Add line'), _('Save checklist')
    pending_text = _('A checklist can be added once the task is created.')
    saved = ngettext_lazy('%(count)d line saved.', '%(count)d lines saved.', 'count')

    @classmethod
    def describe(cls, row):
        return services.checklist_text(row)

    @classmethod
    def save(cls, user, obj, rows, entity_type, seen=None):
        """Asked again with the task locked (a tick locks it too): a line ticked since the list was checked
        (forms.TaskChecklistFormSet) stays ticked, and the list is refused (COM-10)."""
        if obj.checklist.filter(done_at__isnull=False).exists():
            raise ValidationError(STARTED)
        super().save(user, obj, rows, entity_type, seen=seen)
        services.checklist_saved(obj)


class SeriesChecklist(RowList):
    """A recurring task's checklist, copied to the tasks it plans: saving it plans them again from today."""

    key, tab, label = 'checklist', 'checklist', _('Checklist')
    formset = SeriesChecklistLines
    # Its panel's words (its form template's).
    title = _('Checklist')
    help_text = _('The steps of the job, one per line, at most 30, copied to every task it plans. Saving them gives the '
                  'tasks from today on that nobody has touched the new list. It is saved separately from the recurring '
                  'task.')
    empty_text = _('No lines yet. Use “Add line” to add one.')
    add_label, save_label = _('Add line'), _('Save checklist')
    pending_text = _('A checklist can be added once the recurring task is created.')
    saved = TaskChecklist.saved

    @classmethod
    def describe(cls, row):
        return row.text

    @classmethod
    def save(cls, user, obj, rows, entity_type):
        super().save(user, obj, rows, entity_type)
        services.replan(user, obj)


class TaskResource(Resource):
    model = Task
    form_class = TaskForm
    name, plural = _('task'), _('tasks')
    url_prefix = 'operations/tasks'
    search_fields = ['title', 'description']
    list_template = 'tasks/task_list.html'
    # The new look: the same context drawn by the server (its views, filters, rows and drawer as the classic page's)
    list_template_next = 'tasks/task_list_next.html'
    list_sorts = {'title': 'title', 'due': ('due_date', 'due_time'), 'status': 'status'}
    list_heads = (('title', _('Task')), ('due', _('Due')), ('status', _('Status')))
    form_template = 'tasks/task_form.html'
    icon = 'list-checks'
    row_lists = (TaskChecklist,)
    page_size = 50
    next_extras = frozenset({'checklist_started', 'checklist_lines'})

    @classmethod
    def next_panels(cls, view, form, task, extra):
        """tasks/task_form.html in the new look: the checklist to edit, or, once a line is ticked, its lines as they are,
        each ticked one with who and when on the clock of the task's site."""
        if not extra.get('checklist_started'):
            return formpanels.row_list_panels(cls, view, task, extra)
        from .templatetags.tasks import person
        return [formpanels.panel('checklist', TaskChecklist.title, [
            formpanels.help_text(words.THE_CHECKLIST_HAS_BEEN_STARTED_ITS),
            formpanels.checks(TaskChecklist.title, [
                (line.text, line.done_at is not None, f'{person(line.done_by)} · '
                 f'{formpanels.moment(line.done_at, task.place_site)}' if line.done_at else '')
                for line in extra.get('checklist_lines', ())])])]

    @classmethod
    def form(cls, request, *args, **kwargs):
        """A new task from a page that knows its place (`?place=unit:<id>`) starts at that place."""
        if request.method == 'GET' and 'instance' not in kwargs:
            kwargs['place'] = places.find(request.GET.get('place', ''))
        return super().form(request, *args, **kwargs)

    @classmethod
    def snapshot(cls, task):
        return services.snapshot(task)

    @classmethod
    def after_save(cls, request, task, created):
        say_out_of_sight(request, task)

    @classmethod
    def edit_extras(cls, request, task):
        extras = super().edit_extras(request, task)
        extras['checklist_started'] = task.checklist.filter(done_at__isnull=False).exists()
        extras['checklist_lines'] = list(task.checklist.select_related('done_by'))
        return extras

    @classmethod
    def filter_list(cls, request, objects):
        params = {key: request.GET.get(key, '').strip() for key in (*FILTERS, 'task')}
        chosen = params['view'] if params['view'] in read.VIEWS else read.TODAY
        live = places.live()
        site_options = [(str(site.pk), site.name) for site in live['site']]
        grouped, belongs = places.choices(live)
        if any(value is None for value in belongs.values()):
            site_options.append((NONE, gettext('Without a site')))
        # with them one who no longer reads Tasks and is still named on one the person sees (core.query.named)
        person, people = named(params['assignee'], read.readers(), get_user_model().objects.filter(
            pk__in=TaskAssignee.objects.values('user')))

        objects = objects.with_site()
        if params['site'] == NONE:
            objects = objects.filter(site_key__isnull=True)
        elif params['site'] in dict(site_options):
            objects = objects.filter(site_key=params['site'])
        else:
            params['site'] = ''
        place = places.find(params['location'], live)
        if place is not None:
            objects = objects.filter(**{places.field_of(place): place})
        else:
            params['location'] = ''
        if params['assignee'] == ME:
            objects = objects.filter(assignees=request.user)
        elif params['assignee'] == NONE:
            objects = objects.filter(read.to_nobody())
        elif person is not None:
            objects = objects.filter(assignees=person)
        else:
            params['assignee'] = ''
        for key, choices in (('priority', Priority.values), ('category', Category.values)):
            if params[key] in choices:
                objects = objects.filter(**{key: params[key]})
            else:
                params[key] = ''
        # due today or overdue, each on its site's clock, as the counts and the overview's tiles count them; a completed
        # task is neither, so the Completed view does not ask
        if params['due'] in read.DUE and chosen != read.COMPLETED:
            objects = objects.filter(read.DUE[params['due']](clocks()))
        else:
            params['due'] = ''
        for key, lookup in (('from', 'due_date__gte'), ('to', 'due_date__lte')):
            day = read_day(params[key], request)
            if day is not None:
                objects = objects.filter(**{lookup: day})
            else:
                params[key] = ''

        counts = read.counts(objects)
        shown = read.view(objects, chosen).prefetch_related('checklist')     # what a row asks (services.asks)
        params['view'] = chosen if chosen != read.TODAY else ''
        base = reverse(cls.url_name('list'))

        sorted_by = Sorting(request, cls.list_sorts).kept          # a tab, and a task opened beside the list, keep its order

        def query(**changes):
            merged = {**params, **changes}
            return urlencode({key: value for key, value in merged.items() if value and key in (*FILTERS, 'task')} | sorted_by)

        def address(**changes):
            found = query(**changes)
            return base + (f'?{found}' if found else '')

        context = {
            'params': params, 'view': chosen, 'none_value': NONE, 'me_value': ME,
            'views': [{'key': key, 'label': label, 'count': counts.get(key), 'href': address(view=key if key !=
                       read.TODAY else '', task=''), 'current': key == chosen}
                      for key, label in ((read.TODAY, _('Today')), (read.OPEN, _('Open')),
                                         (read.COMPLETED, _('Completed')))],
            'overdue_count': counts['overdue'],
            'site_options': site_options, 'location_choices': grouped,
            'people': people, 'priorities': Priority.choices, 'categories': Category.choices,
            'dues': ((read.DUE_TODAY, _('Due today')), (read.OVERDUE, _('Overdue'))) if chosen != read.COMPLETED else (),
            'filtered': any(params[key] for key in FILTERS if key not in ('view',)),
            'clear_url': address(**{key: '' for key in FILTERS if key != 'view'}, task=''),
            'hidden_for_search': [(key, params[key]) for key in FILTERS if key != 'q' and params[key]],
            'row_query': query(task=''),
            'series_url': reverse('tasks:taskseries_list') if request.user.has_perm('tasks.view_taskseries') else '',
            'notices_over': unplanned_notices(request.user, len(read.unplanned())),
        }
        drawer = None
        try:
            drawer_pk = uuid.UUID(params['task']) if params['task'] else None
        except ValueError:
            drawer_pk = None
        if drawer_pk is not None:
            drawer = read.annotated(Task.objects.filter(pk=drawer_pk), clocks()).first()
        if drawer is not None:
            context.update(drawer_context(request, drawer, address(task=str(drawer.pk)), address(task='')))
        return shown, context

    @classmethod
    def counted(cls, everything, context):
        return read.view(everything, context['view']).count()


def record_address(user, task, here, recorded):
    """The farm's form of the record a task ends in, its unit filled in, for whoever may record there; '' for anyone else, for
    a cancelled task, and for a unit that is gone or that the person does not see. The form comes back to the task: by
    views.recorded, which asks whether the record finishes it, for whoever may finish it."""
    if recorded is None or task.status == Status.CANCELLED or not user.has_perm(recorded.kind.record_right) \
            or not Tank.objects.filter(pk=task.unit_id).exists():
        return ''
    back = here
    if task.is_open and services.may_work_on(user, task):
        back = f"{reverse('tasks:task_recorded', args=[task.pk])}?{urlencode({'had': recorded.count, 'next': here})}"
    return recorded.kind.address(task.unit, back)


def drawer_context(request, task, here, close_url):
    """The drawer of the task picked (`?task=`): its details, checklist, notes and what the person may do."""
    user = request.user
    may_work = services.may_work_on(user, task)
    can_edit = user.has_perm(services.EDIT)
    is_open = task.status in (Status.OPEN, Status.IN_PROGRESS)
    query = urlencode({'next': here})
    action = lambda name: f"{reverse(f'tasks:task_{name}', args=[task.pk])}?{query}"   # noqa: E731
    recorded = read.record_of(user, task)
    return {
        'drawer': task, 'close_url': close_url, 'here': here,
        'drawer_event': health_read.event_of(task.health_event_id)
        if task.health_event_id and user.has_perm('farm.view_healthevent') else None,
        'drawer_place': task.place, 'drawer_lines': list(task.checklist.select_related('done_by')),
        'drawer_notes': list(task.notes.select_related('author')),
        'may_tick': may_work and is_open, 'recorded': recorded,
        'record_url': record_address(user, task, here, recorded),
        'actions': {
            'start': action('start') if may_work and task.status == Status.OPEN else '',
            'complete': action('complete') if may_work and is_open else '',
            'cancel': action('cancel') if can_edit and is_open else '',
            'reopen': action('reopen') if can_edit and not is_open else '',
            'edit': reverse('tasks:task_edit', args=[task.pk]) if can_edit else '',
            'delete': reverse('tasks:task_delete', args=[task.pk]) if user.has_perm('tasks.delete_task') else '',
        },
        'note_url': action('note'),
        'is_for_me': services.is_for(user, task),
        'reached': read.reaching([task])[task.pk] if is_open else None,
    }


class TaskSeriesResource(Resource):
    model = TaskSeries
    form_class = TaskSeriesForm
    name, plural = _('recurring task'), _('recurring tasks')
    url_prefix = 'operations/tasks/recurring'
    search_fields = ['title', 'description']
    list_template = 'tasks/series_list.html'
    form_template = 'tasks/series_form.html'
    icon = 'repeat'
    row_lists = (SeriesChecklist,)
    page_size = 50

    @classmethod
    def next_panels(cls, view, form, obj, extra):
        """tasks/series_form.html in the new look: its row lists."""
        return formpanels.row_list_panels(cls, view, obj, extra)

    @classmethod
    def queryset(cls):
        return super().queryset().select_related(
            'site', 'production_department__site', 'system__site', 'unit__production_department__site',
            'equipment__production_department__site').prefetch_related('assignees')

    @classmethod
    def snapshot(cls, series):
        return services.series_snapshot(series)

    @classmethod
    def after_save(cls, request, series, created):
        services.replan(request.user, series, created=created)
        say_out_of_sight(request, series)

    @classmethod
    def filter_list(cls, request, objects):
        state = request.GET.get('state', '')
        if state == 'active':
            objects = objects.filter(is_active=True)
        elif state == 'paused':
            objects = objects.filter(is_active=False)
        else:
            state = ''
        objects = list(objects.order_by('title'))
        for series in objects:
            today = site_today(series.place_site)
            series.next_on = series.next_date(today - timedelta(days=1)) if series.is_active else None
        reached = read.reaching(objects)
        for series in objects:
            series.reached = reached[series.pk]
        return objects, {'state': state, 'tasks_url': ui.url_open(request.user, 'tasks:task_list'),
                         'ahead_days': platform.task_ahead_days(), 'unplanned': len(read.unplanned())}

    # The new look (core/listprops.py): the classic list's words (tasks/series_list.html), its rows as the island's.
    search_placeholder = _('Search recurring tasks')
    empty_text = _('A job that comes back: every day, on chosen weekdays, or on a day of the month.')

    @classmethod
    def list_filters(cls, view, context):
        return [L.choice('state', _('Status'), context['state'], [('', _('Active and paused')), ('active', _('Active')),
                                                                 ('paused', _('Paused'))])]

    list_sorts = {'title': 'title', 'next': 'next_on', 'status': 'is_active'}

    @classmethod
    def list_rows(cls, view, objects, context):
        from .templatetags.tasks import out_of_reach, people, place_context, place_label, rule_text
        day = lambda value: formats.date_format(value, 'DATE_FORMAT')     # noqa: E731
        rows = []

        def assignees(names, unreached, seen_by):
            nobody = None if seen_by else L.chip('warning', gettext('Nobody'))
            if not names:
                return L.cell(chip=nobody)
            return L.cell(names, sub=unreached, chips=[nobody] if nobody else [])
        for series in objects:
            place, names = series.place, people(series.assignees.all())
            unreached = [str(line) for line in out_of_reach(series.reached)]
            actions = []
            if context.get('can_delete'):
                actions.append(L.link(view.url('delete', series.pk), gettext('Delete %(name)s') % {'name': series.title},
                                      'trash', danger=True, word=gettext('Delete')))
            # urgent and high as a chip after the title (the classic list marks them in colour), the others a sub-line
            marked = PRIORITY_CHIPS.get(series.priority)
            title = L.title(view, context, series, series.title, sub=[series.get_category_display(), *(
                () if marked else (series.get_priority_display(),))])
            title['chips'] = [L.chip(marked, series.get_priority_display())] if marked else []
            rows.append(L.row(series.pk, {
                'title': title,
                'repeats': L.cell(rule_text(series), sub=[series.span_said]),
                'place': L.cell(place_label(place), sub=[place_context(place)]),
                'assignees': assignees(names, unreached, series.reached.seen_by),
                'next': L.cell(day(series.next_on) if series.next_on else '–'),
                'status': L.cell(chip=L.chip('ok', gettext('Active')) if series.is_active
                                 else L.chip('neutral', gettext('Paused'))),
            }, actions))
        return {'tabs': task_tabs(view.request, current=None), 'notices': unplanned_notices(view.request.user, context.get('unplanned')),
                'how': [L.how(_('A recurring task is planned %(days)s days ahead. Those tasks are on the page Tasks.') % {
                            'days': context['ahead_days']}, _('How far ahead'), figures=False),
                        L.how(_('From today on, the tasks nobody has touched are planned again. The others stay as they are.'),
                              _('When it is changed or paused'), figures=False)],
                'columns': [L.column('title', _('Recurring task')), L.column('repeats', _('Repeats')),
                            L.column('place', _('Location')), L.column('assignees', _('Assignees')),
                            L.column('next', _('Next')), L.column('status', _('Status'))],
                'rows': rows}


def unplanned_notices(user, count):
    """[the notice of the recurring tasks whose tasks for today are not made], for every page of tasks: the scheduled job is behind
    (tasks.read.unplanned), and the pages only read, so what they count and list misses those tasks until it runs."""
    return [L.notice('unplanned', 'warning', *L.at_the_server(user, ngettext(
        '%(count)s recurring task is not planned up to today: its tasks are missing here.',
        '%(count)s recurring tasks are not planned up to today: their tasks are missing here.', count) % {'count': count}))] if count else []


def task_tabs(request, current):
    """The link tabs of Operations › Tasks on the recurring tasks' page in the new look: Today, Open and Completed (the
    Tasks page's views, for a person who may read tasks) and Recurring tasks; `current` is the view shown (None: the
    recurring tasks)."""
    base, items = reverse('tasks:task_list'), []
    if request.user.has_perm('tasks.view_task'):
        items = [(base if key == read.TODAY else f'{base}?view={key}', label, None, key == current)
                 for key, label in ((read.TODAY, _('Today')), (read.OPEN, _('Open')), (read.COMPLETED, _('Completed')))]
    items.append((reverse('tasks:taskseries_list'), _('Recurring tasks'), None, current is None))
    return L.tabs(_('Tasks'), items)
