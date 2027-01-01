"""Water chemistry › Temperature days used for withdrawal (the cross check's XCK-7): the closed days of the temperature
probes (ProbeDay) a medicine's degree-days are counted from (farm/water/degree_days.py), newest first: the day's mean, how
much of the day was measured, whether it counts and why not, how it was made, and a voided one with who, when and why. Asked
of one unit (the days of the places its degree-days read, `degree_days.probe_days_among`), of one system, or of every place;
linked from the unit's and the system's Water page and from their history. A day is never edited: whoever may void a water
sample has one worked out again (`work_out_again`), through the withdrawal guard and with a reason; days from before the
closing are written by `manage.py probe_days backfill` alone. A catch-up of the closing under way is said above the list.
Read with the water samples' right, sealed as they."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _, ngettext

from core import dialogs
from core.crud import done, render_page
from core.dates import read_day
from core.query import paged
from core.templatetags.dates import company_clock
from core.ui import is_next
from core.people import recorder

from .. import words
from ..forms.water import DayAgainForm
from ..models import ProbeDay, ProbeDayClosing, System, Tank
from ..models.site import zone_of
from ..stock.dates import shown_date
from ..templatetags.stock import number
from . import degree_days, parameters, services, unshown
from .views import PAGE_SIZE, VIEW, VOID, _context, _next, history_url

FILTERS = ('unit', 'system', 'from', 'to', 'voided')
RELATED = ('point__unit', 'point__system', 'point__equipment', 'system', 'created_by', 'voided_by')
TEMPERATURE = parameters.get(parameters.TEMPERATURE)


@dataclass
class Row:
    """One closed day of one probe, as both looks say it."""
    day: object                       # the ProbeDay
    place: str
    measured: str
    not_counted: str                  # why it does not count, '' when it does
    made: str
    voided: str
    again_url: str = ''               # the dialog that works it out again; '' for who may not, and for a voided one


def _when(moment):
    return formats.date_format(company_clock(moment), 'DATETIME_FORMAT')


def why_not(row):
    """Why a probe's day does not count (farm/water/services.py `_probe_rows`, the rule), '' when it does."""
    if row.counts:
        return ''
    if not row.ranged:
        return _('the sensor has no range set')
    if row.hours < row.hours_needed or row.covered_seconds < row.hours_needed * 3600:
        return _('too little of the day was measured')
    if not TEMPERATURE.low <= row.mean_c <= TEMPERATURE.high:
        return _('the mean is not a possible water temperature')
    return _('it did not meet the rule of the day it was closed')


def row_of(row):
    params = {'hours': row.hours, 'needed': row.hours_needed, 'covered': formats.number_format(row.covered_seconds / 3600, 1),
              'minutes': round(row.hold_seconds / 60)}
    made = [f'{row.get_how_display()} · {row.created_by.get_username()}' if row.created_by else row.get_how_display(),
            _when(row.created_at), row.note]
    return Row(row, str(row.point or row.system),
               _('%(hours)s of 24 hours with a good reading, %(covered)s h covered (%(needed)s asked; a reading stands for at '
                 'most %(minutes)s min)') % params,
               why_not(row), ' · '.join(filter(None, made)),
               '' if row.voided_at is None else _('voided by %(name)s on %(when)s: %(reason)s') % {
                   'name': recorder(row.voided_by), 'when': _when(row.voided_at),
                   'reason': row.void_reason})


def closed_text(clocks=None):
    """Until which day the daily job has closed the days, a sentence a clock (`clocks`: only those), and the rule of the last
    closing; that none is closed yet when there is none."""
    closings = ProbeDayClosing.objects.order_by('timezone', '-day').distinct('timezone')
    last = closings if clocks is None else closings.filter(timezone__in=clocks)
    if not last:
        return [_('No day is closed yet: the daily job closes a day once it is over.')]
    return [_('The days up to %(day)s are closed (%(zone)s). A day counts with a good reading in at least %(hours)s hours; a '
              'reading stands for at most %(minutes)s min.') % {
        'day': shown_date(closing.day), 'zone': closing.timezone, 'hours': closing.hours_needed,
        'minutes': round(closing.hold_seconds / 60)} for closing in last]


def catching_up():
    """What a catch-up of the closing under way says, a sentence a clock with days left: since when, and how many. Of every
    clock, whatever place the page is of: a withdrawal waits for the whole of it."""
    found = degree_days.catch_ups()
    return [ngettext(
        'The closing of the days is catching up after a stop, since %(since)s: %(count)d day up to %(through)s (%(zone)s) is not '
        'closed yet. A medicine withdrawal counted in degree-days frees no fish until it is done.',
        'The closing of the days is catching up after a stop, since %(since)s: %(count)d days up to %(through)s (%(zone)s) are not '
        'closed yet. A medicine withdrawal counted in degree-days frees no fish until it is done.', each.left) % {
            'since': _when(each.since), 'count': each.left, 'through': shown_date(each.through), 'zone': each.clock}
            for each in [each for each in found if each.left] or found]


def _filtered(params, request):
    """(the days the filters choose, the unit or system they are of, the choices). A value that names nothing there is
    dropped (a stale link shows everything)."""
    units = list(Tank.objects.select_related('production_department__site').order_by('code'))
    systems = list(System.objects.select_related('site').order_by('code'))
    of = {key: next((each for each in every if str(each.pk) == params[key]), None)
          for key, every in (('unit', units), ('system', systems))}
    if of['unit'] is not None:
        of['system'] = None                        # one place: the unit's
    params.update({key: str(owner.pk) if owner is not None else '' for key, owner in of.items()})
    unit, system = of['unit'], of['system']
    days = (degree_days.probe_days_among([unit]) if unit is not None else
            ProbeDay.objects.filter(Q(system=system) | Q(point__system=system)) if system is not None else
            ProbeDay.objects.all())
    if params['voided'] != '1':
        params['voided'] = ''
        days = days.filter(voided_at__isnull=True)
    for key, lookup in (('from', 'day__gte'), ('to', 'day__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            days = days.filter(**{lookup: day})
    choices = {'unit': [(str(each.pk), f'{each.code} · {each.name}') for each in units],
               'system': [(str(each.pk), f'{each.code} · {each.name}') for each in systems]}
    return days, unit or system, choices


def _times(params, zone):
    """(from, until) of the days the filters choose, as moments on a clock: what was hidden in them is said of (unshown)."""
    def begins(day):
        return timezone.make_aware(datetime.combine(day, time.min), zone)
    return (begins(params['from'] or date(1900, 1, 1)),
            min(begins(params['to'] + timedelta(days=1)), timezone.now()) if params['to'] else timezone.now())


def _rows(request, days):
    """The Rows of a page, each live day with the dialog that works it out again for whoever may."""
    rows = [row_of(day) for day in days]
    if request.user.has_perm(VOID):
        back = urlencode({'next': request.get_full_path()})
        for row in rows:
            if row.day.voided_at is None:
                row.again_url = f"{reverse('farm:temperature_day_again', args=[row.day.pk])}?{back}"
    return rows


@permission_required(VIEW, raise_exception=True)
def temperature_days(request):
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    days, owner, choices = _filtered(params, request)
    page = paged(days.select_related(*RELATED).order_by('-day'), PAGE_SIZE, request.GET.get('page'))
    kept = {key: value for key, value in params.items() if value}
    site = None if owner is None else owner.production_department.site if isinstance(owner, Tank) else owner.site
    context = _context(
        rows=_rows(request, page.object_list), page=page, params=params, choices=choices, owner=owner,
        may_work_out=request.user.has_perm(VOID), catching_up=catching_up(),
        pager_query=urlencode(kept), filtered=bool(kept.keys() - {'voided'}), clear_url=reverse('farm:temperature_days'),
        closed=closed_text(None if owner is None else [degree_days.zone_key(site)]),
        history_url=history_url(owner) if owner is not None else reverse('farm:water'),
        count_line=ngettext('%(count)d day', '%(count)d days', page.paginator.count) % {'count': page.paginator.count})
    context['title'] = _('Temperature days used for withdrawal')
    context['unshown'] = unshown.lines(unshown.places(*_times(params, zone_of(site)), owner))
    if is_next(request):
        from .days_next import days_props
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': days_props(request, context)})
    return render_page(request, 'farm/temperature_days.html', context)


@permission_required(VOID, raise_exception=True)
def work_out_again(request, pk):
    """One closed day voided and worked out again from the sensor's readings (services.correct_probe_day): the reason is asked,
    and the withdrawal guard's question before anything is written. Nobody types a temperature here."""
    day = get_object_or_404(ProbeDay.objects.select_related(*RELATED), pk=pk)
    back = _next(request, reverse('farm:temperature_days'))
    context = _context(heading=_('Work out a temperature day again'), back_url=back, row=row_of(day), submit=words.WORK_OUT_AGAIN)
    if request.method == 'POST':
        form = DayAgainForm(request.POST)
        if form.is_valid():
            try:
                made = services.correct_probe_day(request.user, day, form.cleaned_data['reason'],
                                                  withdrawal_ack=form.cleaned_data['withdrawal_ack'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _said(context['row'], made))
                return done(request, back)
        return dialogs.page(request, 'farm/temperature_day_again.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/temperature_day_again.html', {**context, 'form': DayAgainForm()})


def _said(row, made):
    """What became of a day worked out again: its new mean and whether it counts, or that the sensor answers nothing for it."""
    where = {'place': row.place, 'day': shown_date(row.day.day)}
    if made is None:
        return _('%(day)s at %(place)s was voided: the sensor has no reading there on that day now. The day counts by what else '
                 'was measured there, or by the species’ assumed temperature.') % where
    where['mean'] = number(made.mean_c, 2)
    if made.counts:
        return _('%(day)s at %(place)s was worked out again: %(mean)s °C. It counts for the withdrawal.') % where
    return _('%(day)s at %(place)s was worked out again: %(mean)s °C. It does not count for the withdrawal: %(why)s.') % {
        **where, 'why': why_not(made)}
