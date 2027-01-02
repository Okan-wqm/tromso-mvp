"""What a device was last heard to send, and, while something keeps it silent, why: "Last message" on the device's own form,
for whoever sets a probe up and wants to know that it is heard before trusting it (the suggestions of 2026-12-28, F5's first
step). It is put together from what is stored already and works nothing out again: when the last message came and whether
that is in time (`read.device_status`), the ingest's own state (`read.ingest_state`), the refused messages (DeadLetter), the
clock (alarms.clock) and, for each channel, what the ingest remembers of it (ChannelState).

- The last message itself is stored nowhere (a good one is its values, a refused one a dead letter, read under Sensor messages not stored
  by who may), but while somebody listens to the device (`listening`, sensors.services.listen): then the newest one is shown
  as it came, beside where each channel is looked for, so a wrong path is seen and mended.
- Why it is silent is said in the order it is to be looked for: what stops everything first (the device or its connection
  switched off, the ingest not running or not connected), and only when none of that holds, what is the device's own.
- A channel took part in the last message when it was last carried as late as that message came: the ingest stamps both
  with the same receipt (sensors-ingest pipeline.rs `process`).
- A reader sees the channels they may see (core.sealing), and no word that there is another: a device all of whose
  channels are hidden from them reads as one without channels, here as on its Channels tab.
- What was measured is for who may read the sensor values, why a message was refused for who may read Sensor messages not stored; what was
  measured in confidential work hidden from the reader is said to be that (sensors/withheld.py)."""
from datetime import timedelta

from django.db.models import Exists, OuterRef
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from core import platform
from farm.templatetags.water import age
from farm.water import unshown

from . import quality, read, services, withheld
from .models import Channel, ChannelStatus, DeadLetter, DeadReason, Device, DeviceListening
from .models.device import topics_meet

READINGS, LETTERS = 'sensors.view_reading', 'sensors.view_deadletter'
TAB = 'heard'                                        # its tab on the device's form, in both looks (?tab=)
# How often the tab asks for the message while somebody listens: they stand at the probe and wait for it.
FOLLOWED_EVERY_S = 5
SHOWN = 3                                            # the refusals named, the newest of each reason: the rest are counted


def said(device, user, now=None):
    """What both looks draw of the device: {'status': (chip kind, words), 'when': the last message's moment and age or '',
    'why': [sentence], 'counts': [line], 'rows': [channel], 'values': whether the values may be shown, 'letters': the
    address of Sensor messages not stored or '', 'as_of': when this was read}."""
    from .lists import moment
    from .words import counts_said
    now = now or timezone.now()
    status = read.device_status([device], now)[device.pk]
    last = status.last_message_at
    channels = list(device.channels.order_by('code'))
    may_read, may_letters = user.has_perm(READINGS), user.has_perm(LETTERS)
    return {
        'status': ('nodata', _('No message yet')) if last is None
        else ('ok', _('Sending')) if status.online else ('warning', _('Silent')),
        'when': '' if last is None else f"{moment(last, device.site)} · {_('%(age)s ago') % {'age': age(last, now)}}",
        'why': _why(device, status, channels, may_letters, now),
        'counts': [] if last is None else counts_said([device])[device.pk],
        'rows': _rows(device, last, channels, may_read, now),
        'values': may_read,
        'letters': reverse('sensors:dead_letters') if may_letters else '',
        'as_of': _('As it was at %(at)s. Load the page again to see what has come since.') % {'at': moment(now, device.site)}}


def listening(device, user, now=None):
    """The message itself, for who may listen to the device (services.may_listen), else None and no word of it: {'until':
    until when somebody listens or listened, or None, 'on': whether it is so now, 'message': {'text', 'at', 'size', 'cut'}
    or None ({'withheld': words} of one that came during confidential work hidden from them), 'paths': [(channel's code,
    where it is looked for)]}."""
    if not services.may_listen(user, device):
        return None
    now = now or timezone.now()
    row = DeviceListening.objects.filter(device_id=device.pk).first()
    message = None
    if row is not None and row.payload is not None and withheld.message_hidden(device.pk, row.received_at):
        message = {'withheld': unshown.words()}
    elif row is not None and row.payload is not None:
        payload = bytes(row.payload)
        message = {'text': payload.decode('utf-8', errors='replace'), 'at': row.received_at, 'size': row.payload_len,
                   'cut': len(payload) if row.payload_len > len(payload) else 0}
    return {'device': device, 'until': row and row.until, 'on': row is not None and row.until > now, 'message': message,
            'paths': [(channel.code, channel.value_path or channel.item_name)
                      for channel in device.channels.exclude(state=ChannelStatus.RETIRED).order_by('code')]}


# ---- why it is silent ------------------------------------------------------------------------------------------------
def _why(device, status, channels, may_letters, now):
    stopped = _stopped(device, now)
    if stopped:
        return [stopped]
    from alarms import clock
    clock_off = clock.notes([device.pk], now).get(device.pk, '')
    return [*([] if status.online else _unheard(device, status, channels)),
            *_refused(device, status.last_message_at, may_letters, bool(clock_off)), *([clock_off] if clock_off else [])]


def _stopped(device, now):
    """What keeps every message of the device from being read now, or ''."""
    if not device.is_active:
        return _('This device is switched off (Active, on General): the sensor service takes no message from it.')
    named = {'connection': device.connection.name}
    if not device.connection.is_active:
        return _('Its connection %(connection)s is switched off: the sensor service takes no message from it.') % named
    reason = read.ingest_state(now).of(device.connection_id)
    if reason == read.CUT:
        return _('The sensor service is not connected to %(connection)s: nothing that is sent there comes in now, from any '
                 'device. See Sensor connections.') % named
    if reason:
        return _('The sensor service does not answer: no message of %(connection)s comes in now, from any device. See '
                 'Sensor connections.') % named
    return ''


def _unheard(device, status, channels):
    """Why nothing of the device itself has come in time: what is set wrong here, else what to look at out there."""
    if all(channel.state == ChannelStatus.RETIRED for channel in channels):
        return [_('It has no channel in use: the sensor service takes no message from it until it has one.')]
    found = []
    credential = device.credential
    if credential is None:
        found.append(_('It has no credential: the farm’s own message server refuses what it sends.'))
    elif not credential.is_enabled or not credential.password_hash:
        found.append(_('Its credential %(name)s is switched off or has no secret: the farm’s own message server refuses '
                       'what it sends.') % {'name': credential.username})
    for code, topic in taken_first(device):
        found.append(_('A message on the topic %(topic)s is taken as one of %(code)s, not of this device.') % {
            'topic': topic, 'code': code})
    if status.last_message_at is None:
        found.append(_('Nothing has arrived on its topic yet: %(topic)s. Look at its power and its network, and that it sends '
                       'on exactly this topic, capital letters too: a message on another one is dropped without a word.') % {'topic': device.topic})
    else:
        found.append(_('It sends every %(seconds)s seconds, and nothing has arrived since its last message. Look at its '
                       'power and its network, and whether its topic or its sign-in was changed.') % {
            'seconds': formats.localize(device.expected_interval_s)})
    return found


def taken_first(device):
    """[(code, topic)] of the devices of the same connection that are given a message this device's topic fits too: the
    ingest gives a message to one device, the one whose topic has the fewest "+", and of two alike the first code
    (sensors-ingest config.rs `route`)."""
    def rank(topic, code):
        return topic.split('/').count('+'), code
    listened = Channel.objects.filter(device=OuterRef('pk')).exclude(state=ChannelStatus.RETIRED)
    others = Device.objects.filter(connection_id=device.connection_id, is_active=True).exclude(pk=device.pk)
    return [(code, topic) for code, topic in others.filter(Exists(listened)).order_by('code').values_list('code', 'topic')
            if topics_meet(topic, device.topic) and rank(topic, code) < rank(device.topic, device.code)]


def _refused(device, last, may_letters, clock_off):
    """The device's messages refused as late as its last ones came (within the intervals after which it is silent), not
    resolved: the newest of each reason, with the reason for who may read Sensor messages not stored."""
    if last is None:
        return []
    from .lists import moment
    since = last - timedelta(seconds=platform.device_offline_intervals() * device.expected_interval_s)
    newest = {}
    for reason, at in (DeadLetter.objects.filter(device_id=device.pk, last_at__gte=since, resolved_at__isnull=True)
                       .order_by('-last_at').values_list('reason', 'last_at')):
        newest.setdefault(reason, at)
    if clock_off:
        newest.pop(DeadReason.TOO_OLD, None)                 # the clock's own sentence says it (alarms.clock.describe)
    if not newest:
        return []
    if not may_letters:
        return [_('A message was refused at %(when)s, all of it or a part. Why is under Sensor messages not '
                  'stored, for who may read them.') % {'when': moment(max(newest.values()), device.site)}]
    return [_('A message was refused at %(when)s, all of it or a part: %(reason)s.') % {
        'when': moment(at, device.site), 'reason': DeadReason(reason).label} for reason, at in list(newest.items())[:SHOWN]]


# ---- what each channel read ------------------------------------------------------------------------------------------
def _rows(device, last, channels, may_read, now):
    """[{channel, value, at, age, state: (chip kind, words), sub: [line]}] of the device's channels."""
    from .lists import moment
    from .templatetags.sensors import measured
    states = withheld.states(channel.channel_no for channel in channels)
    rows = []
    for channel in channels:
        state = states.get(channel.channel_no)
        value, at = _newest(state)
        kind, words, sub = _state(channel, state, last, now)
        if channel.ph_scale_said and may_read and value is not None:
            sub = [*sub, _('As measured, on its pH scale: %(scale)s') % {'scale': channel.ph_scale_said}]
        rows.append({'channel': channel, 'value': measured(value, channel.quantity) if may_read else '',
                     'at': moment(at, device.site) if at else '', 'age': _('%(age)s ago') % {'age': age(at, now)} if at else '',
                     'state': (kind, words), 'sub': sub})
    return rows


def _bad(state):
    """The bits that keep the channel's newest stored value from being used (sensors/quality.py); 0 for a good one. A bad
    value is stored when it follows a good one, so the newest stored one tells."""
    return (state.anchor_quality or 0) & quality.BAD_MASK


def _newest(state):
    """(value, its time) of the newest value the ingest remembers of a channel, a bad one too: here it is what the probe
    says that is asked, not what the water is."""
    if state is None:
        return None, None
    return (state.anchor_value, state.anchor_ts) if _bad(state) else (state.last_value, state.last_value_ts)


def _state(channel, state, last, now):
    """(chip kind, its words, [line]) of a channel: whether the last message held it, and whether its value is used."""
    from .lists import moment
    if channel.state == ChannelStatus.RETIRED:
        return 'neutral', channel.get_state_display(), [_('Not listened to.')]
    if state is None or state.last_seen_at is None:
        return 'nodata', _('No value yet'), [_('No message has held it. Looked for at %(where)s.') % {
            'where': channel.value_path or channel.item_name}]
    if last is not None and state.last_seen_at < last:
        return 'neutral', _('Not in the last message'), [_('Last held by the message of %(when)s.') % {
            'when': moment(state.last_seen_at, channel.device.site)}]
    if _bad(state):
        return 'warning', _('Read, not used'), quality.describe(_bad(state))
    if getattr(state, 'withheld', False):
        return 'neutral', unshown.words(), []
    fresh = read.State.of(channel.channel_no, state, channel.fresh_s, now).fresh
    return ('ok', _('Fresh'), []) if fresh else ('stale', _('Stale'), [])
