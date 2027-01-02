from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.urls import path
from django.utils import dateformat, formats
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from core import audit, dialogs, listprops as L
from core.crud import DRAFT, Resource, ResourceView, done
from core.durations import minutes_said
from farm.stock.dates import site_today

from .. import norway, rules, services
from ..forms.scheduling import HolidayForm, NorwayHolidaysForm, SchedulingSettingsForm, ShiftForm, WorkingTimeGroupForm
from ..models import Holiday, LeaveType, SchedulingSettings, Shift, WorkingTimeGroup


class ShiftResource(Resource):
    """The shift patterns of the roster (a hidden menu entry: reached from Shift planning settings)."""

    model = Shift
    form_class = ShiftForm
    name, plural = _('shift'), _('shifts')
    url_prefix = 'hr/settings/shifts'
    search_fields = ['name', 'code']
    list_template = 'hr/shift_list.html'
    icon = 'timer'
    search_placeholder = _('Search by name or code')
    empty_text = _('A shift is a start and an end on the wall clock of the site, with a break. Add the shifts the roster uses.')

    @classmethod
    def edited(cls, request, record, write, seen):
        """An edit of the times is asked what it does to the plans on the shift (hr.services.shift_changed): refused once
        days with it are behind, else saved and the rules the coming plans now break are said."""
        saved = write()
        cls.warn_of_break(request, saved)
        count, codes = services.shift_changed(record, saved)
        if count:
            messages.warning(request, ngettext(
                '%(count)d coming day planned on this shift now breaks a rule: %(rules)s Look at it on the Shift schedule.',
                '%(count)d coming days planned on this shift now break a rule: %(rules)s Look at them on the Shift schedule.',
                count) % {'count': count, 'rules': ' '.join(rules.text_of(code) for code in codes)})
        return saved

    @classmethod
    def after_commit(cls, request, obj, created):
        if created:
            cls.warn_of_break(request, obj)

    @staticmethod
    def warn_of_break(request, shift):
        """A shift whose break is shorter than the settings ask for is saved, and said (LAW-18): it warns, never refuses."""
        least = rules.break_missing(shift.span_minutes, shift.break_minutes, SchedulingSettings.get())
        if least == 1:
            messages.warning(request, _('A shift this long needs a break (Shift planning settings, Breaks): %(shift)s has none.')
                             % {'shift': shift.name})
        elif least is not None:
            messages.warning(request, _('A shift with this much work needs a break of at least %(least)s (Shift planning settings, '
                                        'Breaks): %(shift)s has %(has)s.')
                             % {'least': minutes_said(least), 'shift': shift.name, 'has': minutes_said(shift.break_minutes)})

    list_sorts = {'shift': 'name', 'hours': 'starts_at', 'break': 'break_minutes', 'status': 'status'}

    @classmethod
    def list_rows(cls, view, objects, context):
        hour = lambda moment: formats.time_format(moment, 'TIME_FORMAT')   # noqa: E731
        return {'columns': [L.column('shift', _('Shift')), L.column('hours', _('Hours')),
                            L.column('break', _('Break (minutes)'), numeric=True),
                            L.column('grace', _('Grace (minutes)'), numeric=True), L.column('status', _('Status'))],
                'rows': [L.row(shift.pk, {
                    'shift': {**L.title(view, context, shift, shift.name), 'chips': [L.chip('note', shift.code)]},
                    'hours': L.cell(f'{hour(shift.starts_at)}–{hour(shift.ends_at)}',
                                    sub=[_('next day')] if shift.ends_at <= shift.starts_at else []),
                    'break': L.cell(shift.break_minutes), 'grace': L.cell(shift.grace_minutes),
                    'status': L.cell(chip=L.chip(L.STATUS_CHIP.get(shift.status, 'neutral'), shift.get_status_display())),
                }, L.edit_delete(view, context, shift, shift.name)) for shift in objects]}


class NorwayHolidaysView(ResourceView):
    """Add Norway's public holidays of a year to the list (the add permission): the days with a tick each, shown first
    (hr.forms.scheduling.NorwayHolidaysForm), then one holiday a ticked day, each recorded as one typed in is. All or none;
    a day that is a holiday already is left as it is."""

    action = 'add'

    def page(self, form, refused=False):
        return dialogs.page(self.request, 'hr/holiday_norway.html', self.context(
            form=form, heading=gettext('Add Norway’s public holidays'), back_url=self.url('list')), refused=refused)

    def get(self, request):
        return self.page(NorwayHolidaysForm())

    def post(self, request):
        form = NorwayHolidaysForm(request.POST)
        if DRAFT in request.POST:
            return self.page(form)
        if not form.is_valid():
            return self.page(form, refused=True)
        days, r = form.cleaned_data['days'], self.resource
        try:
            with audit.source_language():             # the row holds the product's English, said in every reader's language
                names = dict(norway.public_holidays(form.shown_year))
            with transaction.atomic():
                for day, _name in days:
                    holiday = Holiday.objects.create(day=day, name=names[day], created_by=request.user, updated_by=request.user)
                    audit.record_create(request.user, holiday, r.recorded(holiday), entity_type=r.entity_type())
        except IntegrityError:
            form.add_error(None, gettext('Someone added one of these days at the same time. Look at the list again.'))
            return self.page(form, refused=True)
        if days:
            messages.success(request, ngettext('%(count)d holiday added.', '%(count)d holidays added.', len(days))
                             % {'count': len(days)})
        else:
            messages.info(request, gettext('These days are holidays already: nothing was added.'))
        return done(request, self.url('list'))


class HolidayResource(Resource):
    """The days that are not working days, typed in by HR (a hidden menu entry)."""

    model = Holiday
    form_class = HolidayForm
    name, plural = _('holiday'), _('holidays')
    url_prefix = 'hr/settings/holidays'
    search_fields = ['name']
    list_template = 'hr/holiday_list.html'
    list_above_next = 'hr/_holiday_above.html'
    icon = 'calendar'
    page_size = 50
    search_placeholder = _('Search by name')
    empty_text = _('Add the public holidays and other days off of the company; a leave request is not charged for them.')

    list_sorts = {'day': 'day', 'site': 'site__name'}

    @classmethod
    def list_rows(cls, view, objects, context):
        return {'columns': [L.column('day', _('Day')), L.column('holiday', _('Holiday')), L.column('site', _('Site'))],
                'rows': [L.row(holiday.pk, {
                    'day': L.cell(formats.date_format(holiday.day, 'DATE_FORMAT'), sub=[dateformat.format(holiday.day, 'l')]),
                    'holiday': L.title(view, context, holiday, holiday.shown_name),
                    'site': L.cell(holiday.site.name if holiday.site else _('Every site')),
                }, L.edit_delete(view, context, holiday, holiday.shown_name)) for holiday in objects]}

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('site')

    @classmethod
    def urls(cls):
        return [path(f'{cls.url_prefix}/norway/', NorwayHolidaysView.as_view(resource=cls), name='holiday_norway'),
                *super().urls()]


class WorkingTimeGroupResource(Resource):
    """The working time groups: whose ordinary hours are not the company's standard week (a hidden menu entry, reached from
    Shift planning settings). A person is put in one on their own form (Employment)."""

    model = WorkingTimeGroup
    form_class = WorkingTimeGroupForm
    name, plural = _('working time group'), _('working time groups')
    url_prefix = 'hr/settings/working-time'
    search_fields = ['name', 'code']
    list_template = 'hr/working_time_group_list.html'
    icon = 'clock'
    search_placeholder = _('Search by name or code')
    empty_text = _('A working time group is the ordinary hours of a kind of work, such as shift work with a shorter week. '
                   'Everyone in no group has the standard week of Shift planning settings.')

    @classmethod
    def list_queryset(cls, request):
        """With how many people are in it (nobody who has left). The list's only: a counted row cannot be locked for a save."""
        return super().list_queryset(request).annotate(people=Count('employees', filter=Q(employees__is_deleted=False) & (
            Q(employees__left_on__isnull=True) | Q(employees__left_on__gte=site_today(None)))))

    @classmethod
    def list_rows(cls, view, objects, context):
        return {'columns': [L.column('group', _('Working time group')), L.column('week', _('Week'), numeric=True),
                            L.column('averaged', _('Averaged over (weeks)'), numeric=True),
                            L.column('day', _('Longest day'), numeric=True),
                            L.column('longest', _('Longest single week'), numeric=True),
                            L.column('people', _('People'), numeric=True), L.column('status', _('Status'))],
                'rows': [L.row(group.pk, {
                    'group': L.title(view, context, group, group.shown_name, sub=[group.code, group.shown_basis] if group.basis else [group.code]),
                    'week': L.cell(minutes_said(group.week_minutes)), 'averaged': L.cell(group.averaging_weeks),
                    'day': L.cell(minutes_said(group.max_day_minutes)), 'longest': L.cell(minutes_said(group.max_week_minutes)),
                    'people': L.cell(group.people),
                    'status': L.cell(chip=L.chip(L.STATUS_CHIP.get(group.status, 'neutral'), group.get_status_display())),
                }, L.edit_delete(view, context, group, group.shown_name)) for group in objects]}


class SchedulingSettingsResource(Resource):
    """The one row of scheduling limits: it is changed, never added or deleted. The page shows it with the lists it
    leads to."""

    model = SchedulingSettings
    form_class = SchedulingSettingsForm
    name, plural = _('scheduling settings'), _('scheduling settings')
    url_prefix = 'hr/settings/scheduling'
    actions = ('change',)
    list_template = 'hr/settings_list.html'
    list_template_next = 'hr/settings_next.html'
    icon = 'settings'
    HOLIDAYS = 10            # the coming holidays named here; the page says how many more there are, and where

    @classmethod
    def filter_list(cls, request, objects):
        coming = Holiday.objects.filter(day__gte=site_today(None)).select_related('site')
        shown = list(coming[:cls.HOLIDAYS])
        return objects, {'notices_over': cls.looser_notices(objects), 'shifts': Shift.objects.all(), 'holidays': shown, 'more_holidays': coming.count() - len(shown),
                         'leave_types': LeaveType.objects.all(), 'working_time_groups': WorkingTimeGroup.objects.all()}

    @staticmethod
    def looser_notices(settings):
        """Each limit looser than the value it starts with (LAW-18), above them all."""
        return [L.notice('looser', 'warning', gettext('%(limit)s: looser than the starting value (%(start)s).') % {
                    'limit': field.verbose_name, 'start': start}, detail=gettext(
                        'The starting value follows the Working Environment Act. This needs a written agreement that allows it.'))
                for row in settings for field, start in row.looser()]

    @classmethod
    def after_commit(cls, request, obj, created):
        """A limit looser than the one it starts with is saved and said (LAW-18); the change is in the activity log."""
        looser = obj.looser()
        if looser:
            messages.warning(request, _('Looser than the starting values, which follow the Working Environment Act: %(limits)s. '
                                        'This needs a written agreement that allows it.') % {
                'limits': ', '.join(f'{field.verbose_name}: {getattr(obj, field.name)} ({start})' for field, start in looser)})
