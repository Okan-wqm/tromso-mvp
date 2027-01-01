"""Checking the alarm rules (manage.py check_sensors, and every pass of manage.py run_alarms): from the channels' state and
their clean readings only, never a page. An event is a row the Sensors overview and the Alarm events page show; the alarms
app makes each one an alarm and notifies its recipients (Company › Alarms; nothing is sent until a transport is connected).
The judging itself, with no reading and no writing of its own, is sensors/judging.py.

Per active rule and each channel it covers (its channel, or every channel of its quantity; active, on an active device):
- no data: no fresh value for `for_s` seconds past the channel's freshness, counted as the page counts it (the older
  of the value's device time and its receipt, read.State.fresh_from); the default rule of each quantity the water
  limits judge (AlarmRule.is_default) holds at the freshness itself, so a probe that stops sending is warned of the
  moment its place shows "no recent data", whatever its pH scale, and only where its place's water concerns fish
  (owner decision of 2026-11-23: a fallow or empty unit raises no alarm; farm.water.read.with_fish);
- device offline: the channel's device sent nothing for three of its intervals;
- above / below: the value has been past the threshold for `for_s` seconds. A channel's value is a step function of its
  clean readings by device time (a deadband channel stores one only when it moved or its heartbeat came), so the value
  standing `for_s` seconds ago, every reading since and the current value are past (judging.py `_past_for`); no reading
  that old at the place: not yet. A crossing smaller than the deadband is stored at the heartbeat only, so the passes
  remember since when they see the value past (AlarmRuleWatch). The event closes when the value is back past the
  threshold by the hysteresis;
- rate: the value moved more than the threshold since the value `for_s` seconds ago (none when that one is older than
  the time and the channel's freshness: a move across an outage is no rate).
A pH channel's readings from before its pH scale was changed (`Channel.ph_scale_from`) are on another scale: a rate does
not compare a value with one of them, and a time above or below does not read them (the review of the water-chemistry
audit of 2026-11-19, C1: the same water, 7.95 total then 8.08 NBS, read as a move of 0.13).
An event opens once per rule and channel (a unique index), keeps its furthest value, and closes when the rule no longer
holds. A rule raised to critical while its event is open as a warning closes that event and opens another in the same
pass, so the critical is raised and its people are told; a rule lowered leaves the open critical until it is over.

An alarm belongs to the place (owner rule A1, portable sensors): only a channel bound now is checked, and with what it
measured while bound there (`Binding.took`): a value from its previous place or from while it was out of the water does
not count, the no-data clock starts when it was placed, a time above or a rate reads only the readings taken there. An
event is tied to the binding it opened under; a move or taking the device out closes it then (sensors/bindings.py), and
one whose binding no longer holds is closed here. A site's open events are its places' (`open_events`)."""
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from core import sealing
from farm.water import parameters as water_parameters, read as water_read, sources as water_sources
from farm.water.parameters import PH

from . import judging, quantities, read
from .models import (AlarmEvent, AlarmKind, AlarmRule, AlarmRuleWatch, Binding, Channel, ChannelStatus,
                     Severity)
from .models.binding import place_site
from .quality import BAD_MASK


def channels_of(rule):
    """The channels a rule covers now: its own, or every one of its quantity, active on an active device either way (a
    device switched off ends its rules' events: audit of 2026-12-26, ALM-10)."""
    if rule.channel_id:
        channel = rule.channel
        return [channel] if channel.state == ChannelStatus.ACTIVE and channel.device.is_active else []
    return list(Channel.objects.filter(quantity=rule.quantity, state=ChannelStatus.ACTIVE, device__is_active=True)
                .select_related('device'))


def _last_inside(rule, channel_no, after, until):
    """The time of the last clean reading after a moment and up to another that is not past an above or below rule's
    threshold; None without one."""
    inside = '<=' if rule.kind == AlarmKind.HIGH else '>='
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT max(ts) FROM sensors_reading WHERE channel_no = %s AND ts > %s AND ts <= %s '
                       f'AND value {inside} %s AND (quality & {BAD_MASK}) = 0',
                       [channel_no, after, until, rule.threshold])
        return cursor.fetchone()[0]


class _Stored:
    """A channel's history as its stored clean readings say it now (sensors/judging.py `history`)."""

    def __init__(self, channel_no):
        self.channel_no = channel_no

    def value_at(self, moment, since):
        return read.value_at(self.channel_no, moment, since=since)

    def last_inside(self, rule, after, until):
        return _last_inside(rule, self.channel_no, after, until)


def scale_from(channel):
    """When a pH channel's scale was changed: its values from before are on another scale. None for any other."""
    return channel.ph_scale_from if channel.quantity == PH else None


def _seen(watch):
    """An AlarmRuleWatch's values (judging.Seen); None for none."""
    return judging.Seen(watch.judged, watch.past_since, watch.clear_at) if watch is not None else None


def _write(rule, binding, seen):
    """What the passes have seen of the rule at the place, written down: its AlarmRuleWatch, made when there is none."""
    AlarmRuleWatch.objects.update_or_create(rule=rule, binding=binding, defaults={
        'judged': seen.judged, 'past_since': seen.past_since, 'clear_at': seen.clear_at})


def _judged(rule, channel, state, online, now, opened, binding, watch):
    """(holds, value): the rule judged for the channel at its place now (judging.holds), and what the passes have seen
    there written down when that moved."""
    before = _seen(watch)
    found = judging.holds(rule, state, online, now, opened, binding, scale_from(channel), before,
                          _Stored(channel.channel_no))
    if found.seen != before:
        _write(rule, binding, found.seen)
    return found.holds, found.value


def _further(rule, event, value):
    """The furthest value of an open event now: the lowest of a "below", the highest of an "above", and of a rate the one
    furthest from the value the move began at (audit of 2026-12-26, MON-11: 80 to 40 to 10 said 40), read again from the
    readings where the value changed."""
    peak = event.peak
    if value is None or value == peak:
        return peak
    if peak is None:
        return value
    if rule.kind == AlarmKind.RATE:
        began = read.value_at(event.channel_no, event.opened_at - timedelta(seconds=rule.for_s),
                              since=event.binding.valid_from if event.binding is not None else None)
        return max(peak, value, key=lambda each: abs(each - began[1])) if began is not None else max(peak, value)
    return min(peak, value) if rule.kind == AlarmKind.LOW else max(peak, value)


def _raised_since(rule, event):
    """Whether the rule was raised to critical after the event opened: its alarm still says a warning (alarms/sources.py
    `mirror` reads the severity once, when the alarm opens; an event with no alarm yet gets the rule's own)."""
    alarm = getattr(event, 'alarm', None)
    return alarm is not None and rule.severity == Severity.CRITICAL and alarm.severity != Severity.CRITICAL


def _aside():
    """(quantities, channel ids) where the default "No fresh value" rule stands aside: a farm's own active "No fresh
    value" rule covers them, of the whole quantity or of the channel (the review of 2026-11-23, F4: one silent probe is
    one alarm, the farm's own rule's)."""
    own = AlarmRule.objects.filter(kind=AlarmKind.NO_DATA, is_active=True, is_default=False)
    return (set(own.filter(channel__isnull=True).values_list('quantity', flat=True)),
            set(own.filter(channel__isnull=False).values_list('channel_id', flat=True)))


def close_switched_off(now):
    """Closes at `now` the open events of a rule that is switched off or deleted (the review of 2026-11-23, F5): no pass
    visits such a rule, so its alarm would stay open for ever, even after the probe sends again. Never an event of an
    active rule. Their alarms clear with the rule's state said in the activity log (alarms/sources.py
    `sensor_events`). Returns how many it closed."""
    found = list(AlarmEvent.objects.select_for_update(of=('self',)).filter(closed_at__isnull=True)
                 .exclude(rule__in=AlarmRule.objects.filter(is_active=True)))
    for event in found:
        close(event, now)
    return len(found)


class OxygenPass:
    """One alarm pass's view of the silent oxygen probes (`silent_probes`) and of the places where the oxygen is known all
    the same (farm.water.read.oxygen_known), each read once, when first asked, and shared by the pass's sensor rules
    (`evaluate`: a default oxygen rule stands aside there) and the alarm system's warnings (alarms/sources.py): the pass
    (alarms/engine.py `run_once`) makes one and hands it down (review 3 of the branch, N3). Not a cache across passes."""

    def __init__(self, now):
        self.now = now
        self._probes = self._known = None

    def probes(self):
        if self._probes is None:
            self._probes = silent_probes(OXYGEN, self.now)
        return self._probes

    def known(self):
        if self._known is None:
            probes = self.probes()
            self._known = water_read.oxygen_known(set(probes), self.now) if probes else set()
        return self._known


def evaluate(now=None, oxygen=None, off_delay=None, works=None):
    """Checks every active rule now, after closing the events of the rules switched off (`close_switched_off`); returns
    how many events opened and closed. `oxygen`: the pass's OxygenPass (one made here without it). `off_delay(severity)`:
    how long a rule must be over before its event closes (the severity's "Clear after", alarms.rules: what the pass and
    check_sensors give; without it at once), so a value on its threshold is one alarm, not one every few seconds (audit of
    2026-12-26, section D). Opening never waits for it, nor does an event whose place, fish, device or rule is gone.
    `works`: the pass's core.sealing.PlaceWorks (one made here without it): no event keeps a value of confidential work it
    is not of itself."""
    now = now or timezone.now()
    oxygen, works = oxygen or OxygenPass(now), works or sealing.PlaceWorks()
    opened_count = 0
    with transaction.atomic():
        closed_count = close_switched_off(now)
    aside_quantities, aside_channels = _aside()
    for rule in AlarmRule.objects.filter(is_active=True).select_related('channel__device'):
        covered = channels_of(rule)
        if rule.is_default:
            # The farm's own rule speaks for these (F4); an open event of the default there closes below.
            covered = [] if rule.quantity in aside_quantities else [
                channel for channel in covered if channel.pk not in aside_channels]
        places = {binding.channel_id: binding for binding in Binding.objects.visible().at(now)
                  .filter(channel__in=[channel.pk for channel in covered])}
        channels = [channel for channel in covered if channel.pk in places]                # bound now only
        states = read.latest([channel.channel_no for channel in channels], now)
        online = read.device_status({channel.device for channel in channels}, now)
        # A default rule holds only where its place's water concerns fish (owner decision of 2026-11-23): one ask for
        # every place of the rule's channels; an open event of a place whose fish are gone closes.
        fished = (water_read.with_fish({place_of(places[channel.pk]) for channel in channels}, now)
                  if rule.is_default and channels else None)
        # A default oxygen rule's silent probe where the place's oxygen is fresh all the same (a typed sample, another
        # probe): the alarm system's warning says it, not this rule's critical (review 2 of the branch, R3 p3); once
        # nothing else is fresh, the rule holds again.
        known = oxygen.known() if rule.is_default and rule.quantity in OXYGEN and channels else None
        with transaction.atomic():
            open_events = {event.channel_no: event for event in AlarmEvent.objects.select_for_update(of=('self',))
                           .filter(rule=rule, closed_at__isnull=True).select_related('binding', 'alarm')}
            watches = ({watch.binding_id: watch for watch in rule.watches.filter(
                            binding__in=[places[channel.pk].pk for channel in channels])}
                       if rule.for_s and rule.kind in (AlarmKind.HIGH, AlarmKind.LOW) else {})
            by_number = {channel.channel_no: channel for channel in channels}
            for number, event in list(open_events.items()):
                channel = by_number.get(number)
                if channel is None or event.binding_id != places[channel.pk].pk:
                    # Its place no longer holds the channel (an edited end, a deleted place, an older event).
                    ended = event.binding.valid_to if event.binding is not None and event.binding.valid_to else now
                    close(event, ended)
                    closed_count += 1
                    del open_events[number]
            for channel in channels:
                binding = places[channel.pk]
                event = open_events.get(channel.channel_no)
                state = judging.there(states[channel.channel_no], binding)
                holds, value = _judged(rule, channel, state, online[channel.device_id].online, now, event is not None,
                                       binding, watches.get(binding.pk))
                fishless = fished is not None and place_of(binding) not in fished
                holds = holds and not fishless and (known is None or place_of(binding) not in known)
                step = judging.step(holds, event is not None, event.clear_since if event is not None else None, now,
                                    off_delay(rule.severity) if off_delay is not None else timedelta(), gone=fishless,
                                    raised=holds and event is not None and _raised_since(rule, event))
                if step.closes:
                    close(event, now)
                    closed_count += 1
                if value is not None and (step.opens or holds) and works.of_other(
                        *_spot(binding), state.at, now if step.opens else event.opened_at):
                    value = None
                if step.opens:
                    _open(rule, channel.channel_no, binding, now, peak=value)
                    opened_count += 1
                elif holds:
                    event.peak, event.clear_since = _further(rule, event, value), None
                    event.save(update_fields=['peak', 'clear_since'])
                elif event is not None and not step.closes and step.clear_since != event.clear_since:
                    event.clear_since = step.clear_since
                    event.save(update_fields=['clear_since'])
    return opened_count, closed_count


# The dissolved oxygen, one quantity in two units.
OXYGEN = (water_parameters.OXYGEN_MG_L, water_parameters.OXYGEN_PCT)


def _silent(channel, state, binding, now):
    """Whether the channel sent no fresh value at its place for its freshness: what a default "No fresh value" rule
    holds on (judging.holds, at the freshness itself)."""
    last = judging.there(state, binding).fresh_from or binding.valid_from
    return now - last > timedelta(seconds=state.fresh_s)


# A binding's place and the place's production department (alarms/sources.py `_department_at`: where a probe's alarm is).
PLACE_RELATED = ('point__unit__production_department', 'point__system__production_department',
                 'point__equipment__production_department', 'system__production_department',
                 'equipment__production_department')


def silent_probes(codes, now=None):
    """{place (`place_of`): [Binding, its channel loaded]} of the channels of `codes` an active default "No fresh
    value" rule covers (not standing aside for a farm's own rule: `_aside`), active on an active device, bound now, that
    sent no fresh value there (`_silent`): the probes whose silence the alarm system says as a warning where the place's
    oxygen is fresh all the same (alarms/sources.py; review 2 of the branch, R3 p3). Each binding comes with its place
    and the place's department, each channel with its device's site (where its warning is: no query a probe). Five
    queries, whatever the number of probes."""
    now = now or timezone.now()
    defaults = set(AlarmRule.objects.filter(is_default=True, is_active=True, quantity__in=list(codes))
                   .values_list('quantity', flat=True))
    aside_quantities, aside_channels = _aside()
    channels = [channel for channel in Channel.objects.filter(
        quantity__in=defaults - aside_quantities, state=ChannelStatus.ACTIVE, device__is_active=True)
        .select_related('device__site') if channel.pk not in aside_channels]
    places = {binding.channel_id: binding for binding in Binding.objects.visible().at(now)
              .filter(channel__in=[channel.pk for channel in channels])
              .select_related(*PLACE_RELATED)}
    channels = [channel for channel in channels if channel.pk in places]
    states = read.latest([channel.channel_no for channel in channels], now)
    found = {}
    for channel in channels:
        binding = places[channel.pk]
        if _silent(channel, states[channel.channel_no], binding, now):
            binding.channel = channel                       # (its device loaded: the alarm's site)
            found.setdefault(place_of(binding), []).append(binding)
    return found


def place_of(binding):
    """The place a binding holds its channel at, as the water read names it (farm.water.read.with_fish)."""
    if binding.point_id:
        return (water_sources.POINT, binding.point_id)
    if binding.system_id:
        return (water_sources.SYSTEM, binding.system_id)
    return (water_read.EQUIPMENT, binding.equipment_id)


def _open(rule, channel_no, binding, at, **said):
    """Opens an event of `rule` for a channel at the place it was bound to; `said`: its value (`peak`), or since when a handed
    over one is over (`clear_since`)."""
    return AlarmEvent.objects.create(rule=rule, channel_no=channel_no, binding=binding, opened_at=at, **said)


def close(event, at):
    """Closes an open event at `at` (never before it opened)."""
    event.closed_at = max(at, event.opened_at)
    event.save(update_fields=['closed_at'])


def hand_over(event, now):
    """An open event ended at `now` and begun again at the same place, its "over since" kept: confidential work began or ended
    there, and an event is who kept the place's on the day it opened (alarms/sources.py `hand_over`). The new one says no
    value until the channel sends one of its own days."""
    close(event, now)
    return _open(event.rule, event.channel_no, event.binding, now, clear_since=event.clear_since)


def _spot(binding):
    """(unit id, system id) of the place a binding holds its channel at, as a cell names one."""
    point = binding.point
    return (point.unit_id, point.system_id) if point is not None else (None, binding.system_id)


def close_at_place(binding, at):
    """Closes the open events opened under `binding` at `at`: the channel left that place (a move, taken out)."""
    for event in AlarmEvent.objects.select_for_update(of=('self',)).filter(binding=binding, closed_at__isnull=True):
        close(event, at)


def uncovered():
    """The active channels on an active device of a quantity the water limits judge (quantities.JUDGED_CODES) that no
    active "No fresh value" rule covers, its own or its quantity's (a default rule switched off, with its reason): a probe
    of theirs that stops sending raises no alarm of its own. The dissolved oxygen's are not listed: where such a probe
    stops, a unit with fish whose oxygen then has no fresh value is a critical alarm of the alarm system all the same,
    unless a sensor rule's critical about it is open (alarms/sources.py `_silent_subjects`; review 2 of the branch, R5;
    review 6, M1). The system check sensors.W001 and the Alarm rules page list them. Two queries."""
    rules = AlarmRule.objects.filter(kind=AlarmKind.NO_DATA, is_active=True)
    quantities_covered = set(rules.filter(channel__isnull=True).values_list('quantity', flat=True))
    return list(Channel.objects.filter(quantity__in=[code for code in quantities.JUDGED_CODES if code not in OXYGEN],
                                       state=ChannelStatus.ACTIVE, device__is_active=True)
                .exclude(quantity__in=quantities_covered)
                .exclude(pk__in=rules.filter(channel__isnull=False).values('channel_id'))
                .select_related('device').order_by('device__code', 'code'))


def open_events(site=None):
    """The open events (newest first), of one site's places when given (the site of the place each opened at, whatever
    the device's site is now): for the overview, the Monitoring strip later."""
    events = (AlarmEvent.objects.filter(closed_at__isnull=True).select_related('rule', 'binding')
              .order_by('-opened_at'))
    if site is not None:
        events = events.annotate(place_site=place_site('binding__')).filter(place_site=site.pk)
    return list(events)
