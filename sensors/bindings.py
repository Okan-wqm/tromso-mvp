"""Binding a channel to where its values belong, the only way a binding's history grows. History is never rewritten: a
moment in the future, or before a channel's open binding started, is refused. The database holds the rest (sensors
migrations 0004 and 0007).

- `move` closes one channel's open binding at a moment and opens the next one there, `unbind` closes it: one
  transaction, one activity-log entry on the channel ("Bound to", from the old target to the new).
- `move_device` moves a whole device (a portable probe taken to another tank, pond, cage or system, maybe at another
  site) from one moment: every live channel that is not retired goes to the place its kind goes to at the target
  (`landing`), a retired or deleted channel's open binding just ends; all or nothing, refused with each channel's reason
  (`plan_device` says the same beforehand). One entry on the device's log lists every channel's old and new place, and
  each channel's own log says it too. The device's site follows it: a device is at one site at a time, the site of the
  places it is bound to (the database refuses a channel bound alone at another site, and a placed device's site changed
  by hand).
  `unbind_device` takes the device out of the water (storage, calibration): its readings are still stored, and belong
  to no place until it is placed again.
- A move, an end or a device move dated before closed probe days of the channel leaves those days counting its readings
  as the water of the place it left (MON-V1, 27.12.2026: a withdrawal there can end too early, and nobody was told):
  `closed_days_left` names them, the person goes on past exactly them, and it is logged as critical. Never blocked.
- `clock`: the clock a moment of a binding is typed and shown on: the place's site, else the device's.

The rules a move checks are in one place, `refusals`: the kind of place a channel's quantity goes to (owner rule A1),
one primary and one backup per place and quantity, a channel moved alone stays at its device's site."""
import hashlib
from dataclasses import dataclass
from itertools import groupby

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import formats, timezone
from django.utils.translation import gettext as _, gettext_lazy

from core import access, audit, sealing
from core.models import AuditLog
from core.text import lower
from farm.models import Equipment, ProbeDay, SamplingPoint, System, Tank
from farm.models.site import zone_of
from farm.models.water_point import owner_key, site_of
from farm.water import parameters, unshown
from farm.water.read import middle_points

from . import alarms, withheld
from .models import Binding, Channel, ChannelStatus, Device
from .models.binding import place_site

# Who may bind, move or unbind (Bindings: Create, as the bind and the device-move dialogs ask), asked by each act itself,
# whoever calls (the data-layering audit, L-6).
BIND = 'sensors.add_binding'
LABEL = 'Bound to'
SITE_LABEL = 'Site'
KINDS = {SamplingPoint: 'point', System: 'system', Equipment: 'equipment'}
WATER_PLACES = gettext_lazy('A water value is bound to a sampling point or a system.')
PROCESS_PLACES = gettext_lazy('A process value is bound to a piece of equipment or a system.')


def _target_label(binding):
    if binding is None:
        return None
    with audit.source_language():
        return f'{binding.target} ({binding.get_role_display()})'


def kind_of(place):
    """'point', 'system' or 'equipment': the column of a binding that holds `place`."""
    return KINDS[type(place)]


def clock(device, place=None):
    """The clock a moment of the device's binding is typed and shown on: the site of the place (a unit, a sampling point,
    a system or a piece of equipment), else the device's own (a department without a site, or no place). A placed
    device's site is its place's, so the two agree while it is placed."""
    site = site_of(place) if place is not None else None
    return zone_of(site or device.site)


def _open(channel, lock=True):
    found = Binding.objects.filter(channel=channel, valid_to__isnull=True)
    return (found.select_for_update() if lock else found).first()


WITHHELD = gettext_lazy('Some of that time lies in confidential work that is not shared with you: where the channel was then is '
                        'not changed by you.')


def withheld_refusal(channel, since, until=None, place=None):
    """'' or why whoever is looking may not change where the channel was from `since` to `until` (None: on): part of that time
    it was, or `place` was, in confidential work whose values they may not read (sensors/withheld.py). A change of it would
    take that work's values from its place, or give them to a place where everybody reads them."""
    end = until or max(timezone.now(), since) + withheld.INSTANT
    found = any(first < end and last > since for first, last in withheld.times().get(channel.channel_no, ())) or (
        place is not None and bool(unshown.times(place, since, end)))
    return str(WITHHELD) if found else ''


def _moment_refusal(at, channel, current, place=None):
    if at > timezone.now():
        return _('A binding cannot start in the future.')
    hidden = withheld_refusal(channel, at, place=place)
    if hidden:
        return hidden
    if current is not None and at <= current.valid_from:
        return _('The channel is bound since %(moment)s: a move starts after that.') % {'moment': current.said_from}
    return ''


def _check_moment(user, at, channel, current, place=None):
    with sealing.as_viewer(user):
        refusal = _moment_refusal(at, channel, current, place)
    if refusal:
        raise ValidationError({'valid_from': refusal})


def _clash(place, role, channel, start, end=None, moving=()):
    """'' or why `channel` cannot be the `role` channel of its quantity at `place` from `start` to `end` (None: open): another
    channel is, some of that time. `moving`: channels that leave the place then."""
    found = (Binding.objects.filter(**{kind_of(place): place}, role=role, channel__quantity=channel.quantity)
             .exclude(channel__in=[channel.pk, *[each.pk for each in moving]])
             .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=start)).select_related('channel__device'))
    clash = (found if end is None else found.filter(valid_from__lt=end)).first()
    if clash is None:
        return ''
    return _('%(target)s already has a %(role)s %(quantity)s channel then: %(channel)s.') % {
        'target': place, 'role': lower(clash.get_role_display()), 'quantity': channel.quantity_info.label,
        'channel': clash.channel}


def end_refusal(binding, end):
    """'' or why the binding cannot end at `end` (None: it still holds): before it began, or over the time another channel
    holds its place (the database refuses both: chk_sensors_binding_period, trg_sensors_binding_rules)."""
    if end is not None and end <= binding.valid_from:
        return _('The end comes after the start.')
    return _clash(binding.target, binding.role, binding.channel, binding.valid_from, end)


def _astray(channel, place):
    """'' or why `channel` cannot go to `place` without its device: that is another site's."""
    site = site_of(place)
    if site is None or site.pk == channel.device.site_id:
        return ''
    return _('%(device)s is at %(site)s: a channel goes to another site with its whole device (Move device).') % {
        'device': channel.device, 'site': channel.device.site}


def return_refusals(binding):
    """[why]: what keeps a deleted binding from coming back with its channel (Binding.restore_refusals): another channel holds
    its place since, or, still open, its device went to another site meanwhile (the database refuses both:
    trg_sensors_binding_rules, trg_sensors_binding_site)."""
    open_astray = _astray(binding.channel, binding.target) if binding.valid_to is None else ''
    return [why for why in (_clash(binding.target, binding.role, binding.channel, binding.valid_from, binding.valid_to),
                            open_astray) if why]


def refusals(channel, place, role, at, moving=(), alone=True):
    """[(field, message)]: why `channel` cannot be bound to `place` (a sampling point, a system or a piece of equipment)
    as `role` from `at`. `moving`: the channels moved with it, whose bindings end then; `alone`: the channel moves without
    its device, so it stays at its device's site."""
    kind = kind_of(place)
    if channel.is_water and kind == 'equipment':
        return [('target', WATER_PLACES)]
    if not channel.is_water and kind == 'point':
        return [('target', PROCESS_PLACES)]
    found = []
    astray = _astray(channel, place) if alone else ''
    if astray:
        found.append(('target', astray))
    # Its open binding ends at `at` (`_moment_refusal`); one that ended later than that holds the time the move would take.
    past = (Binding.objects.filter(channel=channel, valid_to__gt=at).order_by('-valid_to')
            .select_related('channel__device__site').first())
    if past is not None:
        found.append(('valid_from', _('The channel was at %(place)s until %(moment)s: a move starts then or later.') % {
            'place': past.target, 'moment': past.said_to}))
    clash = _clash(place, role, channel, at, moving=moving)
    if clash:
        found.append(('role', clash))
    return found


# ---- closed probe days a binding's end leaves behind (MON-V1) --------------------------------------------------
CLOSED_DAYS_ACK = 'closed_days_ack'                  # the box a dialog carries for them, and the refusal's field


@dataclass(frozen=True)
class ClosedDaysLeft:
    """The closed days (farm.ProbeDay, live and counting) that hold a channel's readings of after its binding's end: the
    degree-days go on counting them as the water of the place it left. A closed day does not change by itself, so the
    person is told and asked, never stopped (`fingerprint`: the box's value, what exactly was shown)."""
    rows: tuple = ()

    def __bool__(self):
        return bool(self.rows)

    @property
    def fingerprint(self):
        return hashlib.sha256(','.join(str(row.pk) for row in self.rows).encode()).hexdigest()[:16] if self.rows else ''

    @property
    def places(self):
        """'T-01 › Middle: 22.12.2026 to 25.12.2026 (4 days); …'."""
        found = {}
        for row in self.rows:
            found.setdefault(str(row.point or row.system), []).append(row.day)
        return '; '.join((_('%(place)s: %(first)s to %(last)s (%(count)d days)') if len(days) > 1 else '%(place)s: %(first)s') % {
            'place': place, 'first': formats.date_format(days[0], 'SHORT_DATE_FORMAT'),
            'last': formats.date_format(days[-1], 'SHORT_DATE_FORMAT'), 'count': len(days)}
            for place, days in found.items())

    @property
    def said(self):
        return _('Closed days that hold its readings from after that time: %(places)s. They stay as they are and go on '
                 'counting as the water there, so a withdrawal of the fish there can end too early. Have them worked out '
                 'again afterwards: Water chemistry › Temperature days.') % {'places': self.places}


def closed_days_left(ends):
    """ClosedDaysLeft of `ends`, [(binding, the moment it ends at, where its channel goes then or None)]: the closed days of
    its channel at its place from the day of that moment on, up to the day it ended before (a binding already over). None
    for a channel that stays at the place (another role)."""
    wanted = Q()
    for binding, at, to in ends:
        if binding is None or at is None or binding.channel.quantity != parameters.TEMPERATURE or not (
                binding.point_id or binding.system_id) or binding.target == to:
            continue
        zone = clock(binding.channel.device, binding.target)
        here = Q(channel_no=binding.channel.channel_no, point=binding.point_id, system=binding.system_id,
                 day__gte=timezone.localtime(at, zone).date())
        if binding.valid_to is not None:
            here &= Q(day__lte=timezone.localtime(binding.valid_to, zone).date())
        wanted |= here
    if not wanted:
        return ClosedDaysLeft()
    return ClosedDaysLeft(tuple(ProbeDay.objects.filter(wanted, voided_at__isnull=True, counts=True)
                                .select_related('point__unit', 'point__system', 'point__equipment', 'system')
                                .order_by('day', 'pk')))


def _asked_closed_days(ends, seen):
    """The ClosedDaysLeft of a write, refused until the person has gone on past exactly them (`seen`)."""
    left = closed_days_left(ends)
    if left and seen != left.fingerprint:
        raise ValidationError({CLOSED_DAYS_ACK: left.said})
    return left


def _close(user, binding, at):
    """Ends the binding at `at`; its open alarm events close then (an alarm belongs to the place, sensors/alarms.py)."""
    binding.valid_to = at
    binding.version += 1
    binding.updated_by = user
    binding.save(update_fields=['valid_to', 'version', 'updated_by', 'updated_at'])
    alarms.close_at_place(binding, at)


def _start(user, channel, at, role, note, place):
    return Binding.objects.create(channel=channel, role=role, valid_from=at, note=note, created_by=user,
                                  updated_by=user, **{kind_of(place): place})


def _record_channel(user, channel, before, after, left=ClosedDaysLeft()):
    with audit.source_language():
        audit.record(user, AuditLog.Action.UPDATE, channel, {
            LABEL: [_target_label(before), _target_label(after)], **closed_days_logged(left)}, severity=severity_of(left))


def closed_days_logged(left):
    return {str(_('Closed days left as they are')): [None, left.places]} if left else {}


def severity_of(left):
    """Going on past the closed days a move leaves is logged as critical, as every warning that protects fish or food."""
    return AuditLog.Severity.CRITICAL if left else AuditLog.Severity.NORMAL


def _lock_device(device):
    """The device's row, locked alone. Every move takes it first, then its channels (`_lock_channel`, `_channels`), so two
    moves at once wait for each other in one order and never deadlock; the site and the other joined rows stay free."""
    return Device.objects.select_for_update(of=('self',)).select_related('site').get(pk=device.pk)


def _lock_channel(channel):
    """The channel's row locked alone, after its device's (`_lock_device`)."""
    _lock_device(channel.device)
    return Channel.objects.select_for_update(of=('self',)).select_related('device__site').get(pk=channel.pk)


def move(user, channel, at, role=Binding.Role.PRIMARY, note='', closed_days_ack='', **target):
    """Binds `channel` from `at` to one target (point=, system= or equipment=), closing its open binding there. Returns the
    new binding. A time before a closed day of the channel at the place it leaves is asked about (`_asked_closed_days`)
    and logged as critical, never blocked."""
    access.require(user, BIND)
    (place,) = target.values()
    with transaction.atomic():
        channel = _lock_channel(channel)
        current = _open(channel)
        _check_moment(user, at, channel, current, place)
        refused = refusals(channel, place, role, at)
        if refused:
            raise ValidationError({field: message for field, message in refused})
        left = _asked_closed_days([(current, at, place)], closed_days_ack)
        if current is not None:
            _close(user, current, at)
        binding = _start(user, channel, at, role, note, place)
        _record_channel(user, channel, current, binding, left)
    return binding


def unbind(user, channel, at, closed_days_ack=''):
    """Ends the channel's open binding at `at`; nothing to end is said; its closed days as `move` asks."""
    access.require(user, BIND)
    with transaction.atomic():
        channel = _lock_channel(channel)
        current = _open(channel)
        if current is None:
            raise ValidationError(_('The channel is not bound anywhere now.'))
        _check_moment(user, at, channel, current)
        left = _asked_closed_days([(current, at, None)], closed_days_ack)
        _close(user, current, at)
        _record_channel(user, channel, current, None, left)
    return current


# ---- a whole device ----------------------------------------------------------------------------------------
@dataclass
class Step:
    """What a device move does to one channel: from its open binding (`current`) to `place` (None: nowhere), or why it
    cannot (`reason`)."""
    channel: Channel
    current: Binding | None
    place: object = None
    reason: str = ''
    binding: Binding | None = None

    @property
    def moves(self):
        """The channel is bound at the target (a live channel that is not retired)."""
        return not self.channel.is_deleted and self.channel.state != ChannelStatus.RETIRED


def landing(channel, target):
    """(place, '') where the channel goes at `target`, or (None, why not): a water value to a unit's middle point, the
    sampling point chosen or the system; a process value to the system, the piece of equipment, or the system or piece
    of equipment a sampling point is on."""
    if isinstance(target, Tank):
        if not channel.is_water:
            return None, PROCESS_PLACES
        point = middle_points([target]).get(owner_key(target))
        return (point, '') if point is not None else (None, _('%(unit)s has no middle sampling point.') % {
            'unit': target})
    if isinstance(target, SamplingPoint):
        if channel.is_water:
            return target, ''
        owner = target.owner
        return (owner, '') if isinstance(owner, (System, Equipment)) else (None, PROCESS_PLACES)
    if isinstance(target, System):
        return target, ''
    if isinstance(target, Equipment):
        return (None, WATER_PLACES) if channel.is_water else (target, '')
    raise TypeError(f'A device is not placed at {type(target).__name__}')


def _plan(device, channels, target, at, role, lock):
    steps = [Step(channel, _open(channel, lock)) for channel in channels]
    moving = [step.channel for step in steps]
    taken = {}
    for step in steps:
        if step.moves and target is not None:
            step.place, step.reason = landing(step.channel, target)
        refusal = (_moment_refusal(at, step.channel, step.current, step.place)
                   if step.current is not None or step.moves else '')
        if refusal:
            step.place, step.reason = None, refusal
        if step.place is None:
            continue
        refused = refusals(step.channel, step.place, role, at, moving=moving, alone=False)
        key = (kind_of(step.place), step.place.pk, step.channel.quantity)
        if not refused and key in taken:
            refused = [('role', _('%(channel)s measures %(quantity)s as %(other)s does: one of the two is the backup '
                                  'there.') % {'channel': step.channel.code, 'other': taken[key].code,
                                               'quantity': step.channel.quantity_info.label})]
        taken.setdefault(key, step.channel)
        step.reason = ' '.join(str(message) for _field, message in refused)
    return steps


def _channels(device, lock):
    found = Channel.all_objects.filter(device=device).select_related('device__site').order_by('code')
    return list(found.select_for_update(of=('self',)) if lock else found)


def plan_device(device, target, at, role=Binding.Role.PRIMARY):
    """[Step] of moving the device to `target` (a unit, a sampling point, a system or a piece of equipment; None: out of
    the water) from `at`, without moving anything: the dialog shows it before the move."""
    return [step for step in _plan(device, _channels(device, lock=False), target, at, role, lock=False)
            if step.moves or step.current is not None]


def move_device(user, device, at, target, role=Binding.Role.PRIMARY, note='', closed_days_ack=''):
    """Moves every channel of the device from `at` to `target` (None: out of the water, `unbind_device`), all or nothing.
    Returns the steps. Closed days it leaves are asked about as `move` asks."""
    access.require(user, BIND)
    with transaction.atomic():
        device = _lock_device(device)
        with sealing.as_viewer(user):
            steps = [step for step in _plan(device, _channels(device, lock=True), target, at, role, lock=True)
                     if step.moves or step.current is not None]
        refused = [f'{step.channel.code}: {step.reason}' for step in steps if step.reason]
        if refused:
            raise ValidationError(refused)
        if target is None and not any(step.current for step in steps):
            raise ValidationError(_('The device is not placed anywhere now.'))
        if target is not None and not any(step.moves for step in steps):
            raise ValidationError(_('The device has no channel to place.'))
        left = _asked_closed_days([(step.current, at, step.place) for step in steps], closed_days_ack)
        for step in steps:
            if step.current is not None:
                _close(user, step.current, at)
        changes = {}
        site = site_of(target) if target is not None else None
        if site is not None and site.pk != device.site_id:
            # Every open binding is closed now: the database lets the site move, then takes the new ones there.
            changes[SITE_LABEL] = [str(device.site), str(site)]
            Device.objects.filter(pk=device.pk).update(site=site, version=device.version + 1, updated_by=user,
                                                       updated_at=timezone.now())
        for step in steps:
            if step.place is not None:
                step.binding = _start(user, step.channel, at, role, note, step.place)
            if step.current is not None or step.binding is not None:
                _record_channel(user, step.channel, step.current, step.binding)
                changes[f'{LABEL} ({step.channel.code})'] = [_target_label(step.current), _target_label(step.binding)]
        with audit.source_language():
            audit.record(user, AuditLog.Action.UPDATE, device, {**changes, **closed_days_logged(left)},
                         severity=severity_of(left))
    return steps


def unbind_device(user, device, at, closed_days_ack=''):
    """Takes the device out of the water from `at`: every open binding of its channels ends then."""
    access.require(user, BIND)
    return move_device(user, device, at, None, closed_days_ack=closed_days_ack)


# ---- where devices are -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Stay:
    """A time a device's channels were bound somewhere: from `start` until `end` (None: now), at `places`; each as whoever is
    looking may read it (`start_said`, `end_said`: Binding.said on the device's clock)."""
    start: object
    end: object
    places: list
    start_said: str = ''
    end_said: str = ''


def _visible_of(devices):
    return (Binding.objects.visible().filter(channel__device__in=devices)
            .select_related('channel', 'point__unit', 'point__system', 'point__equipment', 'system', 'equipment'))


def _distinct(bindings):
    places = []
    for binding in bindings:
        if binding.target not in places:
            places.append(binding.target)
    return places


def placed(now=None):
    """The condition, over devices, "its channels are bound somewhere now" (a device not placed is out of the water)."""
    return Exists(Binding.objects.visible().at(now or timezone.now()).filter(channel__device=OuterRef('pk')))


def holds_site(device):
    """Whether the device's site is held by where it is: an open live binding of any of its channels (a deleted one's
    too: the pages leave it out of sight) to a place of a site. The rule migration 0007's device trigger holds, read
    from the same function (`place_site`); its site changes then only by a move."""
    return (Binding.objects.filter(channel__device=device, valid_to__isnull=True).annotate(site=place_site())
            .filter(site__isnull=False).exists())


def placements(devices, now=None):
    """{device id: [place]}: where each device's channels are bound now (empty: not placed)."""
    devices = list(devices)
    found = {device.pk: [] for device in devices}
    bindings = sorted(_visible_of(devices).at(now or timezone.now()), key=lambda binding: binding.channel.code)
    for binding in bindings:
        if binding.target not in found[binding.channel.device_id]:
            found[binding.channel.device_id].append(binding.target)
    return found


def placement_history(device):
    """[Stay] of the device, newest first: its channels' bindings grouped by the time they held."""
    bindings = sorted(_visible_of([device]), key=lambda binding: (binding.valid_from, binding.valid_to is None,
                                                                  binding.valid_to or binding.valid_from), reverse=True)
    def on_clock(value):
        return formats.date_format(timezone.localtime(value, clock(device)), 'DATETIME_FORMAT')
    stays = [(start, end, list(group)) for (start, end), group in groupby(
        bindings, key=lambda binding: (binding.valid_from, binding.valid_to))]
    return [Stay(start, end, _distinct(group), group[0].said('valid_from', on_clock), group[0].said('valid_to', on_clock))
            for start, end, group in stays]
