"""THE cut of what the probes measured at the days of confidential work (core.sealing): a probe is a standing fact of its
place (sensors/sealing.py), so a farm's own binding, its channel, its device and its alarms read as if there were no trial
on every day outside it, and what was measured while its place was in a cell hidden from whoever is looking is not for them,
ever: no value, count, mean, lowest, highest or last value of it.

One rule, by the channel: `times` are the stretches a channel's values are withheld over: where a binding of it held, and
the place it held was in such a cell. A value is a moment's, so the cut is by moments, on the cell's site's clock, and a
channel moved into a tank for a trial and back keeps the farm's its own earlier and later days. Every reader of the readings
(the hypertable, its rollups) and of the channels' states cuts by it: through sensors/read.py (`stays_of`, `newest`) and
`states` here, or it reads for the system and says so; `sensors.tests.test_withheld` finds one that does neither.

A deadband channel's stored row holds the lowest, the highest, the sum and the number of the values since the row before it
that were not stored. So the first row stored after a stretch may tell of values inside it: it is read as its own value and
no more (`parts`, `states`).

The stretches of a place itself, whatever was bound there, and the words that stand over them are farm/water/unshown.py's.

Nothing of it is asked for a person from whom nothing is hidden, nor for the system: a farm without confidential work pays
no statement (core.sealing.hidden_cells)."""
from datetime import timedelta

from django.db import connection
from django.db.models import Q

from core import sealing
from farm.models.site import zone_of
from farm.water import unshown

from .models import Binding, Channel, ChannelState
from .quality import BAD_MASK, LATE

INSTANT = timedelta(microseconds=1)         # the database's own step: a stretch this long holds the reading it begins with


def times():
    """{channel number: [(from, until), ...]} of the values withheld from whoever is looking, in order, none touching the
    next; read once a request."""
    cells = sealing.hidden_times(Binding)
    if not cells:
        return {}

    def read():
        places, found = list(cells), {}
        for number, unit, system, loop, begins, ends in (
                sealing.unsealed(Binding).filter(is_deleted=False).filter(
                    Q(point__unit__in=places) | Q(point__system__in=places) | Q(system__in=places))
                .values_list('channel__channel_no', 'point__unit', 'point__system', 'system', 'valid_from', 'valid_to')):
            for place in (unit, system, loop):
                for first, last in cells.get(str(place), ()) if place else ():
                    begin, end = max(first, begins), last if ends is None else min(last, ends)
                    if begin < end:
                        found.setdefault(number, []).append((begin, end))
        return {number: unshown.joined(stretches) for number, stretches in found.items()}
    return sealing.memo(('withheld readings', sealing.this_minute()), read)


def said(channel):
    """The sentence of a channel's withheld times, on its device's site's clock; '' without any: what its own pages say
    where a calibration of that time is not among the ones listed."""
    stretches = times().get(channel.channel_no)
    return unshown.sentence(stretches, zone_of(channel.device.site)) if stretches else ''


def hides(channel_no, moment):
    """Whether what the channel measured at `moment` is withheld from whoever is looking."""
    return moment is not None and any(first <= moment < last for first, last in times().get(channel_no, ()))


def floor(channel_no, moment, least):
    """The lowest moment a look-up back from `moment` may reach for the channel: `least` (None: no bound), or the end of the
    last withheld stretch that had begun by then. Past `moment` when that is withheld itself, and an older value is never
    given for it: it is not the one that stood then."""
    last = max((last for first, last in times().get(channel_no, ()) if first <= moment), default=None)
    return least if last is None else last if least is None else max(least, last)


def parts(channel_no, begin, end):
    """[(from, until, alone)] of the stretch from `begin` to `end` that the channel's values are read over, without its
    withheld times; `alone`: the row there counts as its own value, not as the ones since the row before it (the first one
    stored after a withheld stretch: it may close a run begun inside)."""
    stretches = times().get(channel_no)
    if not stretches:
        return [(begin, end, False)]
    found = []
    for start, finish in without(begin, end, stretches):
        after = max((last for _first, last in stretches if last <= start), default=None)
        row = None if after is None else first_row(channel_no, after)
        if row is None or not start <= row < finish:
            found.append((start, finish, False))
            continue
        found += [part for part in ((start, row, False), (row, row + INSTANT, True), (row + INSTANT, finish, False))
                  if part[0] < part[1]]
    return found


def first_row(channel_no, moment):
    """The time of the first usable row the channel stored in time from `moment` on (a late one closes no run); None
    without one."""
    def read():
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT ts FROM sensors_reading WHERE channel_no = %s AND ts >= %s '
                           f'AND (quality & {BAD_MASK | LATE}) = 0 ORDER BY ts LIMIT 1', [channel_no, moment])
            row = cursor.fetchone()
        return row and row[0]
    return sealing.memo(('first row after', channel_no, moment), read)


def states(channel_nos):
    """{channel number: ChannelState} of the channels the ingest has written, as whoever is looking may read them: without
    the newest value, the newest stored one or the values between the two where they were measured at a withheld time
    (`withheld` then says it of the newest value). When the channel was last heard is its device's and is kept."""
    found = ChannelState.objects.in_bulk(list(channel_nos))
    for number in found.keys() & times().keys():
        state = found[number]
        state.withheld = hides(number, state.last_value_ts)
        if state.withheld:
            state.last_value = state.last_value_ts = state.last_good_at = state.last_quality = None
        if hides(number, state.anchor_ts):
            state.anchor_ts = state.anchor_value = state.anchor_quality = None
            state.run_n = 0 if state.withheld else min(state.run_n, 1)
            state.run_sum = state.run_min = state.run_max = state.last_value
    return found


def told(rows):
    """The rows of ChannelState a viewer that shows them as they are stored (the database viewer) may show: without those of
    a channel they may not see, and those whose newest or newest stored value is withheld."""
    gone = Q()
    for number, stretches in times().items():
        for first, last in stretches:
            gone |= Q(channel_no=number) & (Q(last_value_ts__gte=first, last_value_ts__lt=last)
                                            | Q(anchor_ts__gte=first, anchor_ts__lt=last))
    return rows.filter(channel_no__in=Channel.all_objects.values('channel_no')).exclude(gone) if gone else rows


def message_hidden(device_id, first, last=None, old=False):
    """Whether a device's own message kept as it came (a refused one, the one a listener saw), received at `first` (to
    `last`: the same one again), may hold values withheld from whoever is looking: one of its channels was in such work then,
    or, of a message refused for its `old` time, at any time before: nobody knows from here when it was measured."""
    hidden = times()
    if not hidden or device_id is None:
        return False

    def read():
        found = {}
        for number, device in (sealing.unsealed(Channel).filter(channel_no__in=list(hidden))
                               .values_list('channel_no', 'device_id')):
            found.setdefault(device, []).extend(hidden[number])
        return found
    stretches = sealing.memo(('withheld devices', sealing.this_minute()), read).get(device_id, ())
    return any(begin <= (last or first) and (old or first < end) for begin, end in stretches)


def without(begin, end, stretches):
    """[(from, until)]: the stretch from `begin` to `end` without `stretches` (in order)."""
    found = []
    for first, last in stretches:
        if begin < min(first, end):
            found.append((begin, min(first, end)))
        begin = max(begin, last)
    return [*found, (begin, end)] if begin < end else found
