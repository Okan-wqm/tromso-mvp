"""Company › Alarms › Alarms: every alarm, open ones first, with what happened to it (opened, notified, delivered or waiting,
escalated, acknowledged, snoozed, cleared), the console's Acknowledge and Snooze; Company › Alarms › Alarm snoozes: every
snooze, newest first, and whether it is in force. The pages say plainly that nothing is sent while no transport is
connected."""
import logging
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.conf import settings
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import followed, navigation, ui
from core.crud import render_page
from core.dates import company_today, company_zone, read_day
from core.dbgrid import PAGE_SIZE
from core.numbers import read_whole
from core.query import paged
from farm.stock.views import VIEW as MONITORING          # the monitoring wall's right: its live notice
from farm.water.read import limited_codes

from . import floods, pages, read, services, tally, watch
from .templatetags.alarm_watch import notice
from .rules import current as current_rules
from .models import Alarm, AlarmShelve

READ = 'alarms.view_alarm'
SNOOZES = 'alarms.view_alarmshelve'
STATES = ('open', 'all')
MOST = 'most'                                           # the third of the list's `Show`: the alarms counted by what opens them
logger = logging.getLogger(__name__)


def _context(**extra):
    place = navigation.place(READ)
    return {'title': place.entry.label, 'eyebrow': place.heading,
            'connected': read.connected(), **extra}


def units_note(user):
    """What the Alarms page says of the units that need a look on the Monitoring screen, from the strip's own reading
    (alarms.read.attention, in core.ui.attention_words: no second judgement), so a person who comes from a red strip
    never finds an empty page: {'text', 'status', 'url' (Monitoring, '' for a person who may not open it), 'unalarmed'
    (how many of them have critical or warning water and no open alarm of their own of that level: Attention.unalarmed;
    nothing is said of the rungs the engine never raises an alarm for)}; {'failed': True} when the reading fails
    (logged); None when no unit needs a look."""
    try:
        found = read.attention()
    except Exception:
        logger.exception('The units that need a look could not be read for the Alarms page.')
        return {'failed': True, 'url': reverse(ui.MONITORING) if ui.may_open(user, ui.MONITORING) else ''}
    words = [text for what, text in ui.attention_words(found) if what == ui.UNITS]
    if not words:
        return None
    return {'text': ' · '.join(words), 'status': 'critical' if found.critical else 'warning', 'unalarmed': found.unalarmed,
            'url': reverse(ui.MONITORING) if ui.may_open(user, ui.MONITORING) else ''}


def _listed(request, is_next, counted=''):
    """What the list shows, on its page and each time it asks for itself again (core.followed): the alarms of the page and
    the filter in the address, the floods, the alarm worker, and the open criticals for a screen reader."""
    state = request.GET.get('state', 'open')
    state = state if state in STATES else 'open'
    listed = read.Listed(state, counted)
    page = paged(listed, PAGE_SIZE, request.GET.get('page'))
    # Acknowledge on the row of an open alarm nobody has acknowledged yet, for who may (the one rule): one alarm a press.
    can_acknowledge = read.acknowledgeable(request.user, [alarm for alarm in page.object_list if not (
        alarm.is_cleared or alarm.acknowledgements_count)])
    read.mark_untold(page.object_list)
    context = _context(page=page, alarms=page.object_list, state=state, pager_query=f'state={state}',
                       can_acknowledge=can_acknowledge, floods=floods.open_floods(current_rules()),
                       criticals=read.open_criticals(),
                       worker=watch.state(), timings=settings.ALARM_WORKER, as_of=listed.now)
    shown = {'state': state, 'page': page.number, **({followed.COUNTED: listed.counted} if listed.counted else {})}
    if is_next:
        # the shared list page (alarms/pages.py), its safety lines first and the server's (alarms/_list_head_next.html)
        context |= {'follow_head': 'alarms/_list_head_next.html', 'follow_foot': 'alarms/_list_foot_next.html',
                    'flood_notices': pages.flood_notices(context['floods']),
                    'props': pages.alarm_list_props(request, page, state, context['title'], can_acknowledge)}
    template = 'crud/_list_part_next.html' if is_next else 'alarms/_alarm_list.html'
    return {**context, 'follow': followed.follow(request, 'alarms:alarm_list_part', template, is_next, **shown)}


def opens_most(request, is_next):
    """The Alarms page counted instead of listed (`?state=most`): which rules and limits opened most on the days asked
    (`from`, `to`, the company's; the last tally.DAYS by default), and whom they called, by name for who may read the
    alarm recipients (alarms/tally.py). It is of a time gone by, so it does not ask for itself again."""
    today, now = company_today(), timezone.now()
    last = min(read_day(request.GET.get('to', ''), request) or today, today)
    first = min(read_day(request.GET.get('from', ''), request) or last - timedelta(days=tally.DAYS - 1), last)
    clipped = (last - first).days >= tally.MOST_DAYS
    if clipped:
        first = last - timedelta(days=tally.MOST_DAYS - 1)
    start, end = (timezone.make_aware(datetime.combine(day, time.min), company_zone()) for day in (first, last + timedelta(days=1)))
    end = min(end, now)
    found = tally.counted(start, end)
    page = paged(found.rows, PAGE_SIZE, request.GET.get('page'))
    rows = tally.named(page.object_list)
    read.mark_untold([row.newest for row in rows])
    lines = pages.most_lines(request.user, rows, limited_codes())
    context = _context(page=page, lines=lines, first=first, last=last, state=MOST, columns=pages.most_columns(),
                       clipped=pages.most_clipped(tally.MOST_DAYS) if clipped else '',
                       said=pages.most_said(found.alarms, start, end), tuned=pages.most_tuned(request.user), tuned_words=pages.TUNED,
                       people=pages.most_people(request.user, found.people),
                       pager_query=urlencode({'state': MOST, 'from': first.isoformat(), 'to': last.isoformat()}))
    if is_next:
        return render_page(request, 'crud/list_next.html', {
            **context, 'group': context['eyebrow'], 'list_above': 'alarms/_most_above.html',
            'props': pages.most_props(request, context)})
    return render_page(request, 'alarms/alarm_most.html', context)


@permission_required(READ, raise_exception=True)
def alarm_list(request):
    is_next = ui.is_next(request)
    if request.GET.get('state') == MOST:
        return opens_most(request, is_next)
    # The units that need a look are read for the page alone, and dated there: the strip asks for them every 30 s, and the
    # list's own asking must stay cheap (`units_note` reads the water of every unit).
    context = {**_listed(request, is_next), 'units_note': units_note(request.user)}
    if is_next:
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'units_notices': pages.units_notices(context['units_note'], context['as_of']),
                                                            'list_above': 'alarms/_list_above_next.html'})
    return render_page(request, 'alarms/alarm_list.html', context)


@permission_required(READ, raise_exception=True)
def alarm_list_part(request):
    """The list alone, as the page asks for it again (frontend/poll.ts, core.followed): the filter and the page it stands on."""
    is_next, counted = followed.asked(request)
    return followed.answer(request, _listed(request, is_next, counted))


def _alarm_of(request, pk):
    """The alarm `pk`, for who holds Alarms: Read, and for a person it was sent to who does not: that alarm and no other
    (audit of 2026-12-26, ALM-8: the worker who was called got a 403 on the alarm's page and on acknowledging it). Read
    through the seal either way; 403 for anybody else, whether or not there is such an alarm."""
    alarms = Alarm.objects.select_related('site', 'production_department', 'point', 'sensor_event')
    if request.user.has_perm(READ):
        return get_object_or_404(alarms, pk=pk)
    alarm = alarms.filter(pk=pk).first()
    if alarm is None or not read.may_acknowledge(request.user, alarm):
        raise PermissionDenied
    return alarm


def alarm_detail(request, pk):
    """One alarm and everything that happened to it (`_alarm_of` says who may)."""
    [alarm] = read.mark_untold([_alarm_of(request, pk)])
    events = read.history(alarm)
    mine = alarm.acknowledgements.filter(user=request.user).first()
    now = timezone.now()
    return render_page(request, 'alarms/alarm_detail.html', _context(
        alarm=alarm, events=events, is_open=read.is_open(alarm), level=read.level(alarm),
        nobody=read.nobody_notified(alarm),
        can_acknowledge=mine is None and read.may_acknowledge(request.user, alarm),
        mine=mine, note=read.note_of(mine) if mine is not None else None,
        snooze=read.snoozes([alarm.pk], now).get(alarm.pk), can_snooze=request.user.has_perm(read.SHELVE),
        may_snooze=read.may_snooze(request.user, alarm, now),
        longest_snooze=current_rules().shelve_max(alarm.severity) // timedelta(minutes=1),
        water_url=_water_around(request, alarm), contacts=_contacts_of(request, alarm)))


def _contacts_of(request, alarm):
    """Whom to call at the alarm's site: the part of the site's read page that says so (its manager, e-mail and phone, then
    its contacts), for who may read the site; [] for an alarm at no site."""
    from core import readable
    from farm.resources.site import SiteResource

    if alarm.site_id is None or not request.user.has_perm(SiteResource.perm('view')):
        return []
    site = SiteResource.visible(request).filter(pk=alarm.site_id).first()
    if site is None:
        return []
    return [{**part, 'title': _('Contacts at %(site)s') % {'site': site.name}}
            for part in readable.parts(SiteResource, request, site, only={SiteResource.read_first})]


def _water_around(request, alarm):
    """In the new look, the water of the alarm's unit 12 hours each side of its opening (Tank › Water,
    `farm:tank_water?around=` the opening moment on the site's clock, dd.mm.yyyy HH:MM as the date box writes it), for a
    person who may read the water; '' for an alarm at no unit (a loop's, a device's) and in the classic look."""
    from django.utils import formats, timezone

    from farm.models.site import zone_of
    from farm.models.water_point import site_of

    if not ui.is_next(request) or not request.user.has_perm('farm.view_watermeasurement'):
        return ''
    point = alarm.point or getattr(getattr(alarm.sensor_event, 'binding', None), 'point', None)
    if point is None or not point.unit_id:
        return ''
    opened = timezone.localtime(alarm.opened_at, zone_of(site_of(point.unit))).replace(tzinfo=None)
    return f"{reverse('farm:tank_water', args=[point.unit_id])}?{urlencode({'around': formats.localize_input(opened)})}"


@require_POST
def alarm_acknowledge(request, pk):
    """The console's acknowledgement (app 'console', no device), with the note there may be: who holds Alarms: Edit, or a person it was sent to
    (`_alarm_of`, and the service's own rule, read.may_acknowledge)."""
    alarm = _alarm_of(request, pk)
    try:
        services.acknowledge(alarm, request.user, app='console', note=request.POST.get('note', ''))
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Alarm acknowledged.'))
    if request.POST.get('state') in STATES:                       # pressed on its row: back to that page of the list
        where = {name: request.POST[name] for name in ('state', 'page') if request.POST.get(name)}
        return redirect(f"{reverse('alarms:alarm_list')}?{urlencode(where)}")
    return redirect(reverse('alarms:alarm_detail', args=[alarm.pk]))


@require_POST
def alarm_note(request, pk):
    """The person's note on their own acknowledgement, written after the press or corrected (alarms.services.write_note);
    404 for who has not acknowledged the alarm."""
    alarm = _alarm_of(request, pk)
    ack = get_object_or_404(alarm.acknowledgements, user=request.user)
    try:
        services.write_note(ack, request.user, request.POST.get('note', ''), request.POST.get('why', ''))
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Note saved.'))
    return redirect(reverse('alarms:alarm_detail', args=[alarm.pk]))


@require_POST
@permission_required(read.SHELVE, raise_exception=True)
def alarm_snooze(request, pk):
    """Snoozes an open alarm for the minutes asked, saying why (alarms.services.shelve: its rules)."""
    alarm = get_object_or_404(Alarm, pk=pk)
    try:
        minutes = read_whole(request.POST.get('minutes', ''))
    except ValidationError:                # no whole number the page reads: refused with the minutes there may be
        minutes = None
    try:
        services.shelve(alarm, request.user, minutes, request.POST.get('reason', ''))
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Alarm snoozed.'))
    return redirect(reverse('alarms:alarm_detail', args=[alarm.pk]))


@require_POST
@permission_required(read.SHELVE, raise_exception=True)
def alarm_snooze_end(request, pk):
    """Ends an alarm's snooze before its time."""
    alarm = get_object_or_404(Alarm, pk=pk)
    try:
        services.unshelve(alarm, request.user)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Snooze ended: the alarm is notified and escalated again.'))
    return redirect(reverse('alarms:alarm_detail', args=[alarm.pk]))


@permission_required(SNOOZES, raise_exception=True)
def alarm_snoozes(request):
    """Every snooze, newest first, each with its alarm, who, until when, why, and whether it is in force."""
    place = navigation.place(SNOOZES)
    rows = AlarmShelve.objects.select_related('alarm', 'alarm__site', 'user', 'end', 'end__user')
    page = paged(rows, PAGE_SIZE, request.GET.get('page'))
    in_force = {row.pk for row in read.snoozes([row.alarm_id for row in page.object_list], timezone.now()).values()}
    if ui.is_next(request):
        # the shared list page (alarms/pages.py)
        return render_page(request, 'crud/list_next.html', {
            'title': place.entry.label, 'group': place.heading,
            'props': pages.snoozes_props(request, page, in_force, place.entry.label)})
    return render_page(request, 'alarms/alarm_snoozes.html', {
        'title': place.entry.label, 'eyebrow': place.heading, 'page': page, 'snoozes': page.object_list,
        'in_force': in_force})


def alarm_state(request):
    """Whether the alarms are checked and sent, in full, and what to do: where the line at every page's top (core/ui.py
    `watch_item`) leads a person who may not open the alarms themselves. Open to everyone signed in, as that line is; it
    names no alarm and no person."""
    if request.user.has_perm(READ):
        return redirect('alarms:alarm_list')
    return render_page(request, 'alarms/alarm_state.html', {
        'title': _('The state of the alarms'), 'watch': watch.state(), 'connected': read.connected().get('push')})


@permission_required(MONITORING, raise_exception=True)
def alarm_watch_notice(request):
    """The notice of whether the alarms are checked and sent (alarms/_watch_notice.html), asked for again by the
    monitoring wall (frontend/poll.ts), so a worker that stops is said there without a reload."""
    return render(request, 'alarms/_watch_notice.html', notice(sent_note=request.GET.get('sent_note') == '1'))

