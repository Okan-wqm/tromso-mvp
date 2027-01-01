"""Water chemistry › Temperature days used for withdrawal (the cross check's XCK-7): the closed days of the temperature
probes (ProbeDay) a medicine's degree-days are counted from (farm/water/degree_days.py), newest first: the day's mean, how
much of the day was measured, whether it counts and why not, how it was made, and a voided one with who, when and why. Asked
of one unit (the days of the places its degree-days read, `degree_days.probe_days_among`), of one system, or of every place;
linked from the unit's and the system's Water page and from their history. A read page: a day is never edited, and corrected
or backfilled only through the withdrawal guard (manage.py probe_days). Read with the water samples' right, sealed as they."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import permission_required
from django.db.models import Q
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _, ngettext

from core.crud import render_page
from core.dates import read_day
from core.query import paged
from core.templatetags.dates import company_clock
from core.ui import is_next

from ..models import ProbeDay, ProbeDayClosing, System, Tank
from ..models.site import zone_of
from ..stock.dates import shown_date
from . import degree_days, parameters, unshown
from .views import PAGE_SIZE, VIEW, _context, history_url

FILTERS = ('unit', 'system', 'from', 'to', 'voided')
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
                   'name': row.voided_by.get_username() if row.voided_by else 'system', 'when': _when(row.voided_at),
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


@permission_required(VIEW, raise_exception=True)
def temperature_days(request):
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    days, owner, choices = _filtered(params, request)
    page = paged(days.select_related('point__unit', 'point__system', 'point__equipment', 'system', 'created_by', 'voided_by')
                 .order_by('-day'), PAGE_SIZE, request.GET.get('page'))
    kept = {key: value for key, value in params.items() if value}
    site = None if owner is None else owner.production_department.site if isinstance(owner, Tank) else owner.site
    context = _context(
        rows=[row_of(row) for row in page.object_list], page=page, params=params, choices=choices, owner=owner,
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
