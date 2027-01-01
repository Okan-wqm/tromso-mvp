"""The Sensors pages beyond its tabs in the new look (behind `?ui=next`, core.ui.is_next): Overview (island `sensors-home`)
and the three operational lists, Live values, Dead letters and Alarm events, drawn by the shared list page (island
`list-page`, frontend/islands/ui/ListPage.tsx) from props made here with core/listprops.py's words. Each is read by its
view in sensors/views.py exactly as for the classic page (the same rows, the same page of them, the same filters) and
worded with the classic template's msgids (templates/sensors/home.html, live.html, dead_letters.html,
alarm_events.html), so core.pagesays holds each new page to its old one. A stale value is never drawn as fresh: the
state is the classic page's (read.latest's `fresh`), its chip the stale one."""
from django.template.defaultfilters import truncatechars
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy, ngettext, pgettext

from core import listprops as L
from core.dates import company_zone
from core.formprops import when
from farm.templatetags.water import age, short_age
from farm.water import unshown

from .lists import DASH, moment
from .templatetags.sensors import measured
from .words import letter_said


def page_props(request, **said):
    """The list-page island's props of a page that is not a tab: core/listprops.py's `page_props`, the one builder."""
    return L.page_props(request, **said)


def live_props(request, rows):
    """Live values: each channel's last good value, how old it is, whether it is fresh, and where it is bound now; one
    table per device (the design's), in the view's order (device, then channel), its head the device's code and name,
    Simulated, its site and its number of channels. A channel's line under its code is its number (the classic page's
    "device · #number" is the device's head and that line)."""
    def state(row):
        if row['channel'].state == 'maintenance':
            return L.cell(chip=L.chip('neutral', _('Maintenance')))
        if row['withheld']:
            return L.cell(unshown.words())
        if row['elsewhere']:
            return L.cell(_('Nothing measured here yet'))
        if row['state'].value is None:
            return L.cell(_('No value yet'))
        return L.cell(chip=L.chip('ok', _('Fresh')) if row['state'].fresh else L.chip('stale', _('Stale')))

    def bound(row):
        binding = row['binding']
        if binding is None:
            return L.cell(_('Not bound'))
        return L.cell(str(binding.target) + (f" · {_('backup')}" if binding.role == 'backup' else ''))

    def quantity(channel):
        scale = channel.ph_scale_said
        return L.cell(channel.get_quantity_display(), sub=[
            _('As measured, on its pH scale: %(scale)s') % {'scale': scale} if scale else ''])

    def measured_at(row):
        at, channel = row['state'].at, row['channel']
        if not at:
            return L.cell(DASH)
        return L.cell(moment(at, channel.device.site), sub=[_('%(age)s ago') % {'age': age(at)}])

    columns = [L.column('channel', _('Channel')), L.column('quantity', _('Quantity')),
               L.column('value', _('Value'), numeric=True), L.column('measured', _('Measured')),
               L.column('state', _('State')), L.column('bound', _('Bound to'))]
    table = [L.row(row['channel'].pk, {
        'channel': L.cell(row['channel'].code, strong=True, sub=[f"#{row['channel'].channel_no}"]),
        'quantity': quantity(row['channel']),
        'value': L.cell(measured(row['state'].value, row['channel'].quantity)),
        'measured': measured_at(row),
        'state': state(row),
        'bound': bound(row),
    }, status='warning' if row['state'].value is not None and not row['state'].fresh
        and row['channel'].state != 'maintenance' else None) for row in rows]
    return page_props(request, label=_('Live values'), columns=columns, rows=table, groups=_by_device(rows), how=[
        L.how(_('It is fresh while it was both measured and received within the channel’s number of sending intervals: 3, unless the '
                'channel says otherwise.'), _('When a value is fresh')),
        L.how(_('It is not used for a unit’s water. The next source counts: its system’s sensor, then the latest sample.'),
              _('What an old value is used for')),
        L.how(_('It came now, but nobody knows when it was measured: it counts as old.'),
              _('A value that waited on its way without a time of its own'))], empty=_('No channel is listened to yet.'))


def _by_device(rows):
    """Live values' rows in one group per device, in the rows' order (the view reads them by device, then channel)."""
    devices = {}
    for row in rows:
        devices.setdefault(row['channel'].device, []).append(row['channel'].pk)
    return [L.group(device.pk, f'{device.code} · {device.name}', keys,
                    chips=[L.chip('hold', _('Simulated'))] if device.is_simulated else (),
                    meta=' · '.join([device.site.name, ngettext('%(count)s channel', '%(count)s channels', len(keys)) % {
                        'count': len(keys)}])) for device, keys in devices.items()]


def dead_letters_props(request, rows, *, page, reasons, reason, show, pager_query, can_resolve):
    """Dead letters: what the ingest could not store, the payload as text (cut, and its first 4096 bytes with their hex
    and its size in a closed disclosure, as the classic page's; the whole message a download); the payload is whatever
    a device sent, drawn as text only (React escapes it, as the classic template does). Resolve says its word beside its
    icon."""
    def payload(row):
        # closed, as the classic page's <details>: a payload may be 4 KB of text and 8 KB of hex
        size = _('%(size)s bytes') % {'size': row['letter'].payload_len}
        if row['cut']:
            size = f"{size} · {_('the first 4096 shown')}"
        if row.get('withheld'):
            return L.cell(row['withheld'])
        return L.cell(details=L.details(truncatechars(row['text'], 60), [row['text'], row['hex'], size]))

    def actions(row):
        letter, found = row['letter'], []
        if row['cut']:
            # a whole message (a too_old one, up to 64 KiB) is a download, never drawn in the list
            found.append(L.link(row['download'], _('Download the whole message'), 'download', labelled=True))
        if not letter.resolved_at and can_resolve:
            found.append(L.post(reverse('sensors:dead_letter_resolve', args=[letter.pk]), _('Resolve'), 'check-circle',
                                labelled=True))
        return found

    columns = [L.column('topic', _('Topic')), L.column('reason', _('Reason')), L.column('times', _('Times'), numeric=True),
               L.column('last', _('Last')), L.column('payload', _('Payload'))]
    table = [L.row(row['letter'].pk, {
        'topic': L.cell(row['letter'].topic, strong=True, sub=[row['connection']],
                        chips=[L.chip('neutral', _('Resolved'))] if row['letter'].resolved_at else ()),
        'reason': L.cell(row['letter'].get_reason_display()),
        'times': L.cell(row['letter'].count),
        'last': L.cell(moment(row['letter'].last_at), sub=letter_said(row['letter'])),
        'payload': payload(row),
    }, actions(row)) for row in rows]
    filters = [L.choice('reason', _('Reason'), reason, [('', _('Every reason')), *reasons]),
               L.choice('show', _('Show'), show, [('', _('Open ones')), ('all', _('Resolved ones too'))])]
    return page_props(request, label=_('Dead letters'), columns=columns, rows=table, filters=filters, how=[
                          L.how(_('A message that could not be stored, with how often it came.'), _('What is kept here'), figures=False),
                          L.how(_('It holds readings, so the whole message is kept for ever, on a row of its own.'),
                                _('A message refused as too old'), figures=False),
                          L.how(_('Nobody knows when it was measured, so it is no reading. It is here on a row of its own, unless it is '
                                  'the channel’s newest value.'), _('A value that waited on its way without a time of its own'),
                                figures=False),
                          L.how(_('All but the ones refused as too old are deleted 90 days after they last came. After 1000 new ones in an '
                                  'hour, a connection’s others are counted on one row.'), _('How long and how many'), figures=False)],
                      empty=_('No dead letters.'), page=page, pager_query=pager_query)


def alarm_events_props(request, events, *, page, connected, acknowledgeable):
    """Alarm events: the times a rule held, open ones first, each with who acknowledged it; Acknowledge is the row's
    action (a POST with the page's token) on the events in `acknowledgeable` (the alarms' one rule, asked by the view:
    alarms.read.may_acknowledge) that nobody acknowledged yet. "Nothing is sent
    yet" (alarms/_not_sent.html) while no push transport is connected."""
    def clock(event):
        return event.binding.clock if event.binding else None

    def acknowledged(event):
        alarm = getattr(event, 'alarm', None)
        ack = alarm.acknowledgements.all()[0] if alarm is not None and alarm.acknowledgements.all() else None
        if ack is None:
            return L.cell(DASH)
        return L.cell(f'{ack.user or DASH} · {moment(ack.acknowledged_at, clock(event))}')

    def actions(event):
        alarm = getattr(event, 'alarm', None)
        if event.pk not in acknowledgeable or (alarm is not None and alarm.acknowledgements.all()):
            return []
        return [L.post(reverse('sensors:alarm_event_acknowledge', args=[event.pk]), _('Acknowledge'), 'check-circle',
                       labelled=True)]

    columns = [L.column('rule', _('Rule')), L.column('channel', _('Channel')), L.column('place', _('Place')),
               L.column('severity', _('Severity')), L.column('opened', _('Opened')),
               L.column('closed', pgettext('alarm', 'Closed')), L.column('peak', _('Furthest value'), numeric=True),
               L.column('acknowledged', _('Acknowledged'))]
    table = [L.row(event.pk, {
        'rule': L.cell(str(event.rule), strong=True),
        'channel': L.cell(f'#{event.channel_no}'),
        'place': L.cell(str(event.binding.target) if event.binding else DASH),
        'severity': L.cell(chip=L.chip('critical' if event.rule.severity == 'critical' else 'warning',
                                       event.rule.get_severity_display())),
        'opened': L.cell(moment(event.opened_at, clock(event))),
        'closed': L.cell(moment(event.closed_at, clock(event))) if event.closed_at
        else L.cell(chip=L.chip('accent', _('Open'))),
        'peak': L.cell(measured(event.peak, event.rule.quantity_code)),
        'acknowledged': acknowledged(event),
    }, actions(event), status=None if event.closed_at else (
        'critical' if event.rule.severity == 'critical' else 'warning')) for event in events]
    notices = [] if connected.get('push') else [L.notice('not-sent', 'warning', _(
        'Nothing is sent yet: the push transport is not connected (the mobile app comes later). Every notification waits '
        'in the outbox below, with its recipient and level, and is sent once it is.'))]
    return page_props(request, label=_('Alarm events'), columns=columns, rows=table, notices=notices,
                      empty=_('No alarm events.'), page=page)


# The design's order of the state tiles (the ingest, then what needs a look, then what the ingest could not keep).
STATE_ORDER = ('ingest', 'online', 'stale', 'calibration', 'alarms', 'dead', 'qos0', 'refused', 'kept_lost', 'unplaced')


# What the tiles of the state mean, one under each name, for who meets them the first time.
STATE_HOW = (
    ('ingest', gettext_lazy('Sensor service'), gettext_lazy(
        'The program on the farm’s server that takes in what the devices send. While it is down no new value comes in, from any device.')),
    ('stale', gettext_lazy('Channels without a fresh value'), gettext_lazy(
        'Nothing has come from them for longer than their channel allows, or never. Their last value is not used.')),
    ('qos0', gettext_lazy('Messages lost when too many came at once'), gettext_lazy(
        'The device sent them without asking for a receipt (QoS 0), and the queue was full. Counted since the sensor service started.')),
    ('refused', gettext_lazy('Messages the database refused'), gettext_lazy(
        'They are kept under Dead letters with the reason. Counted since the sensor service started.')),
    ('kept_lost', gettext_lazy('Messages lost before they were stored'), gettext_lazy(
        'No other copy is left of them: the readings have a gap. Red until a person has looked at it and acknowledged it.')))


def state_tile(each, now):
    """One state tile in the design's words: its figure, a sub-line from the same read (the ingest's last heartbeat, how
    many devices are offline) and its status: critical for an ingest that is down, never heard or not
    connected to its broker, or an open alarm; warning for an offline device, a channel without a fresh value, a dead
    letter, a message lost. Never OK by default: a tile without a status is plain grey, as the classic page's."""
    key, count = each['key'], each['count']
    sub = status = None
    if key == 'ingest':
        status = None if each['text'] == _('Alive') else 'critical'
        if each.get('heartbeat'):
            sub = _('Last heard %(age)s ago') % {'age': short_age(each['heartbeat'], now)}
    elif key == 'online':
        status = 'warning' if each['offline'] else None
        sub = _('%(count)s offline') % {'count': each['offline']} if each['offline'] else None
    elif key == 'alarms':
        # the classic page's count of open SENSOR alarm events (not the strip's open alarms, alarms.read.attention_all),
        # said so under it; red while one of them is critical, a warning while only warnings are open
        sub = _('Sensor alarm events')
        status = 'critical' if each.get('critical') else ('warning' if count else None)
    elif key == 'kept_lost':
        # a gap in the readings no broker fills: critical until a person acknowledges it, as the heartbeat's kept-loss
        # check (or, without one, the heartbeat) fails until then (REVIEW-followups-2 F2-1, REVIEW-followups-4 F4-4);
        # never cleared by the clock
        status = 'critical' if each.get('unacknowledged') else None
    elif key in ('stale', 'calibration', 'dead', 'qos0', 'refused', 'unplaced'):
        status = 'warning' if count and key != 'unplaced' else None
    return {'key': key, 'label': str(each['label']), 'figure': str(count), 'href': each['url'], 'sub': sub,
            'status': status, 'statusLabel': {'critical': _('Critical'), 'warning': _('Warning')}.get(status)}


def home_props(setup_tiles, state_tiles, now):
    """Overview: the ingest's state and the configuration counted (sensors.views.state_tiles and the setup counts, as the
    classic page reads them), in the design's order and words, worked out at `now` on the company's clock."""
    # a tile the design's order does not name yet goes last, never an error
    ordered = sorted(state_tiles, key=lambda each: STATE_ORDER.index(each['key']) if each['key'] in STATE_ORDER
                     else len(STATE_ORDER))
    keys = {each['key'] for each in state_tiles}
    how = [L.how(text, title, figures=False) for key, title, text in STATE_HOW if key in keys]
    return {
        'how': L.explained(parts=how),
        'state': {'title': _('Sensor service and devices'), 'tiles': [state_tile(each, now) for each in ordered],
                  'meta': _('Worked out %(when)s · %(zone)s') % {'when': when(now), 'zone': company_zone().key}}
        if state_tiles else None,
        'setup': {'title': _('Setup'), 'tiles': [
            {'key': each['url'], 'label': str(each['label']), 'figure': str(each['count']), 'href': each['url'], 'sub': None,
             'status': None, 'statusLabel': None} for each in setup_tiles]} if setup_tiles else None,
        'empty': None if setup_tiles or state_tiles else _(
            'Nothing of the sensors is open to you yet: ask for a right on the Roles page.'),
    }
