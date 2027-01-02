"""The words of the sensors panels of their own, one source for both looks: the classic templates read them through the
template tag `sensor_words` (templatetags/sensors_words.py) and the new look's panels (core/formpanels.py, Resource.next_panels)
from here. Each is the msgid the template said itself."""
from django.utils.functional import lazy
from django.utils.translation import gettext_lazy as _

LAST_MESSAGE = _('Last message')
WHAT_EACH_CHANNEL_READ = _('What each channel read')
MEASURED = _('Measured')
DEAD_LETTERS = _('Sensor messages not stored')
LOADING = _('Loading…')
CHANNELS = _('Channels')
PLACEMENT = _('Placement')
CHANNEL = _('Channel')
QUANTITY = _('Quantity')
VALUE = _('Value')
HEARTBEAT_S = _('Heartbeat (s)')
STATE = _('State')
NO_CHANNELS_YET_ADD_THEM_ON = _('No channels yet: add them on the Channels page.')
PLACED_AT = _('Placed at')
NOT_PLACED_OUT_OF_THE_WATER = _('Not placed: out of the water, its readings belong to no place.')
MOVE_DEVICE = _('Move device')
WHERE = _('Where')
FROM = _('From')
UNTIL = _('Until')
NOW = _('now')
NEVER_PLACED_YET = _('Never placed yet.')
REPLACING_THE_SECRET_MAKES_A_NEW = _('Replacing the secret makes a new one, shown once. The old one stops working once the broker’s '
      'files are written again.')
REPLACE_THE_SECRET = _('Replace the secret')

# For a template: {name in lower case: the words}, said as the template's trans tag said them (a msgid's per cent signs are
# doubled, as a template's msgid has them: core.formpanels.said).
_said = lazy(lambda text: str(text).replace('%%', '%'), str)
WORDS = {name.lower(): _said(value) for name, value in dict(globals()).items() if name.isupper() and name != 'WORDS'}


def fresh_short(channel):
    """'' or why the channel's freshness is too short for how its device sends: less than two of the device's intervals,
    or than its heartbeat and one interval. A value is stored a heartbeat apart at the least and one interval late, so a
    message that comes in time is then already "no recent data", and its alarm opens and closes over and over."""
    from django.utils import formats
    from django.utils.translation import gettext
    every = channel.device.expected_interval_s
    enough = max(2 * every, channel.heartbeat_s + every)
    if channel.fresh_s >= enough:
        return ''
    return gettext('A value is fresh for %(seconds)s seconds only, and this device’s next one may come after %(enough)s: '
                   'values that arrive in time will show as “no recent data”, and an alarm on it will come and go. More '
                   'heartbeats (3 is the usual) or a longer heartbeat avoid it.') % {
        'seconds': formats.localize(channel.fresh_s), 'enough': formats.localize(enough)}


def fresh_for(channel):
    """How long a channel's value stays fresh, on its Storing tab."""
    from django.utils import formats
    from django.utils.translation import gettext
    return gettext('Channel number %(number)s. A value is fresh for %(heartbeats)s heartbeats: %(seconds)s seconds.') % {
        'number': formats.localize(channel.channel_no), 'heartbeats': formats.localize(channel.fresh_heartbeats),
        'seconds': formats.localize(channel.heartbeat_s * channel.fresh_heartbeats)}     # of the form's own two values


def calibration_said(found):
    """(chip kind or '', its words) of a sensors.read.CalibrationDay: by which day the probe is to be calibrated, that the
    day has passed, or that it never was: no day is named then, since nobody entered one. One that may have been calibrated
    in confidential work hidden from whoever is looking says that too: the day is of the calibrations they may read."""
    from django.utils import formats
    from django.utils.translation import gettext

    from farm.water import unshown

    from .read import LATE
    if found.last is None:
        said = gettext('Never calibrated')
    else:
        said = (gettext('Calibration was due %(day)s') if found.state == LATE else gettext('Calibrate by %(day)s')) % {
            'day': formats.date_format(found.day, 'DATE_FORMAT')}
    if found.withheld:
        said = unshown.words() if found.last is None else f'{said} ({unshown.words()})'
    return ('warning' if found.state else ''), said


def ingest_said(connections, now=None):
    """{connection id: (chip kind, its words, [line])} of the active ones of `connections`: whether the ingest is
    connected to each now, by its last heartbeat (sensors.read.ingest_state), with that heartbeat's time and version and
    how many messages waited in the ingest then (one figure for all its connections). One not connected says when its
    last message was stored: since when it is cut is stored nowhere, and that is the last sign of it. One without a
    heartbeat says nothing of the queue: an old figure says nothing of now."""
    from django.utils import timezone
    from django.utils.translation import gettext

    from . import read
    from .lists import moment
    found = read.ingest_state(now or timezone.now())
    chips = {'': ('ok', gettext('Connected')), read.CUT: ('critical', gettext('Not connected to the broker')),
             read.DOWN: ('critical', gettext('No heartbeat')), read.NEVER: ('critical', gettext('No heartbeat yet'))}
    said = {}
    for connection in connections:
        reason, row, lines = found.of(connection.pk), found.rows.get(connection.pk), []
        if reason is None:
            continue
        if reason == read.CUT:
            lines.append(gettext('Last message stored %(when)s') % {'when': moment(row.last_commit_at)}
                         if row.last_commit_at else gettext('No message stored yet'))
        if row is not None:
            beat = gettext('Last heartbeat %(when)s') % {'when': moment(row.heartbeat_at)}
            lines.append(beat + (f" · {gettext('version %(version)s') % {'version': row.version}}" if row.version else ''))
        if reason in ('', read.CUT):
            lines.append(gettext('Messages waiting in the ingest: %(count)s') % {'count': row.queue_depth})
        said[connection.pk] = (*chips[reason], lines)
    return said


def counts_said(devices):
    """{device id: [line]} of `devices`: what the ingest has counted of each one's messages since it first heard it
    (DeviceState): taken, and of those late and sent again (a value at the newest one's own time: written once), and
    refused (kept as dead letters)."""
    from django.utils.translation import gettext

    from farm.templatetags.stock import number

    from .models import DeviceState
    states = DeviceState.objects.in_bulk([device.pk for device in devices])

    def lines(state):
        if state is None:
            return [gettext('No message yet')]
        count = {name: number(getattr(state, f'{name}_total')) for name in ('accepted', 'late', 'ignored', 'dead')}
        return [gettext('Messages taken: %(accepted)s (late: %(late)s, sent again: %(ignored)s)') % count,
                gettext('Messages refused: %(dead)s') % count]
    return {device.pk: lines(states.get(device.pk)) for device in devices}


def letter_said(letter):
    """The lines under a dead letter's last time: when it first came, and once resolved, who said so and when (nobody
    named when that person's account is gone)."""
    from django.utils.translation import gettext

    from core.people import person_name

    from .lists import moment
    lines = [gettext('First %(when)s') % {'when': moment(letter.first_at)}]
    if letter.resolved_at:
        said = {'when': moment(letter.resolved_at)}
        lines.append(gettext('Resolved by %(who)s, %(when)s') % {**said, 'who': person_name(letter.resolved_by)}
                     if letter.resolved_by else gettext('Resolved %(when)s') % said)
    return lines
