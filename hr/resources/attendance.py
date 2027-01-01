from datetime import timedelta

from django.contrib import messages
from django.db.models import BooleanField, ExpressionWrapper, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _

from core import listprops as L, navigation
from core.crud import Mount, Resource, mount_of, mounted_name
from core.dates import read_day
from farm.models.site import zone_of
from farm.stock.dates import site_today

from .. import clock, read, rules, scope, services
from ..templatetags.hr import on_clock
from ..forms.attendance import AttendanceRecordForm
from ..models import AttendanceRecord, ClockOutProposal, SchedulingSettings
from ..names import by_name, person_match


class AttendanceRecordResource(services.PersonFirst, Resource):
    """The Attendance page: the stretches of presence of the viewer's team, newest first, over the last days or the days
    asked for. Typed by a lead (Create, with a reason), corrected (Edit, logged with before and after) or voided (Delete);
    a person's own clock-in and clock-out are on the Today page. The same read permission opens Today and this page, so the
    page heading is the menu entry's, not the first entry that shares the permission. Every write is hr.services'
    (enter_presence, correct_presence, void_presence): the tab reads the form and hands it over."""

    model = AttendanceRecord
    form_class = AttendanceRecordForm
    name, plural = _('attendance record'), _('attendance records')
    url_prefix = 'hr/time/attendance'
    mounts = (Mount(scope.PRODUCTION, 'production/team/attendance'),)
    list_template = 'hr/attendance_list.html'
    list_above_next = 'hr/_attendance_above.html'
    page_size = 50
    icon = 'user-check'
    private_fields = tuple(services.PRIVATE_PUNCH)
    service_writes = True
    DAYS = 14

    @classmethod
    def menu_place(cls, mount=None):
        return navigation.page(cls.url_name('list', mount))

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('employee__user')

    @classmethod
    def scoped(cls, request, objects):
        # the day that decides who sees a stretch is the day that governs its clock-in (hr.read.governed: the placement of
        # the company's day, the day on that site's clock), as the services decide who may enter or correct it; a stretch
        # still open is also reached by whoever reaches the person today (scope.stretches)
        return scope.stretches(request.user, read.governed(objects), scope.realm_for(request))

    @classmethod
    def create_record(cls, request, form):
        values = form.cleaned_data
        saved = services.enter_presence(request.user, values['employee'], values['clock_in'], values['clock_out'],
                                        values['note'])
        cls.tell(request, form)
        return saved

    @staticmethod
    def tell(request, form):
        for text in form.told:
            messages.info(request, text)

    @classmethod
    def change_record(cls, request, form, current):
        values = form.cleaned_data
        saved = services.correct_presence(request.user, current, values['clock_in'], values['clock_out'], values['note'])
        cls.tell(request, form)
        return saved

    @classmethod
    def delete_record(cls, request, record, seen):
        services.void_presence(request.user, record, seen)

    @classmethod
    def allowed(cls, request, obj, action):
        return not services.own_record(request.user, obj.employee)

    @classmethod
    def form(cls, request, *args, **kwargs):
        kwargs.setdefault('user', request.user)
        kwargs.setdefault('realm', scope.realm_for(request))
        return cls.form_class(*args, **kwargs)

    @classmethod
    def search(cls, objects, query):
        return objects.filter(person_match(query, 'employee__'))

    @classmethod
    def filter_list(cls, request, objects):
        today = site_today(None)
        first = read_day(request.GET.get('from', ''), request) or today - timedelta(days=cls.DAYS)
        last = read_day(request.GET.get('to', ''), request) or today
        # whole days on the company's clock: the list is a log of stretches, not a day's roster. A stretch still open
        # runs on through the days asked for, so it is listed whenever it began: a forgotten clock-out is closed here,
        # however old it is (the page says which they are, by the one rule: hr.rules.forgotten_before).
        zone = zone_of(None)
        objects = objects.filter(Q(clock_in__gte=clock.start_of_day(first, zone)) | Q(clock_out__isnull=True),
                                 clock_in__lt=clock.start_of_day(last + timedelta(days=1), zone))
        too_old = rules.forgotten_before(timezone.now(), SchedulingSettings.get().forgotten_after_hours)
        objects = objects.annotate(forgotten=ExpressionWrapper(Q(clock_out__isnull=True, clock_in__lt=too_old),
                                                               output_field=BooleanField()),
                                   # when the person says they left (hr.services.propose_clock_out): beside an open stretch,
                                   # and beside a closed one that was closed with another time
                                   said_left=Subquery(ClockOutProposal.objects.filter(record=OuterRef('pk')).values('left_at')[:1]))
        # each record carries `zone_name`, the clock that governs it (hr.read.governed, by `scoped`), so the page shows
        # the times on the site's clock
        return objects, {'first': first, 'last': last}

    # --- the list in the new look (core/listprops.py), the words of hr/attendance_list.html -------------------------
    search_placeholder = _('Search by name or number')
    empty_text = _('The clock-ins of your team in these days appear here.')
    all_at = ''                     # it opens on the last days; the two dates above ask for others

    @classmethod
    def list_filters(cls, view, context):
        return [L.day('from', _('From'), context['first']), L.day('to', _('To'), context['last'])]

    list_sorts = {'employee': by_name('employee__'), 'in': 'clock_in', 'out': 'clock_out', 'how': 'via'}

    @classmethod
    def list_rows(cls, view, objects, context):
        def moment(value, record):
            return formats.date_format(on_clock(value, record.zone_name), 'DATETIME_FORMAT')

        def clock_out(record):
            said = [] if record.said_left in (None, record.clock_out) else [
                gettext('Time given by the person: %(left)s') % {'left': moment(record.said_left, record)}]
            if record.clock_out:
                return L.cell(moment(record.clock_out, record), sub=said)
            if record.forgotten:
                return L.cell(chip=L.chip('warning', _('Clock-out forgotten')), sub=said)
            return L.cell(chip=L.chip('ok', _('In')), sub=said)

        confirm = mounted_name('hr:clock_out_confirm', mount_of(view.request))

        rows = []
        for record in objects:
            may = lambda action: context.get(f'can_{action}') and cls.allowed(view.request, record, action)  # noqa: E731
            rows.append(L.row(record.pk, {
                'employee': L.cell(record.employee.full_name, strong=True,
                                   href=L.opens(view, context, record)),
                'in': L.cell(moment(record.clock_in, record)),
                'out': clock_out(record),
                # the reason a time was typed by hand, or corrected: the evidence for hours that are paid and inspected
                'how': L.cell(record.get_via_display(), sub=[record.note] if record.note and services.may_read_note(
                    view.request.user, record, context.get('can_change')) else ()),
            }, [*([L.link(f'{reverse(confirm, args=[record.pk])}?list', _('Close with this time'), 'user-check', labelled=True)]
                  if record.said_left and not record.clock_out and may('change') else []),
                *([L.link(view.url('edit', record.pk), _('Correct'), 'pencil')] if may('change') else []),
                *([L.link(view.url('delete', record.pk), _('Void'), 'trash', danger=True)] if may('delete') else [])],
                status='warning' if record.forgotten and not record.clock_out else None))
        return {'columns': [L.column('employee', _('Employee')), L.column('in', _('Clock in')),
                            L.column('out', _('Clock out')), L.column('how', _('How'))], 'rows': rows}
