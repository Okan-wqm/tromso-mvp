"""What an above, below or "changes faster than" rule would have done over the last days, as its form says it before it is
saved (the button "Try it on the last 7 days"): the stored readings played again, pass by pass, through the judging the
alarm passes ask (sensors/judging.py), as if the rule had been made when those days began. Nothing is written.

THE PASSES. The worker passes within a second of a reading and at least every `sweep` (alarms/worker.py); when it passed is
not kept, nor when a reading came. So a reading is taken to have come when it was measured, there is a pass at each
reading of the channel and one every `sweep` between them. With that, what opens here is what the passes open
(sensors/tests/test_rehearsal.py runs them side by side).

WHAT CANNOT BE SAID, and is named (`Played.unsure`) instead of left out in silence:
- a deadband channel stores a value only once it moved by the deadband or its heartbeat came. The passes judged every
  value; the next stored row, or the channel's state after the last, says how low and how high the ones before it went
  (`run_min`, `run_max`), and they lay within the deadband of the stored one before them. Where they may have crossed the
  threshold, what the rule did then is not known (UNSTORED);
- a reading that came late (`LATE`) and says other than the values around it: when it came is not kept (CAME_LATE).
A rule on "no fresh value" or "device offline" asks when readings or messages came, which is not kept: not played at all.

THE COST. Most of the time nothing can change: no event is open and every value is inside, or one is open and every value is
past. So the readings are first summed up in slices of time (`_slices`, one statement: the lowest and the highest of each);
only the stretches around a slice where something may change are read (`_rows`, one statement) and played. A stretch is
left out only when the state it is entered in cannot change in it (`_Now.settled`), else it is read after all. With more
readings to play than READINGS fewer days are played, and said."""
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from math import inf, nextafter
from typing import NamedTuple

from django.conf import settings
from django.db import connection
from django.db.models import Q

from farm.models import Site
from farm.models.site import zone_of

from . import alarms, judging, read, withheld
from .models import AlarmEvent, AlarmKind, Binding, Reduction
from .models.alarm import THRESHOLD_KINDS
from .models.binding import place_site
from .quality import BAD_MASK, LATE

DAYS = 7
SPANS = (*(timedelta(days=days) for days in range(DAYS, 0, -1)), timedelta(hours=12), timedelta(hours=6), timedelta(hours=3),
         timedelta(hours=1))                     # the time played: the longest whose readings are no more than READINGS
SLICE = timedelta(minutes=5)
READINGS = 100_000                               # readings played for one press at most, every channel together
# The channels one press takes, in the order of their codes: as many as SUMMED expected readings (five channels read every
# second), at least one and at most CHANNELS. Measured on a loaded machine: 0.1 to 0.5 s to sum up the seven days of a
# channel read every second.
SUMMED, CHANNELS = 5 * 7 * 86_400, 20

CALM, STEADY, LOUD = 'calm', 'steady', 'loud'    # nothing can open; an open event stays; anything may change
UNSTORED, CAME_LATE = 'unstored', 'late'         # why what opened cannot be said (Played.unsure)


@dataclass(frozen=True)
class Opening:
    opened_at: datetime
    closed_at: datetime | None                   # None: still open when the time played ended


@dataclass
class Played:
    """One channel's answer: what would have opened, `unsure` why that is not certain (UNSTORED, CAME_LATE; none: it is),
    `days` the days with readings on the clock of the channel's place (`zone`, its last one's; None: it had no place, where
    no rule is judged), `opened` how many events the saved rule did open; `withheld`: part of the time it was in confidential
    work hidden from whoever is looking, and is left out (sensors/withheld.py)."""
    channel: object
    openings: list = field(default_factory=list)
    unsure: set = field(default_factory=set)
    days: set = field(default_factory=set)
    zone: object = None
    opened: int | None = None
    withheld: bool = False


@dataclass(frozen=True)
class Rehearsal:
    since: datetime
    until: datetime
    played: list                                 # [Played], a channel each
    left_out: int = 0                            # channels one press does not take (`_fitting`)


class _Row(NamedTuple):
    at: datetime
    value: float
    n: int = 1                                   # more than 1: values not stored lie between the row before and this one
    low: float | None = None
    high: float | None = None
    late: bool = False
    stored: bool = True                          # False: the channel's newest value, in its state only


@dataclass
class _Stay:
    """A channel's time at one place within the time played; `to_the_end`: it is there still when that ends. A time withheld
    from whoever is looking cuts it in two."""
    played: Played | None
    binding: Binding
    start: datetime
    end: datetime
    to_the_end: bool
    since: datetime                              # when the time played begins: the sweeps are counted from it
    zone: object                                 # the clock of its place's site, else of its device's
    floor: datetime                              # its readings are read from here on: it came then, or a withheld time ended
    alone: datetime | None = None                # the first row after a withheld time: its run began inside (withheld.parts)
    slices: list = field(default_factory=list)   # [_Slice], those with readings, in order
    newest: _Row | None = None                   # the channel's newest value, when its state alone keeps it


@dataclass(frozen=True)
class _Slice:
    start: datetime
    count: int
    first: datetime
    last: datetime
    low: float
    high: float


def playable(rule):
    return rule.kind in THRESHOLD_KINDS


def rehearse(rule, until, delay, saved=None, spans=SPANS):
    """The Rehearsal of `rule` (an AlarmRule, saved or not, playable) up to `until`, its events closing once it was over for
    `delay` (the severity's "Clear after"); with `saved`, the stored rule the form edits, what that one did open. Six
    statements and one more for each channel whose stretch left out had to be read after all."""
    channels = sorted(alarms.channels_of(rule), key=lambda channel: (channel.device.code, channel.code))
    left_out, channels = len(channels), _fitting(channels, spans[0])
    left_out -= len(channels)
    stays = _stays(channels, until - spans[0], until)
    sums = _slices(stays, rule, until - spans[0], until)
    states = withheld.states(channel.channel_no for channel in channels)
    for stay, slices in zip(stays, sums):
        stay.newest = _newest(stay, states.get(stay.binding.channel.channel_no), until)
        stay.slices = slices + _open_run(stay, slices)
    for span in spans:
        since = until - span
        plans = [_plan(rule, stay, max(stay.start, since), delay) for stay in stays]
        if sum(count for _pieces, count in plans) <= READINGS:
            break
    found = {channel.pk: Played(channel, withheld=any(
        first < until and last > since for first, last in withheld.times().get(channel.channel_no, ()))) for channel in channels}
    playing = []
    for stay, (pieces, _count) in zip(stays, plans):
        if stay.end > since:
            stay.played, stay.start, stay.since = found[stay.binding.channel_id], max(stay.start, since), since
            playing.append((stay, pieces))
    _play(rule, playing, delay, until)
    for stay, _pieces in playing:
        zone = stay.played.zone = stay.zone
        for each in stay.slices:
            if each.last >= stay.start:
                stay.played.days |= {max(each.first, stay.start).astimezone(zone).date(), each.last.astimezone(zone).date()}
    if saved is not None:
        opened = Counter(AlarmEvent.objects.filter(
            rule=saved, channel_no__in=[channel.channel_no for channel in channels], opened_at__gte=since,
            opened_at__lte=until).values_list('channel_no', flat=True))
        for channel in channels:
            found[channel.pk].opened = opened[channel.channel_no]
    return Rehearsal(since, until, list(found.values()), left_out)


def _fitting(channels, span):
    """The first of the channels whose readings over `span`, as often as their devices are expected to send, one press can
    sum up."""
    expected = 0
    for index, channel in enumerate(channels[:CHANNELS]):
        expected += span.total_seconds() / max(channel.device.expected_interval_s, 1)
        if index and expected > SUMMED:
            return channels[:index]
    return channels[:CHANNELS]


def _stays(channels, since, until):
    """[_Stay]: where each channel was between the two moments, as the passes find it (Binding.visible)."""
    known = {channel.pk: channel for channel in channels}
    bindings = (Binding.objects.visible().filter(channel__in=known, valid_from__lt=until)
                .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=since)).order_by('valid_from')
                .annotate(site=place_site()))
    sites = Site.objects.in_bulk({binding.site or known[binding.channel_id].device.site_id for binding in bindings})
    stays = []
    for binding in bindings:
        channel = binding.channel = known[binding.channel_id]
        end, zone = min(binding.valid_to or until, until), zone_of(sites.get(binding.site or channel.device.site_id))
        for start, stop in withheld.without(max(binding.valid_from, since), end, withheld.times().get(channel.channel_no, ())):
            floor = withheld.floor(channel.channel_no, start, binding.valid_from)
            stays.append(_Stay(None, binding, start, stop,
                               stop == end and (binding.valid_to is None or binding.valid_to > until), since, zone, floor,
                               withheld.first_row(channel.channel_no, floor) if floor > binding.valid_from else None))
    return stays


def _reach(rule, stay):
    """How far before a pass the judging may ask for a reading: the rule's time, and for a rate the channel's freshness."""
    return timedelta(seconds=rule.for_s + (stay.binding.channel.fresh_s if rule.kind == AlarmKind.RATE else 0))


def _slices(stays, rule, since, until):
    """[[_Slice]] of each stay: the clean readings of its time, and of what the judging asks before it, summed up; the values
    a deadband channel did not store too."""
    if not stays:
        return []
    found = [[] for _stay in stays]
    reach = [_reach(rule, stay) + SLICE for stay in stays]
    starts = [max(stay.floor, stay.start - each) for stay, each in zip(stays, reach)]
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT s.ord, b.* FROM unnest(%s::int[], %s::timestamptz[], %s::timestamptz[]) '
            'WITH ORDINALITY AS s(channel_no, start, stop, ord) CROSS JOIN LATERAL ('
            'SELECT time_bucket(%s, ts) AS slot, count(*), min(ts), max(ts), min(least(value, run_min)), '
            'max(greatest(value, run_max)) FROM sensors_reading WHERE channel_no = s.channel_no AND ts >= s.start '
            f'AND ts < s.stop AND ts >= %s AND ts <= %s AND (quality & {BAD_MASK}) = 0 GROUP BY 1) b ORDER BY 1, 2',
            [[stay.binding.channel.channel_no for stay in stays], starts, [_stop(stay, until) for stay in stays], SLICE,
             min(starts), until])
        for ordinal, *row in cursor.fetchall():
            found[int(ordinal) - 1].append(_Slice(*row))
    return found


def _open_run(stay, slices):
    """The values after a deadband channel's last stored one, which no reading sums up, as a slice of their own ([] without):
    what its state says of them, or for a stay it left, as far from the last one as its deadband lets them be."""
    last, newest = slices[-1] if slices else None, stay.newest
    begin = last.last + timedelta(microseconds=1) if last is not None else stay.start
    if newest is not None and newest.at >= begin:
        return [_Slice(begin, 1, newest.at, newest.at, newest.low, newest.high)]
    if last is not None and _left_reading(stay, last.last):
        deadband = stay.binding.channel.deadband
        return [_Slice(begin, 1, last.last, last.last, last.low - deadband, last.high + deadband)]
    return []


def _left_reading(stay, last):
    """Whether a deadband channel may have left the place with values read there since `last` that no reading of the place
    says: it stores one each heartbeat, and after a longer silence the one it read last."""
    return not stay.to_the_end and _reduced(stay) and (
        stay.end - last <= timedelta(seconds=stay.binding.channel.heartbeat_s))


def _stop(stay, until):
    """The end of a stay's readings, not included: when it left; a reading at `until` itself is read."""
    return until + timedelta(microseconds=1) if stay.to_the_end else stay.end


def _kinds(rule, stay):
    """[CALM | STEADY | LOUD] of the stay's slices: CALM where no value can begin to hold the rule, STEADY where every one
    is past an above or below rule's threshold."""
    if rule.kind == AlarmKind.RATE:
        margin = rule.threshold - (stay.binding.channel.deadband if _reduced(stay) else 0)
        reach, kinds, first = _reach(rule, stay) + SLICE, [], 0
        for index, each in enumerate(stay.slices):
            while stay.slices[first].start < each.start - reach:
                first += 1
            # the reading standing where the reach begins lies in the last slice before it
            near = stay.slices[max(first - 1, 0):index + 1]
            kinds.append(CALM if max(one.high for one in near) - min(one.low for one in near) <= margin else LOUD)
        return kinds
    return [CALM if not judging.past(rule, each.low) and not judging.past(rule, each.high)
            else STEADY if judging.past(rule, each.low) and judging.past(rule, each.high) else LOUD for each in stay.slices]


def _reduced(stay):
    return stay.binding.channel.reduction == Reduction.DEADBAND


@dataclass(frozen=True)
class _Piece:
    """A stretch played: its passes are those from `start` to before `end` (None: to the stay's end), over the rows from
    `rows_from` to before `rows_to`. After it a stretch of one kind is left out, up to the next piece or the stay's end
    (`then`; None: nothing is)."""
    rows_from: datetime
    start: datetime
    rows_to: datetime | None = None
    end: datetime | None = None
    then: str | None = None


def _plan(rule, stay, since, delay):
    """([_Piece], how many readings they hold) of a stay's time from `since`. A run of slices of one kind is played until the
    rule has settled in it, and read again from where the judging of what follows may ask back to."""
    slices, kinds, reach, pieces = stay.slices, _kinds(rule, stay), _reach(rule, stay), []
    settle = max(timedelta(seconds=rule.for_s), delay) + SLICE
    piece = _Piece(since - reach, since)
    index = next((i for i, each in enumerate(slices) if each.start + SLICE > since), len(slices))
    while index < len(slices):
        run = next((i for i in range(index, len(slices)) if kinds[i] != kinds[index]), len(slices))
        if kinds[index] != LOUD:
            quiet = max(slices[index].start, since) + settle
            out = next((i for i in range(index, run) if slices[i].start >= quiet), run)
            # back to the last reading at or before the earliest the judging of the next stretch may ask for
            back = next((i for i in range(run - 1, index, -1) if slices[i].last <= slices[run].start - reach), index
                        ) if run < len(slices) else run
            if out < back:
                # one slice more is read: its first row says whether the channel was heard until then
                pieces.append(replace(piece, rows_to=slices[out].start + SLICE, end=slices[out].start, then=kinds[index]))
                piece = _Piece(slices[back].start, slices[run].start) if run < len(slices) else None
        index = run
    pieces += [piece] if piece is not None else []
    return pieces, sum(each.count for piece in pieces for each in slices if each.start + SLICE > piece.rows_from
                       and (piece.rows_to is None or each.start < piece.rows_to))


def _rows(asks, until):
    """[[_Row]] of each (stay, from, to): the clean readings of the stay from one moment to before another (None: to its
    end), in order."""
    found = [[] for _ask in asks]
    if not asks:
        return found
    with connection.cursor() as cursor:
        # OFFSET 0: each stretch looked up by itself; joined, the planner reads every channel's readings of the whole time
        cursor.execute(
            'SELECT s.ord, r.* FROM unnest(%s::int[], %s::timestamptz[], %s::timestamptz[]) '
            'WITH ORDINALITY AS s(channel_no, start, stop, ord) CROSS JOIN LATERAL ('
            'SELECT ts, value, n, run_min, run_max, quality FROM sensors_reading WHERE channel_no = s.channel_no '
            'AND ts >= s.start AND ts < s.stop AND ts >= %s AND ts <= %s '
            f'AND (quality & {BAD_MASK}) = 0 OFFSET 0) r ORDER BY 1, 2',
            [[stay.binding.channel.channel_no for stay, _from, _to in asks],
             [max(stay.floor, start) for stay, start, _to in asks],
             [min(stop or _stop(stay, until), _stop(stay, until)) for stay, _from, stop in asks],
             min(start for _stay, start, _to in asks), until])
        for ordinal, at, value, n, low, high, quality in cursor.fetchall():
            ask = int(ordinal) - 1
            found[ask].append(_Row(at, value) if at == asks[ask][0].alone else
                              _Row(at, value, n, low, high, bool(quality & LATE)))
    return found


class _History:
    """A stay's stored readings as the judging asks for them (sensors/judging.py `history`), and where they cross an above or
    below rule's threshold."""

    def __init__(self, rule, rows):
        self.rows, self.times = rows, [row.at for row in rows if row.stored]
        self.past = [judging.past(rule, row.value) for row in rows] if rule.kind != AlarmKind.RATE else None
        self.inside, self.turns = [], [len(rows)] * len(rows)
        if self.past is None:
            return
        last = None                              # of each row: the time of the last one not past, up to it
        for row, past in zip(rows, self.past):
            last = last if past else row.at
            self.inside.append(last)
        for index in range(len(rows) - 2, -1, -1):       # and the next row on the other side
            self.turns[index] = self.turns[index + 1] if self.past[index] == self.past[index + 1] else index + 1

    def kind(self, index):
        """CALM while a row's value is inside, STEADY while it is past; None for a rate, or without a row."""
        return None if self.past is None or index < 0 else STEADY if self.past[index] else CALM

    def value_at(self, moment, since):
        index = bisect_right(self.times, moment) - 1
        return (self.times[index], self.rows[index].value) if index >= 0 and self.times[index] >= since else None

    def last_inside(self, _rule, after, until):
        index = bisect_right(self.times, until) - 1
        found = self.inside[index] if index >= 0 else None
        return found if found is not None and found > after else None


@dataclass
class _Now:
    """Where a stay's play stands after a pass."""
    opened_at: datetime | None = None
    clear_since: datetime | None = None
    seen: judging.Seen | None = None

    def settled(self, rule, kind):
        """Whether no pass over a stretch of `kind` can change it: no event is open, and the passes saw the value inside; or
        one is, and it is not about to close."""
        if kind == STEADY:
            return self.opened_at is not None and self.clear_since is None and (
                not rule.for_s or self.seen.past_since is not None)
        return self.opened_at is None and (rule.kind == AlarmKind.RATE or not rule.for_s
                                           or self.seen is not None and self.seen.past_since is None)


def _play(rule, playing, delay, until):
    """Plays the pieces of each stay and puts what opens into its Played."""
    # each stay's rows begin with the reading standing there, however old: the passes look back to the stay's start
    standing = read.newest([(stay.binding.channel.channel_no, pieces[0].rows_from, stay.floor, None)
                            for stay, pieces in playing])
    rows = iter(_rows([(stay, standing[number][0] if number in standing and not index else piece.rows_from, piece.rows_to)
                       for number, (stay, pieces) in enumerate(playing) for index, piece in enumerate(pieces)], until))
    for stay, pieces in playing:
        now = _Now()
        for index, piece in enumerate(pieces):
            read_rows = next(rows)
            if index == 0 and read_rows and read_rows[0].late:
                stay.played.unsure.add(CAME_LATE)        # what the channel said then is an older reading, not looked up
            if piece.end is None:
                _passes(rule, stay, _closed(stay, read_rows), piece.start, None, delay, now)
                continue
            _passes(rule, stay, read_rows, piece.start, piece.end, delay, now)
            if not now.settled(rule, piece.then):                        # read after all what was to be left out
                following = pieces[index + 1] if index + 1 < len(pieces) else None
                more = _rows([(stay, piece.rows_to, following and following.start + SLICE)], until)[0]
                read_rows += more
                read_rows = read_rows if following else _closed(stay, read_rows)
                _passes(rule, stay, read_rows, piece.end, following and following.start, delay, now)
        if now.opened_at is not None:
            stay.played.openings.append(Opening(now.opened_at, None if stay.to_the_end else stay.end))


def _newest(stay, state, until):
    """The channel's newest value as a row, when it is stored in its state only (a deadband channel's, since its last stored
    one); None without one of the stay's."""
    if state is None or not state.run_n or state.last_value_ts is None or state.last_value_ts > until or not (
            stay.floor <= state.last_value_ts and (stay.to_the_end or state.last_value_ts < stay.end)):
        return None
    return _Row(state.last_value_ts, state.last_value, state.run_n, state.run_min, state.run_max, stored=False)


def _closed(stay, rows):
    """The last rows of a stay and what came after them unstored: the channel's newest value; or, where it left reading
    (`_left_reading`: the row that closes the run is stored at its next place), a row at the stay's end that says only
    that there were values."""
    last, newest = next((row for row in reversed(rows) if not row.late), None), stay.newest
    if newest is not None and (last is None or newest.at > last.at):
        return rows + [newest]
    if not _left_reading(stay, last.at if last is not None else stay.start):
        return rows
    if last is None:
        stay.played.unsure.add(UNSTORED)         # there for less than a heartbeat: nothing says what it read
        return rows
    return rows + [_Row(stay.end, last.value, 2, -inf, inf, stored=False)]


def _passes(rule, stay, rows, start, end, delay, now):
    """Every pass from `start` to before `end` (None: to the stay's end), each judged as the worker's is, `now` moved on."""
    channel, scale_from = stay.binding.channel, alarms.scale_from(stay.binding.channel)
    _late(rule, stay, rows, start)
    rows = [row for row in rows if not row.late]
    times, history = [row.at for row in rows], _History(rule, rows)
    sweep = timedelta(seconds=settings.ALARM_WORKER['sweep'])
    stop = end or stay.end
    index, at = bisect_right(times, start) - 1, start
    if start != stay.start:                      # a stretch begun again: its first pass is the next one of the rhythm
        at = stay.since - (stay.since - start) // sweep * sweep
        at = min(at, *times[bisect_left(times, start):][:1], at)
    _unstored(rule, stay, rows, index, now)
    while at < stop or at == stop and end is None and stay.to_the_end:
        while index + 1 < len(rows) and times[index + 1] <= at:
            index += 1
            _unstored(rule, stay, rows, index, now)
        row, following = rows[index] if index >= 0 else None, rows[index + 1] if index + 1 < len(rows) else None
        # the channel was heard all the while up to a row that closes a run: it read values it did not store
        heard = following is not None and following.n > 1
        when = None if row is None else at if heard else row.at
        state = read.State(channel.channel_no, row.value if row else None, when, when, when, 0, channel.fresh_s, at)
        opened = now.opened_at is not None
        judged = judging.holds(rule, state, True, at, opened, stay.binding, scale_from, now.seen, history)
        if heard and rule.kind == AlarmKind.RATE and UNSTORED not in stay.played.unsure and any(
                judging.holds(rule, replace(state, value=value), True, at, opened, stay.binding, scale_from, now.seen,
                              history).holds != judged.holds for value in _between(stay, rows, index)):
            stay.played.unsure.add(UNSTORED)
        step = judging.step(judged.holds, opened, now.clear_since, at, delay)
        now.seen, now.clear_since = judged.seen, step.clear_since
        if step.closes:
            stay.played.openings.append(Opening(now.opened_at, at))
            now.opened_at = now.clear_since = None
        if step.opens:
            now.opened_at = at
        if not state.fresh or history.kind(index) is not None and now.settled(rule, history.kind(index)):
            # nothing fresh, and every pass up to the next reading leaves it as this one did; or nothing changes until the
            # value crosses the threshold
            turn = history.turns[index] if state.fresh else index + 1
            if turn >= len(rows):
                break
            at = rows[turn].at
        else:
            at = stay.since + ((at - stay.since) // sweep + 1) * sweep
            at = min(at, following.at) if following is not None else at
    while index + 1 < len(rows) and times[index + 1] < stop:             # the rows no pass had to look at
        index += 1
        _unstored(rule, stay, rows, index, now)


def _between(stay, rows, index):
    """(lowest, highest) of the values not stored between a row and the next, as far as is known: no further than the run
    says, and within the deadband of the row (one as far off is stored)."""
    following, deadband = rows[index + 1], stay.binding.channel.deadband
    if index < 0:
        return following.low, following.high
    low = max(following.low, nextafter(rows[index].value - deadband, inf))
    high = min(following.high, nextafter(rows[index].value + deadband, -inf))
    return (low, high) if low <= high else (following.low, following.high)      # the deadband was another then


def _unstored(rule, stay, rows, index, now):
    """Names UNSTORED when values not stored after a row may lie on the other side than the row's of what is judged next: the
    threshold, or an open event's, past its hysteresis (and the threshold too, when the event is about to close). A rate
    asks pass by pass (`_passes`)."""
    if index + 1 >= len(rows) or rows[index + 1].n == 1 or rule.kind == AlarmKind.RATE:
        return
    low, high = _between(stay, rows, index)
    sign = 1 if rule.kind == AlarmKind.HIGH else -1
    limits = [rule.threshold - sign * rule.hysteresis] if now.opened_at is not None else []
    if not limits or not (rows[index].value - limits[0]) * sign > 0:
        limits.append(rule.threshold)
    for limit in limits:
        was = index >= 0 and (rows[index].value - limit) * sign > 0
        if ((low - limit) * sign > 0) != was or ((high - limit) * sign > 0) != was:
            stay.played.unsure.add(UNSTORED)


def _late(rule, stay, rows, start):
    """Names CAME_LATE when a reading that came late says other than the value standing at its time: another side of the
    threshold, for a rate another value."""
    standing = None
    for row in rows:
        if not row.late:
            standing = row
        elif row.at >= start - _reach(rule, stay) and (
                standing is None or row.value != standing.value if rule.kind == AlarmKind.RATE
                else judging.past(rule, row.value) != (standing is not None and judging.past(rule, standing.value))):
            stay.played.unsure.add(CAME_LATE)
