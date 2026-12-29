from django.contrib import messages
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from core import listprops, query
from core.crud import Mount, Resource
from core.dates import read_day, weekday_day
from farm.stock.dates import site_today

from .. import read, rules, scope, services, units
from ..forms.roster import ShiftAssignmentForm
from ..models import Employee, ShiftAssignment


class ShiftAssignmentResource(services.PersonFirst, Resource):
    """The Shift schedule: a week of the team as a table, one cell per person and day. A cell opens the plan of that
    person and day (a dialog; the list's create route takes `?employee=&day=` for an empty one). The rows are the people
    the viewer reaches (`scoped`, and per day for the week read, hr.scope.visible_days). Every write is hr.services'
    (plan_day, and plan_shifts for a cleared cell, as the batch plan): the rules run on every save (hr.rules, through
    hr.services.evaluate); the tab reads the form, hands it over and tells the warnings."""

    model = ShiftAssignment
    form_class = ShiftAssignmentForm
    name, plural = _('plan'), _('plans')
    url_prefix = 'hr/schedule'
    mounts = (Mount(scope.PRODUCTION, 'production/team/schedule'),)
    list_template = 'hr/roster.html'
    icon = 'calendar'
    private_fields = ('note',)
    service_writes = True

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('employee__user', 'shift')

    @classmethod
    def scoped(cls, request, objects):
        return scope.by_day(request.user, objects, 'employee', 'day', scope.realm_for(request))

    @classmethod
    def allowed(cls, request, obj, action):
        return not services.own_record(request.user, obj.employee)

    @classmethod
    def form(cls, request, *args, **kwargs):
        kwargs.setdefault('user', request.user)
        kwargs.setdefault('realm', scope.realm_for(request))
        if not args and kwargs.get('instance') is None and request.method == 'GET':
            kwargs.setdefault('initial', query.starting(cls.form_class, request.GET, ('employee', 'day')))
        return cls.form_class(*args, **kwargs)

    @classmethod
    def list_queryset(cls, request):
        start = read_day(request.GET.get('week'), request) or site_today(None)
        department = units.find(request.GET.get('department', ''))
        page = query.number(request.GET.get('page', ''), least=1) or 1
        return read.week(request.user, start, department, page, query=request.GET.get('q', '').strip(),
                         realm=scope.realm_for(request))

    @classmethod
    def search(cls, objects, query):
        return objects          # the search is part of the week's read (it narrows the people)

    @classmethod
    def filtered_out(cls, request, everything):
        return bool(request.GET.get('department'))      # the week is what it shows, not a filter

    @classmethod
    def filter_list(cls, request, objects):
        week = objects
        for row in week.rows:
            row.may_change = cls.allowed(request, row, 'change')      # nobody plans their own days (allowed)
        return week.rows, {'week': week, 'departments': units.choices(kinds=[scope.realm_for(request)], every=True),
                           'chosen_department': request.GET.get('department', ''),
                           'shifts': cls.shifts(), 'crew': cls.crew(request, week),
                           # the way to People on site for who reads the schedule and has no Today to find it on
                           'to_on_site': not request.user.has_perm('hr.view_attendancerecord')}

    CREW = 'hr.crew_shiftassignment'

    @classmethod
    def crew(cls, request, week):
        """The Crew block under the viewer's own week: in Production › Team, for a holder of Crew who is a worker (has an
        employee record: a crew is a worker's, so the platform admin gets none) (hr.read.crew_week)."""
        if scope.realm_for(request) != scope.PRODUCTION or not request.user.has_perm(cls.CREW):
            return None
        if not Employee.objects.filter(user=request.user).exists():
            return None
        return read.crew_week(request.user, week.start)

    @classmethod
    def shifts(cls):
        from ..models import Shift
        return Shift.objects.filter(status=Shift.Status.ACTIVE)

    @classmethod
    def plan(cls, request, employee, day, values, expected):
        """The cell through hr.services.plan_day, as the dialog knows it (`expected`: no plan yet, or the one edited); the
        warnings it was saved with are told (and are in its log entry)."""
        row, warnings = services.plan_day(request.user, employee, day, values['shift'], values['note'], expected)
        for finding in warnings:
            messages.warning(request, rules.text(finding))
        return row

    @classmethod
    def create_record(cls, request, form):
        values = form.cleaned_data
        return cls.plan(request, values['employee'], values['day'], values, None)

    @classmethod
    def change_record(cls, request, form, current):
        return cls.plan(request, current.employee, current.day, form.cleaned_data, current)

    @classmethod
    def unchanged(cls, request, form, current):
        """A cell saved with nothing changed: its warnings, and a refusal the rules give it now (a neighbouring day planned
        since), are told as its save told them; its plan is worked out and rolled back, nothing written (review R10-5)."""
        class Tried(Exception):
            pass
        try:
            with transaction.atomic():
                raise Tried(services.plan_day(request.user, current.employee, current.day, form.cleaned_data['shift'],
                                              form.cleaned_data['note'], current)[1])
        except Tried as tried:
            for finding in tried.args[0]:
                messages.warning(request, rules.text(finding))

    @classmethod
    def delete_record(cls, request, record, seen):
        services.clear_day(request.user, record, seen)

    # --- the new look (core.crud.ListView: list_template_next, list_next_props), the words of hr/roster.html ----------
    list_template_next = 'hr/roster_next.html'
    search_placeholder = _('Search by name or number')
    empty_text = _('The people of your team appear here with their plan for the week.')

    @classmethod
    def list_next_props(cls, view, objects, context):
        """The Shift schedule's island props (frontend/islands/pages/Roster.tsx): the week the classic page reads, its cells
        and words; a cell's plan and the empty day's "Plan this day" open the record's own page, not a dialog."""
        from django.middleware.csrf import get_token
        from django.template.defaultfilters import date as date_format, floatformat
        from django.urls import reverse
        from django.utils.translation import gettext

        from core.crud import mount_of, mounted_name
        request, week, L = view.request, context['week'], listprops

        def mounted(name, *args):
            return reverse(mounted_name(name, mount_of(request)), args=args)

        def hour(moment):
            return date_format(moment, 'TIME_FORMAT')

        def day_head(day):
            # one line: the weekday and dd.mm.yyyy, the one shape of a week's day header (core.dates.weekday_day)
            return {'key': day.isoformat(), 'head': weekday_day(day), 'sub': '', 'weekday': date_format(day, 'D')}

        chosen = context['chosen_department']

        def link(**changes):
            """This page with `changes`; its search and its department stay (the classic page's {% querystring %}), its
            look is the cookie's."""
            here = request.GET.copy()
            for name in ('page', 'ui'):
                here.pop(name, None)
            for name, value in changes.items():
                here[name] = value
            return f'?{here.urlencode()}'

        def cell(row, item):
            if not item.visible:
                return {'key': None}
            chip = None
            if item.state == 'leave':
                chip = {'kind': 'leave', 'text': gettext('On leave'), 'tone': None, 'title': (
                    gettext('%(shift)s planned: to be covered') % {'shift': item.shift.code}) if item.shift else None}
            elif item.state == 'shift':
                chip = {'kind': 'shift', 'text': item.shift.code, 'tone': item.shift.tone,
                        'title': f'{item.shift.name} {hour(item.shift.starts_at)}–{hour(item.shift.ends_at)}'}
            elif item.state == 'off':
                chip = {'kind': 'off', 'text': gettext('Off'), 'tone': None, 'title': None}
            found = {'key': f'{row.employee.pk}:{item.day.isoformat()}', 'chip': chip, 'href': None, 'add': None,
                     'fixed': not row.may_change,
                     'holiday': item.holiday.name if item.holiday else None,
                     'note': item.assignment.note or None if item.assignment is not None and services.may_read_note(
                         request.user, item.assignment, context['can_change']) else None,
                     'finding': item.finding_text or None, 'blocks': bool(item.blocks)}
            if item.assignment is not None and context['can_change'] and row.may_change:
                found['href'] = mounted('hr:shiftassignment_edit', item.assignment.pk)
            elif chip is None and context['can_add'] and row.may_change:
                found['add'] = {'href': f"{mounted('hr:shiftassignment_create')}?employee={row.employee.pk}"
                                        f"&day={item.day.isoformat()}", 'label': gettext('Plan this day')}
            return found

        rows = [{'key': str(row.employee.pk), 'name': row.employee.full_name,
                 'sub': row.department.name if row.department else gettext('Not placed'),
                 'hours': floatformat(row.planned_hours, '-1'),
                 'hoursFinding': row.week_text or None,
                 'cells': [cell(row, item) for item in row.cells]} for row in objects]
        paint = None
        if context['can_add'] or context['can_change'] or context['can_delete']:
            choices = [{'value': str(shift.pk), 'label': shift.code, 'title': shift.name, 'kind': 'shift', 'tone': shift.tone}
                       for shift in context['shifts']]
            choices.append({'value': 'off', 'label': gettext('Off'), 'title': None, 'kind': 'off', 'tone': None})
            if context['can_delete']:
                choices.append({'value': 'clear', 'label': gettext('Clear'), 'title': None, 'kind': 'clear', 'tone': None})
            paint = {'action': mounted('hr:roster_plan'), 'csrfToken': get_token(request), 'next': request.get_full_path(),
                     'label': gettext('Choose a shift, then the days'), 'choices': choices, 'clearSelection': gettext('Clear selection'),
                     'apply': gettext('Apply to the selected days')}
        text = gettext('%(shown)s of %(total)s people') % {'shown': week.shown, 'total': week.total}
        links = []
        if week.pages > 1:
            text = f"{text} · {gettext('Page')} {week.page}/{week.pages}"
            if week.page > 1:
                links.append({'href': link(week=week.start.isoformat(), page=week.page - 1), 'label': gettext('Previous')})
            if week.page < week.pages:
                links.append({'href': link(week=week.start.isoformat(), page=week.page + 1), 'label': gettext('Next')})
        crew = context.get('crew')
        crew_props = None
        if crew is not None:
            crew_props = {
                'title': gettext('Crew this week'), 'head': gettext('Colleague'), 'days': [day_head(day) for day in crew.days],
                'rows': [{'key': str(index), 'name': each.name, 'sub': str(each.department),
                          'cells': [{'kind': 'note', 'text': item.shift_code, 'sub': f'{hour(item.starts_at)}–{hour(item.ends_at)}'}
                                    if item else None for item in each.cells]} for index, each in enumerate(crew.rows)],
                'text': None if crew.rows else (gettext('Nobody else is placed in your department this week.') if crew.placed
                                                else gettext('You are not placed in a production department this week, '
                                                           'so you have no crew.'))}
        nothing = L.empty(view, context)
        return {
            'week': {'label': gettext('Week'),
                     'title': f"{date_format(week.start, 'DATE_FORMAT')} – {date_format(week.end, 'DATE_FORMAT')}",
                     'previous': {'href': link(week=week.previous.isoformat()), 'label': gettext('Previous week')},
                     'next': {'href': link(week=week.next.isoformat()), 'label': gettext('Next week')},
                     'print': gettext('Print')},
            'toolbar': L.toolbar(view, context, [L.choice('department', gettext('Department'), chosen,
                                                          [('', gettext('All departments'))], groups=context['departments'])],
                                 keep=[('week', week.start.isoformat())]),
            'line': {'text': text, 'links': links},
            'grid': {'label': str(cls.title(view.mount)), 'employeeHead': gettext('Employee'), 'hoursHead': gettext('Planned (h)'),
                     'days': [day_head(day) for day in week.days], 'rows': rows, 'paint': paint},
            'notices': {'title': gettext('What the marks say'), 'rows': [
                {'key': str(index), 'name': name, 'text': f'{when}: {said}'}
                for index, (name, when, said) in enumerate(week.notices)]} if week.notices else None,
            'empty': None if rows else {'title': nothing['title'], 'text': nothing['text'] or ''},
            'crew': crew_props,
        }
