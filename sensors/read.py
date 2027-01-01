"""THE read API of the sensor values. Nothing here writes; nothing else reads the readings, the rollups or the state.

- `latest(channel_nos, now)`: each channel's last good value from `sensors_channel_state` (never the hypertable), fresh
  while both its device time and its receipt are at most the channel's `fresh_s` old (its heartbeat times its own
  `fresh_heartbeats`: 3 unless the farm set another, 1 to 20);
- `value_at(channel_no, moment)`: the newest clean reading at or before a moment, never one from after it (a stored value
  stands until the next one: the deadband stores a value when it moves); every such look-up goes through `newest`, with
  a lower time bound;
- `segments(target, quantity, start, end)`: the channels bound to a target over a window, each clipped to the time it was
  there, in the order they count (A1: the point's own, primary then backup, a unit's middle point before its others,
  then the system's); a moved sensor gives one segment per place;
- `series(target, quantity, start, end)`: the buckets a chart draws. The bucket width is the window over `max_points`
  snapped up to the LADDER (each width a multiple of the one before, so regrouping is exact); below five minutes the
  clean readings themselves are bucketed (no minute rollup: the plan's gate removed it, migration 0003), up to an hour
  the five-minute rollup (migration 0019), up to a day the hour rollup, and days and weeks are the site's local days
  built from the hours (a day the clocks go back has 25 hours) (`tier_of`). Every bucket's mean is sum(sum)/sum(n) and
  its range the runs' extremes: exact, never a mean of means. Which probe a bucket is made of is `place_rows`' rule:
  hour by hour (five minutes by five minutes on the finer tiers) the first probe in the place's one order that has a
  clean reading, every stay of it merged; a backup, another point or the system's channel only where the ones before
  it have none, and the bucket says which. What was measured beside the line and left out of it is said with its
  lowest and highest (`Chart.beside`). A gap is a spacing between two drawn values longer than the channel's freshness:
  it is shown, never filled;
- `now_of(target, quantity, now)`: the State of the probe that speaks for a place now, by the same order, only a value
  taken while the probe was bound there (`Binding.took`);
- `gaps(buckets, start, end, now)`: those gaps;
- `device_status(devices, now)`: online while a message came within as many of the device's intervals as the platform
  owner allows (core.platform.device_offline_intervals).

A unit's chart reads its middle point's channels, then its system's; a system's, the system's and its loop's; a point's,
its own (and the system's when it is a system's middle point); a piece of equipment's, its own. A place has exactly the
readings taken while a channel was bound there, at every tier: on a rollup's tiers the whole buckets of a binding come
from the rollup and the parts of a bucket it only partly holds (a move, a device taken out, a window's edge) from the
readings (`parts_of`), so a bucket that holds a move is shared by the two places.

What was measured at a place while it was in confidential work hidden from whoever is looking is not in any answer
(sensors/withheld.py, the one cut): no value, no count, no mean; a chart says it (`Chart.withheld`) where a gap would look
like a dead probe."""
import math
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.db import connection, transaction
from django.db.models import OuterRef, Q, Subquery
from django.utils import timezone

from core import elapsed, platform
from farm.models import Equipment, SamplingPoint, System, Tank
from farm.models.site import zone_of
from farm.models.water_point import OWNER_FIELDS, PointKind, site_of
from farm.models.water import NBS
from farm.water import calculation, deffeyes, messages, parameters, read as water_read, unshown
from farm.water.evaluate import is_fresh
from farm.water.parameters import PH
from farm.water.read import (WINDOW, Series as WaterSeries, as_parameter, choose, ph_on_nbs)

from . import quantities, withheld
from .models import Binding, Calibration, Channel, ChannelStatus, DeviceState, Reduction
from .quality import BAD_MASK

MAX_POINTS, CAP = 600, 1500
SECOND, MINUTE, HOUR, DAY = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
LADDER = [SECOND, 5 * SECOND, 15 * SECOND, 30 * SECOND, MINUTE, 5 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 3 * HOUR,
          6 * HOUR, 12 * HOUR, DAY, 7 * DAY]
RAW, ROLLUP_5M, ROLLUP_1H, LOCAL_DAY = 'raw', '5m', '1h', 'day'
# The rollups by tier: the view and the width of its buckets (sensors 0019 and 0003), the one list of them
# (sensors/storage.py checks the database against it). Each width of the ladder a tier reads is a multiple of its
# rollup's, so regrouping its buckets is exact.
ROLLUPS = {ROLLUP_5M: ('sensors_rollup_5m', 5 * MINUTE), ROLLUP_1H: ('sensors_rollup_1h', HOUR)}
EPOCH = datetime(2000, 1, 3, tzinfo=dt_timezone.utc)      # time_bucket's origin for widths under a month
# How far back a look-up of the newest reading at or before a moment looks first: one chunk of the readings (sensors
# 0002). A channel that sends has a reading within its heartbeat (a day at most), so nearly every look-up ends there;
# only one with nothing in it looks further, as far as its own floor (`newest`).
PROBE = 7 * DAY
# How far apart the moments one statement looks up may lie: about four chunks.
ENVELOPE = 31 * DAY
# Where a segment's channel is bound, in the order the places count (A1).
SENSOR, SYSTEM_SENSOR, EQUIPMENT_SENSOR = 'sensor', 'system_sensor', 'equipment_sensor'
ORIGIN_RANK = {SENSOR: 0, SYSTEM_SENSOR: 1, EQUIPMENT_SENSOR: 0}
ROLE_RANK = {'primary': 0, 'backup': 1}


# ---- latest and a moment -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class State:
    channel_no: int
    value: float | None
    at: datetime | None            # the device time of the value
    good_at: datetime | None       # when the last good value known to be new was received (a waited one is not)
    seen_at: datetime | None
    quality: int | None
    fresh_s: int
    now: datetime
    withheld: bool = False         # its newest value was measured in confidential work hidden from whoever is looking

    @property
    def fresh_from(self):
        """The moment the value's freshness is counted from: the older of its device time and its receipt (a gateway
        replaying an old backlog delivers values received now but measured long ago, which are not fresh); None
        without a good value."""
        if self.good_at is None or self.at is None:
            return None
        return min(self.good_at, self.at)

    @property
    def fresh(self):
        """Fresh while both the device time of the value and its receipt are within the channel's freshness
        (`fresh_from`)."""
        if self.fresh_from is None:
            return False
        return self.now - self.fresh_from <= timedelta(seconds=self.fresh_s)

    @property
    def fresh_for(self):
        """The seconds the value stays fresh after its device time, for a reader that counts from there (the farm's water,
        through sensors/provider.py): `fresh_s`, less what `fresh_from` lies before the device time (a clock ahead, a
        message that waited at the broker), never more. Without a good receipt it never was fresh."""
        if self.fresh_from is None:
            return -self.fresh_s
        return math.floor(self.fresh_s - (self.at - self.fresh_from).total_seconds())

    @classmethod
    def of(cls, channel_no, row, fresh_s, now):
        """The state of a channel from its `sensors_channel_state` row (None: the ingest has not written it yet)."""
        return cls(channel_no, getattr(row, 'last_value', None), getattr(row, 'last_value_ts', None),
                   getattr(row, 'last_good_at', None), getattr(row, 'last_seen_at', None),
                   getattr(row, 'last_quality', None), fresh_s, now, getattr(row, 'withheld', False))

    def taken_at(self, binding):
        """The state as the binding's place may read it: itself when its value was taken while the channel was bound
        there (`Binding.took`), else the same without a value: a probe's value from its previous place, or from the air
        between two places, is nothing measured here."""
        return self if self.value is None or binding.took(self.at) else replace(self, value=None, at=None, good_at=None)


def latest(channel_nos, now=None):
    """{channel_no: State} of the channels given (a channel the ingest has not written yet has no value)."""
    now = now or timezone.now()
    channel_nos = list(channel_nos)
    fresh = dict(Channel.all_objects.filter(channel_no__in=channel_nos).values_list('channel_no', 'fresh_s'))
    states = withheld.states(channel_nos)
    return {number: State.of(number, states.get(number), fresh.get(number, 0), now) for number in channel_nos}


def value_at(channel_no, moment, since=None):
    """(ts, value) of the channel's newest clean reading at or before `moment` (and at or after `since`, when given);
    None when it has none (`newest`)."""
    return newest([(channel_no, moment, since, None)]).get(0)


def newest_sql(channel, moment, floor, ceiling, low='%s', high='%s'):
    """THE look-up of the newest clean reading at or before a moment, as SQL (one row, the primary key (channel_no, ts)
    read backwards), for a LATERAL join: `channel`, `moment`, `floor` and `ceiling` are SQL expressions (the reading's
    time is at or before the moment, at or after the floor and before the ceiling), `low` and `high` the envelope every
    look-up of the statement lies in (by default two parameters). They are constants, so TimescaleDB leaves every chunk
    outside them out when it plans: without a lower bound, planning the look-up read every chunk's catalogue, 1.2 s a
    fresh session at 523 chunks (ten years of them) against 10 ms with one (the sensor-tiers panel's A7)."""
    return (f'SELECT ts, value FROM sensors_reading WHERE channel_no = {channel} AND ts <= {moment} '
            f'AND ts >= {floor} AND ts < {ceiling} AND ts >= {low} AND ts <= {high} AND (quality & {BAD_MASK}) = 0 '
            f'ORDER BY ts DESC LIMIT 1')


def newest(lookups):
    """{index: (ts, value)}: for each look-up (channel_no, moment, floor, ceiling) of `lookups` (by its index), the
    channel's newest clean reading at or before the moment, at or after the floor and before the ceiling (None: no
    floor, no ceiling); an index without one is left out. Every reader of "the value at a moment" asks here (value_at,
    the alarm rules' rate, the water's sources through sensors/provider.py) or, inside a statement of its own, reads
    `newest_sql` with a floor of its own (the replay's pages: the channel's freshness).

    Two statements at most for moments within ENVELOPE of each other, whatever the number of look-ups: first each looks back
    no further than PROBE (or its own floor, when nearer), all inside one constant envelope; then only those that found
    nothing and may look further look again, down to their own floor, the envelope from the lowest of those floors (none:
    every chunk, the one case planned as before). The answers are those of one look-up without the probe: when a reading
    lies in the nearer stretch, the newest is there. Moments further apart are asked in a statement a stretch: in one,
    every look-up was planned over every chunk between the oldest and the newest of them.

    A moment withheld from whoever is looking gives nothing, and a later one never a value from before the stretch."""
    lookups = [(number, moment, withheld.floor(number, moment, floor), ceiling) for number, moment, floor, ceiling in lookups]
    near = {index: moment - PROBE if floor is None else max(floor, moment - PROBE)
            for index, (_number, moment, floor, _ceiling) in enumerate(lookups)}
    found = _newest(lookups, near)
    further = {index: floor for index, (_number, _moment, floor, _ceiling) in enumerate(lookups)
               if index not in found and (floor is None or floor < near[index])}
    found.update(_newest(lookups, further))
    return found


def _newest(lookups, floors):
    """{index: (ts, value)} of the look-ups whose index `floors` holds, each down to its floor there (None: none), in
    one statement a stretch of moments (`newest`)."""
    stretches = [[index for index, floor in floors.items() if floor is None], []]        # without a floor: every chunk anyway
    for index in sorted(floors.keys() - set(stretches[0]), key=lambda index: lookups[index][1]):
        if stretches[-1] and lookups[index][1] - lookups[stretches[-1][0]][1] > ENVELOPE:
            stretches.append([])
        stretches[-1].append(index)
    found = {}
    for stretch in filter(None, stretches):
        found.update(_newest_of(lookups, floors, stretch))
    return found


def _newest_of(lookups, floors, indexes):
    """`_newest` of these look-ups, in one statement."""
    low = None if floors[indexes[0]] is None else min(floors[index] for index in indexes)
    sql = ('SELECT l.i, r.ts, r.value FROM unnest(%s::int[], %s::int[], %s::timestamptz[], %s::timestamptz[], '
           '%s::timestamptz[]) AS l(i, channel_no, moment, floor, ceiling) CROSS JOIN LATERAL ('
           + newest_sql('l.channel_no', 'l.moment', "coalesce(l.floor, '-infinity')", "coalesce(l.ceiling, 'infinity')",
                        low="'-infinity'" if low is None else '%s')
           + ') r')
    params = [indexes, [lookups[index][0] for index in indexes], [lookups[index][1] for index in indexes],
              [floors[index] for index in indexes], [lookups[index][3] for index in indexes],
              *([] if low is None else [low]), max(lookups[index][1] for index in indexes)]
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return {index: (ts, value) for index, ts, value in cursor.fetchall()}


# ---- where a target's values come from ------------------------------------------------------------------------
@dataclass(frozen=True)
class Segment:
    channel_no: int
    start: datetime
    end: datetime
    role: str
    origin: str
    fresh_s: int
    reduced: bool                 # deadband: a stored row may stand for messages up to a heartbeat before it
    moved_in: bool                # the binding started inside the window (a move or a first binding)
    ph_scale: str = ''            # a pH channel's scale when not NBS (sensors.Channel.ph_scale), else ''
    ph_scale_from: datetime | None = None    # when that pH channel's scale changed (its values from before: none)
    order: tuple = ()             # its probe's place in the one order of the target's (`order_of`): equal ones are merged
    binding: object = field(default=None, compare=False)   # the stay itself (its `target`: the place it was bound to)
    every_s: int = 0              # its device sends about this often
    alone: bool = False           # its row counts as its own value only (withheld.parts)


@dataclass(frozen=True)
class Bound:
    """Bindings of a target that count alike: `where` (a Q over bindings), the origin of their values and, where they are
    at several points, those points in the order they count (a unit's own water: the middle point first). Over a window
    (`places_during`): `during`, [(from, until)] the times they are the target's (a loop's only while the unit was in it;
    None: no bound; none: always), and `rank`, their place in the order when it is not the one they are listed in."""
    where: Q
    origin: str
    points: tuple = ()
    during: tuple = ()
    rank: int | None = None


def order_of(rank, bound, binding, scale=''):
    """THE order the probes of one place count in, as a sort key: the tier (`rank`: the index of its `bound` among the
    target's), the point (a unit's middle first), primary before backup, and a pH channel's scale, so values on two
    scales are never merged. Every reader that picks one probe of several sorts by it."""
    points = [point.pk for point in bound.points]
    return (rank, points.index(binding.point_id) if binding.point_id in points else 0, ROLE_RANK.get(binding.role, 2), scale)


def places(target):
    """[Bound] of a target, in the order they count, and the sampling points whose manual samples
    belong on its chart. A unit's come from its tiers (`tiers`, owner rule A9 from the one resolver: REVIEW-4, R4-4):
    the bindings of every tier in their order, and the points of the nearest tier that has any (its own water's, else
    its system's loop point)."""
    if isinstance(target, Tank):
        found = tiers(target)
        return ([binding for bindings, _points in found for binding in bindings],
                next((points for _bindings, points in found if points), []))
    if isinstance(target, SamplingPoint):
        found = [Bound(Q(point=target), SENSOR)]
        if target.kind == PointKind.MIDDLE and target.system_id:
            found.append(Bound(Q(system_id=target.system_id), SYSTEM_SENSOR))
        return found, [target]
    if isinstance(target, System):
        loop = SamplingPoint.objects.filter(system=target, kind=PointKind.MIDDLE, is_active=True).first()
        found = [Bound(Q(system=target), SYSTEM_SENSOR)]
        if loop:
            found.append(Bound(Q(point=loop), SENSOR))
        return found, [loop] if loop else []
    if isinstance(target, Equipment):
        return [Bound(Q(equipment=target), EQUIPMENT_SENSOR)], []
    raise TypeError(f'No sensor values for {type(target).__name__}')


def _tiered(found):
    """`tiers`' shape of a unit's Tiers (farm.water.read.Tier): its own first, empty when it has none."""
    own, system = ([], []), []
    for tier in found:
        points = list(tier.points)
        if tier.via == water_read.UNIT:
            own = ([Bound(Q(point__in=points), SENSOR, tuple(points))], points)
        else:
            system.append(([Bound(Q(system_id=tier.owner.pk), SYSTEM_SENSOR),
                            *(Bound(Q(point=point), SYSTEM_SENSOR) for point in points)], points))
    return [own, *system]


def _during(target, start, end):
    """[(from, until, tiers)] of a unit or a system between start and end, oldest first (None: no bound): the tiers as they
    were then (`_tiers_over`), with nothing in them while the place was in confidential work hidden from whoever is looking:
    not its own, and not its system's, which would be said of its water."""
    found = _tiers_over(target, start, end)
    for first, last in unshown.times(target, start, end):
        cut = []
        for since, until, tiered in found:
            cut += [part for part in (
                (since, first if until is None else min(until, first), tiered) if since is None or since < first else None,
                (first if since is None else max(since, first), last if until is None else min(until, last), [([], [])]),
                (last if since is None else max(since, last), until, tiered) if until is None or until > last else None,
            ) if part is not None and (part[0] is None or part[1] is None or part[0] < part[1])]
        found = cut
    return found


def _tiers_over(target, start, end):
    """The tiers of `_during`, cut where the unit was moved to another system (farm/loops.py; FAC-1) and where a point was
    made inactive (FAC-V2). A move shows no day before it in the water of another loop."""
    if isinstance(target, Tank):
        timeline = water_read.tiers_over([target], start, nested=False, sites=False)[target.pk]
        return [(span.since, span.until, _tiered(span.tiers)) for span in timeline.between(start, end)]
    loop_points = water_read.middles_over([target], since=start)
    cuts = sorted({point.inactive_since for point in loop_points if not point.is_active and point.inactive_since < end})
    found = []
    for since, until in zip([None, *cuts], [*cuts, None]):
        points = [point for point in loop_points if water_read.counts_at(point, since or start)]
        found.append((since, until, [([Bound(Q(system=target), SYSTEM_SENSOR),
                                       *(Bound(Q(point=point), SENSOR) for point in points)], points)]))
    return found


def tiers_during(target, start, end):
    """[(from, until, `tiers`)] of a target between start and end, oldest first (`_during`): what each moment of a window is
    read from, for a reader that picks the newest value at each (the replay, sensors/trail.py): at a moment, the values of
    the tiers of that moment, measured then or before."""
    target = _tier_unit(target)
    if isinstance(target, (Tank, System)):
        return _during(target, start, end)
    return [(None, None, tiers(target))]


def places_during(target, start, end):
    """([Bound], [([SamplingPoint], from, until)]): `places` over a window, for what is drawn over it: the bindings with the
    times they were the target's (`Bound.during`), and the points whose manual samples belong on its chart, with the part
    of the window they do."""
    if not isinstance(target, (Tank, System)):
        bounds, points = places(target)
        return bounds, [(points, start, end)] if points else []
    bounds, sampled = {}, []
    for since, until, tiered in _during(target, start, end):
        for rank, bound in enumerate(bound for bindings, _points in tiered for bound in bindings):
            _rank, times = bounds.setdefault(bound, (rank, []))
            if times and times[-1][1] == since:
                times[-1] = (times[-1][0], until)
            else:
                times.append((since, until))
        points = next((points for _bindings, points in tiered if points), [])
        begin, finish = start if since is None else max(since, start), end if until is None else min(until, end)
        if sampled and sampled[-1][0] == points and sampled[-1][2] == begin:
            sampled[-1] = (points, sampled[-1][1], finish)
        elif points:
            sampled.append((points, begin, finish))
    return [replace(bound, rank=rank, during=() if times == [(None, None)] else tuple(times))
            for bound, (rank, times) in bounds.items()], sampled


def tiers(target):
    """[([Bound], [SamplingPoint])]: the tiers of owner rule A9 (`farm.water.read.choose`) for a
    target's water, in the order they count, each with the bindings and the points whose samples are in it. A unit's
    tiers are the one resolver's (`farm.water.read.tiers`, what the water page, the ration and the degree-days read:
    REVIEW-3, R3-10), and so are its chart's (`places`, REVIEW-4, R4-4): the tier of its own-water points (their
    sensors and samples, the middle point first, never the inlet; no bindings and no points when it has none), then its
    system's (the system's own sensors, those on its loop point, and the loop point's samples). A unit's middle point
    is read as its unit. Any other target is one tier, its `places`: a system its own sensors, then those on its loop
    point, and the loop point's samples; another point its own sensors and samples, and its system's sensors when it
    is a system's middle point; a piece of equipment its own sensors."""
    if isinstance(target, SamplingPoint) and target.unit_id and target.kind == PointKind.MIDDLE:
        target = target.unit
    if isinstance(target, Tank):
        return _tiered(water_read.tiers([target], nested=False, sites=False)[target.pk])
    return [places(target)]


def _tier_unit(target):
    """The unit whose tiers `tiers` reads for a target (a unit, or a unit's middle point), else the target."""
    if isinstance(target, SamplingPoint) and target.unit_id and target.kind == PointKind.MIDDLE:
        return target.unit
    return target


def segments(target, quantity, start, end):
    """[Segment] of the channels of `quantity` bound to the target between start and end, in the order they count."""
    return segments_for(places_during(target, start, end)[0], quantity, start, end)


def segments_for(conditions, quantity, start, end):
    """[Segment] of the channels of `quantity` bound by `conditions` ([Bound]) between start and end, in the order they
    count (`segments_and_cuts`)."""
    return segments_and_cuts(conditions, quantity, start, end)[0]


def _times_of(binding, bound, start, end, since=None):
    """[(from, until, whether it came there then)] of one binding between start and end (and from `since`), one for each time
    its bound is the place's (`Bound.during`)."""
    first, last, found = max(binding.valid_from, start), min(binding.valid_to or end, end), []
    if since is not None:
        first = max(first, since)
    for came, left in bound.during or ((None, None),):
        begin, finish = first if came is None else max(first, came), last if left is None else min(last, left)
        if begin < finish:
            found.append((begin, finish, binding.valid_from > start and (came is None or binding.valid_from >= came)))
    return found


def stays_of(binding, rank, bound, start, end):
    """[Segment] of one binding (with its channel) between start and end, `rank` the index of its `bound` among its
    place's (`order_of`): one for each time the bound is the place's (`Bound.during`), none when it has no time there. A pH
    channel's starts no earlier than its last change of scale. Cut at the times withheld from whoever is looking
    (withheld.parts)."""
    channel, scale, since = binding.channel, '', None
    if channel.quantity == PH:
        scale, since = ('' if channel.ph_scale == NBS else channel.ph_scale), channel.ph_scale_from
    return [Segment(
        channel.channel_no, part, stop, binding.role, bound.origin, channel.fresh_s, channel.reduction == Reduction.DEADBAND,
        moved_in and part == begin, scale, since,
        order_of(rank if bound.rank is None else bound.rank, bound, binding, scale), binding,
        channel.device.expected_interval_s, alone)
        for begin, finish, moved_in in _times_of(binding, bound, start, end, since)
        for part, stop, alone in withheld.parts(channel.channel_no, begin, finish)]


def segments_and_cuts(conditions, quantity, start, end):
    """([Segment], [(channel number, the change)], [(from, until)]): the segments of `segments_for`; the pH channels whose
    values in the
    window from before their last change of pH scale were left out, each once (a chart says it even when nothing is
    left to draw: the review of the water-chemistry audit, C4). A pH channel's segment starts no earlier than its last
    change of pH scale (`Channel.ph_scale_from`): what it measured before is on a scale not known any more, and is
    drawn and used nowhere (the water-chemistry audit of 2026-11-19, F1); it says its scale when not NBS
    (`Segment.ph_scale`); and the times of these channels that are withheld from whoever is looking (sensors/withheld.py)."""
    found, cuts, hidden = [], {}, []
    for rank, bound in enumerate(conditions):
        bindings = (Binding.objects.visible().filter(bound.where, channel__quantity=quantity, valid_from__lt=end)
                    .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=start))
                    .select_related('channel', 'system', 'equipment', *(f'point__{owner}' for owner in OWNER_FIELDS)))
        for binding in bindings:
            since = binding.channel.ph_scale_from if quantity == PH else None
            if since is not None and since > max(binding.valid_from, start):
                cuts[binding.channel.channel_no, since] = None      # some of its time here is before the change
            found += stays_of(binding, rank, bound, start, end)
            stretches = withheld.times().get(binding.channel.channel_no)
            if stretches:
                hidden += [(max(first, begin), min(last, finish)) for begin, finish, _came in
                           _times_of(binding, bound, start, end) for first, last in stretches if first < finish and last > begin]
    found.sort(key=lambda segment: (segment.order, segment.start))
    return found, list(cuts), unshown.joined(hidden)


def now_of(target, quantity, now):
    """The State of the probe that speaks for the target now: of the active channels bound there now, in the one order of
    the place's probes (`order_of`), the first whose value is fresh; else the newest value; only a value taken while
    its channel was bound there counts (`Binding.took`). Without one, the first channel's State without a value
    (nothing measured here yet); None when nothing is bound there now."""
    found = []
    for rank, bound in enumerate(places(target)[0]):
        found += [(order_of(rank, bound, binding), binding) for binding in Binding.objects.visible().at(now)
                  .filter(bound.where, channel__quantity=quantity, channel__state=ChannelStatus.ACTIVE)
                  .select_related('channel')]
    if not found:
        return None
    found.sort(key=lambda item: item[0])
    states = latest([binding.channel.channel_no for _order, binding in found], now)
    here = [states[binding.channel.channel_no].taken_at(binding) for _order, binding in found]
    measured = [state for state in here if state.value is not None]
    return next((state for state in measured if state.fresh), max(measured, key=lambda state: state.at, default=here[0]))


# ---- the series -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Bucket:
    start: datetime
    end: datetime
    avg: float
    vmin: float
    vmax: float
    n: int
    first_ts: datetime
    last_ts: datetime
    channel_no: int               # of its last reading, as the three below
    role: str
    origin: str
    fresh_s: int
    segments: tuple = ()          # every Segment its readings are from, in the order they count
    every_s: int = 0              # how often its last reading's device sends

    @property
    def held(self):
        """How long after its last reading the next may come with nothing missing: it is fresh until then, and what says the
        same again is stored one message late at the most (MON-C3)."""
        return timedelta(seconds=self.fresh_s + self.every_s)

    @property
    def channels(self):
        """The channels its readings are from, in the order they count, each once."""
        return tuple(dict.fromkeys(segment.channel_no for segment in self.segments))

    @property
    def other_point(self):
        """Whether a reading in it is from another point of the target than its first (a unit's drain for its middle)."""
        return any(segment.order[1] for segment in self.segments)

    @property
    def other(self):
        """Whether a reading in it is from a backup, another point or the system's channel."""
        return self.other_point or any(segment.role == Binding.Role.BACKUP or segment.origin == SYSTEM_SENSOR
                                       for segment in self.segments)


@dataclass(frozen=True)
class Beside:
    """What a segment measured that is in no bucket of the chart, because a probe before it in the order spoke."""
    segment: Segment
    n: int
    vmin: float
    vmax: float


@dataclass(frozen=True)
class Marker:
    at: datetime
    kind: str                    # 'move', 'calibration' or 'ph_scale' (a pH channel's scale changed)
    channel_no: int


@dataclass
class Chart:
    target: object
    quantity: quantities.Quantity
    start: datetime
    end: datetime
    width: timedelta
    tier: str
    zone: object
    buckets: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    samples: list = field(default_factory=list)     # [farm.water.read.Sampled]: the manual and lab samples
    markers: list = field(default_factory=list)
    reduced: bool = False
    segments: list = field(default_factory=list)
    cuts: list = field(default_factory=list)        # [(channel number, its pH scale's change)]: values left out before it
    beside: list = field(default_factory=list)      # [Beside]: measured here in the window and not in the line
    withheld: list = field(default_factory=list)    # [(from, until)]: what was measured here then is not for the reader

    @property
    def empty(self):
        return not self.buckets


def width_for(start, end, max_points=MAX_POINTS):
    """The ladder's narrowest width that draws the window in at most `max_points` buckets (capped at CAP)."""
    wanted = (end - start) / min(max(max_points, 1), CAP)
    return next((width for width in LADDER if width >= wanted), LADDER[-1])


def tier_of(width):
    """What a chart of buckets `width` wide reads: the readings themselves below five minutes (windows up to 10 hours at
    600 buckets), the five-minute rollup up to an hour (up to 12.5 days), the hour rollup up to a day, and from a day the
    site's local days built from the hours."""
    if width < ROLLUPS[ROLLUP_5M][1]:
        return RAW
    return ROLLUP_5M if width < HOUR else ROLLUP_1H if width < DAY else LOCAL_DAY


def _start_of(moment, grain):
    """The start of the rollup bucket `grain` wide that `moment` is in (time_bucket's, counted from its origin)."""
    return EPOCH + (moment - EPOCH) // grain * grain


def parts_of(segment, grain=HOUR):
    """((first, last), [(from, to)]): the whole buckets `grain` wide inside the segment, from first to last, which the
    rollup of that width gives exactly, and the parts of the buckets it only partly holds (where a binding began or
    ended inside one: a move, a window's edge), read from the raw readings, so a bucket that holds a move is shared by
    the two places, never given whole to one. Each part lies inside one bucket (the replay keys it by that hour, which
    ends after every reading in it)."""
    first = _start_of(segment.start, grain)
    if first < segment.start:
        first += grain
    last = _start_of(segment.end, grain)
    if last <= first:
        # No whole bucket: the stay is inside one, or crosses one border (01:30-02:20 by hours): one part per bucket.
        cut = min(first, segment.end)
        return (first, first), [(start, end) for start, end in ((segment.start, cut), (cut, segment.end)) if start < end]
    return (first, last), [(start, end) for start, end in ((segment.start, first), (last, segment.end)) if start < end]


def place_rows(segments, width, tier, zone):
    """THE readings of a place, clean values only: ([(start, n, sum, min, max, first, last, Segment, (Segment, ...))],
    [Beside]). A reading belongs to where the probe was at its time: each of `segments` is a stay, and a place has ONE
    order of its probes (`order_of`, `Segment.order`). In each hour (five minutes on the five-minute tier, the bucket
    itself below it) the first probe in that order with a reading speaks, every stay of that order is merged, and the
    buckets drawn are made of those hours; so a probe replaced, lifted or dead part of a day leaves the rest of the day
    to the next one, and nothing that was not drawn is lost: it is the second list, per segment. The bucket names the
    Segment of its last reading and every Segment in it. A bucket holds one pH scale only: that of the first in order.

    On a rollup's tier the whole buckets of the rollup come from it and the parts of its buckets from the readings
    (`parts_of`), each part a branch of its own with its own constant bounds (two time ranges joined by OR in one branch
    were planned against every chunk: 320 to 558 ms at 523 chunks against 11 to 35 ms as a UNION ALL, the sensor-tiers
    panel's A7). Each sum adds its rows in time order: a float sum in whatever order the database meets the rows
    (parallel workers) differed in its last digit from one read to the next, so the same chart and its CSV were not the
    same twice. One statement, whatever the number of stays; with one order nothing is ranked."""
    if not segments:
        return [], []
    clean = f'(quality & {BAD_MASK}) = 0'
    orders = {order: index for index, order in enumerate(sorted({segment.order for segment in segments}))}
    scales = {scale: index for index, scale in enumerate(sorted({segment.ph_scale for segment in segments}))}
    local = [zone.key] if tier == LOCAL_DAY else []
    on = ', %s' if tier == LOCAL_DAY else ''
    branches, params = [], []
    for index, segment in enumerate(segments):
        who = f'{orders[segment.order]} AS o, {scales[segment.ph_scale]} AS scale, {index} AS seg'
        if tier == RAW:
            grain, parts = width, [(segment.start, segment.end)]
        else:
            view, grain = ROLLUPS[ROLLUP_1H if tier == LOCAL_DAY else tier]
            (first, last), parts = parts_of(segment, grain)
            if first < last:
                branches.append(f'SELECT {who}, bucket AS g, time_bucket(%s, bucket{on}) AS b, n::bigint AS n, sum_v AS s, '
                                f'vmin AS lo, vmax AS hi, first_ts AS f, last_ts AS l FROM {view} '
                                f'WHERE channel_no = %s AND bucket >= %s AND bucket < %s AND n > 0')
                params += [width, *local, segment.channel_no, first, last]
        run = ('1::bigint AS n, value AS s, value AS lo, value AS hi' if segment.alone else
               'n::bigint AS n, coalesce(run_sum, value) AS s, coalesce(run_min, value) AS lo, '
               'coalesce(run_max, value) AS hi')
        for begin, finish in parts:
            branches.append(f'SELECT {who}, time_bucket(%s, ts) AS g, time_bucket(%s, ts{on}) AS b, {run}, '
                            f'ts AS f, ts AS l FROM sensors_reading WHERE channel_no = %s AND ts >= %s AND ts < %s AND {clean}')
            params += [grain, width, *local, segment.channel_no, begin, finish]
    rows, spoke = ' UNION ALL '.join(branches), 'true'
    if len(orders) > 1:
        best = 'min(o) OVER (PARTITION BY g)'
        if len(scales) > 1:                 # one scale a bucket: the first in order's; the others' hours are left out of it
            rows = f'SELECT u.*, first_value(scale) OVER (PARTITION BY b ORDER BY o) AS drawn FROM ({rows}) u'
            best = 'min(o) FILTER (WHERE scale = drawn) OVER (PARTITION BY g)'
        rows, spoke = f'SELECT p.*, {best} AS best FROM ({rows}) p', 'o IS NOT DISTINCT FROM best'
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT CASE WHEN {spoke} THEN b END, CASE WHEN NOT ({spoke}) THEN seg END, sum(n)::bigint, '
                       f'sum(s ORDER BY f, s), min(lo), max(hi), min(f), max(l), (array_agg(seg ORDER BY l DESC, seg))[1], '
                       f'array_agg(DISTINCT seg) FROM ({rows}) r GROUP BY 1, 2 ORDER BY 1, 2', params)
        found = cursor.fetchall()
    return ([(begin, *figures, segments[last], tuple(segments[index] for index in sorted(every)))
             for begin, left, *figures, last, every in found if left is None],
            [Beside(segments[left], n, low, high) for _begin, left, n, _sum, low, high, *_rest in found if left is not None])


def _bucket_end(start, width, tier, zone):
    if tier != LOCAL_DAY:
        return start + width
    local = start.astimezone(zone)
    days = width // DAY
    return datetime.combine(local.date() + timedelta(days=days), local.time(), tzinfo=zone).astimezone(dt_timezone.utc)


def zone_for(target):
    """The clock of the target's site (the company's for a department without a site)."""
    return zone_of(site_of(target))


def series(target, quantity, start, end, *, max_points=MAX_POINTS, now=None, place=None):
    """The Chart of a target's `quantity` between start and end (end after start); `place`: its `places_during` them, when
    the caller has read it."""
    if end <= start:
        raise ValueError('The end comes after the start.')
    now = now or timezone.now()
    zone = zone_for(target)
    width = width_for(start, end, max_points)
    tier = tier_of(width)
    bounds, sampled = place or places_during(target, start, end)
    found, cuts, hidden = segments_and_cuts(bounds, quantity, start, end)
    rows, beside = place_rows(found, width, tier, zone)
    buckets = [Bucket(begin, _bucket_end(begin, width, tier, zone), total / n, low, high, int(n), first, last,
                      segment.channel_no, segment.role, segment.origin, segment.fresh_s, every, segment.every_s)
               for begin, n, total, low, high, first, last, segment, every in rows]
    blank = gaps(buckets, start, end, now)
    # Said of the place's own times in confidential work always, and of another place its water is read from (its system) where
    # nothing else was drawn: there a gap would look like a dead probe.
    hidden = unshown.joined([*unshown.times(target, start, end), *(
        (max(first, begin), min(last, finish)) for first, last in hidden
        for begin, finish in (blank if buckets else [(start, end)]) if first < finish and last > begin)])
    chart = Chart(target, quantities.get(quantity), start, end, width, tier, zone, buckets,
                  gaps(buckets, start, end, now, hidden) if hidden else blank, segments=found,
                  reduced=any(s.reduced for s in found), cuts=cuts, beside=beside, withheld=hidden)
    chart.samples = _samples(sampled, quantity)
    channel_nos = {segment.channel_no for segment in found}
    scale_changes = {(segment.ph_scale_from, segment.channel_no) for segment in found
                     if segment.ph_scale_from is not None and start < segment.ph_scale_from < end}
    chart.markers = sorted(
        [Marker(segment.start, 'move', segment.channel_no) for segment in found if segment.moved_in]
        + [Marker(at, 'calibration', number) for at, number in Calibration.objects.filter(
            channel__channel_no__in=channel_nos, valid_from__gt=start, valid_from__lt=end)
           .values_list('valid_from', 'channel__channel_no')]
        + [Marker(at, 'ph_scale', number) for at, number in scale_changes], key=lambda marker: marker.at)
    return chart


def gaps(buckets, start, end, now, hidden=()):
    """[(from, to)]: spacings between drawn values longer than the channel's freshness and one interval of its device
    (`Bucket.held`), and before the first and after the last one inside the window (up to now). Never filled. `hidden`: the
    times withheld from the reader, which are no gap: what is left of a spacing beside them is one by the same length."""
    if not buckets:
        return []
    spacings = [(start, buckets[0].first_ts, buckets[0].held),
                *((before.last_ts, after.first_ts, before.held) for before, after in zip(buckets, buckets[1:])),
                (buckets[-1].last_ts, min(end, now), buckets[-1].held)]
    return [(begin, finish) for first, last, held in spacings for begin, finish in withheld.without(first, last, hidden)
            if finish - begin > held]


def _samples(sampled, quantity):
    """[farm.water.read.Sampled] of the manual and lab samples of a water quantity at a place's points, oldest first
    (`sampled`: the second of its `places_during`)."""
    if quantity not in parameters.COLUMNS:
        return []
    return [each for points, begin, finish in sampled for each in water_read.measured(points, quantity, begin, finish)]


def bound_quantities(target, start, end, place=None):
    """The quantities of the channels bound to the target in the window, in the catalogue's order (`place`: `series`)."""
    found = set()
    for bound in (place or places_during(target, start, end))[0]:
        for came, left in bound.during or ((None, None),):
            begin, finish = start if came is None else max(came, start), end if left is None else min(left, end)
            found |= set(Binding.objects.visible().filter(bound.where, valid_from__lt=finish)
                         .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=begin))
                         .values_list('channel__quantity', flat=True))
    return [code for code in quantities.CODES if code in found]


# ---- a place's water history (Tank › Water, System › Water) ------------------------------------------------------
BANDS = (('critical_low', max), ('warning_low', max), ('warning_high', min), ('critical_high', min))
WORKED = (parameters.NH3_N.code,)       # worked out from each sample by the water read, never measured


@dataclass(frozen=True)
class Worked:
    """A value worked out from one sample (its NH₃-N from its TAN, pH and temperature): the value with its status, or
    None with the reason it could not be worked out (the water read's own words)."""
    at: datetime
    value: float | None
    status: str
    note: str
    point_id: object


@dataclass
class History:
    """The water of a place over a window: one Chart per parameter on ONE time axis (`series`: the sensors' buckets and
    gaps, the manual samples, the moves and calibrations), the values worked out from the samples (`worked`, by code),
    and the fish's limits today as bands (`bands`: {code: {bound: float}}, the strictest bound of the species' rows, as
    a value is judged against every row; a code with no row has no band: "no limit", never an assumed one)."""
    target: object
    start: datetime
    end: datetime
    zone: object
    charts: list
    worked: dict
    bands: dict
    judged: dict = field(default_factory=dict)   # {code: {sample id: status}}: each live sample's value judged


def sampled_codes(target, start, end, place=None):
    """The measured parameters with a live manual or lab sample at the target's points in the window (`place`: `series`)."""
    found = {code for points, begin, finish in (place or places_during(target, start, end))[1]
             for code in water_read.sampled(points, begin, finish, parameters.COLUMNS)}
    return [code for code in parameters.COLUMNS if code in found]


def bands_of(limits):
    """{code: {bound: float}} of the fish's limit rows ({code: [WaterLimit]}, farm.water.read.limits_now): per bound the
    strictest of the rows that set it (the highest low, the lowest high); a bound no row sets is left out."""
    found = {}
    for code, rows in limits.items():
        bounds = {}
        for bound, pick in BANDS:
            values = [getattr(row, bound) for row in rows if getattr(row, bound) is not None]
            if values:
                bounds[bound] = float(pick(values))
        if bounds:
            found[code] = bounds
    return found


def water_history(target, start, end, *, now=None, max_points=MAX_POINTS):
    """The History of a unit's, a system's or a point's water between start and end: every quantity bound there in the
    window and every parameter sampled there, in the catalogue's order, each the `series` of the same window (the
    charts share one time axis); the NH₃-N worked out from each live sample with a TAN (farm.water.read.history: the
    sample's own pH and temperature, judged as the history page judges it); every live sample's value judged as the
    history page judges it (`judged`: {code: {sample id: status}}, for the fish of its day); the fish's limits as
    bands."""
    if end <= start:
        raise ValueError('The end comes after the start.')
    now = now or timezone.now()
    place = places_during(target, start, end)
    codes = set(bound_quantities(target, start, end, place)) | set(sampled_codes(target, start, end, place))
    charts = [series(target, code, start, end, max_points=max_points, now=now, place=place)
              for code in quantities.CODES if code in codes]
    worked, judged = {}, {}
    samples = [sample for points, begin, finish in reversed(place[1])                      # newest first
               for sample in water_read.samples_of(points=points, since=begin, before=finish) if not sample.is_deleted]
    if samples:
        for row in reversed(water_read.history(samples)):            # samples_of is newest first: oldest first here
            for code, reading in row.readings.items():
                if code not in WORKED and reading.value is not None:
                    judged.setdefault(code, {})[row.sample.pk] = str(reading.status)
            if row.sample.tan_mg_l is None:
                continue
            for code in WORKED:
                reading = row.readings.get(code)
                if reading is not None:
                    worked.setdefault(code, []).append(Worked(
                        row.sample.measured_at, None if reading.value is None else float(reading.value),
                        str(reading.status), str(reading.note or ''), row.sample.point_id))
    place = target.unit if isinstance(target, SamplingPoint) and target.unit_id else target
    return History(target, start, end, zone_for(target), charts, worked, bands_of(water_read.limits_now(place)), judged)


# ---- devices ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DeviceStatus:
    online: bool
    last_message_at: datetime | None
    last_seq: int | None


def device_status(devices, now=None):
    """{device id: DeviceStatus}: online while its last message is at most as many expected intervals old as
    the platform owner allows (core.platform.device_offline_intervals)."""
    now, missed = now or timezone.now(), platform.device_offline_intervals()
    devices = list(devices)
    states = DeviceState.objects.in_bulk([device.pk for device in devices])
    intervals = dict(type(devices[0]).all_objects.filter(pk__in=[d.pk for d in devices])
                     .values_list('pk', 'expected_interval_s')) if devices else {}
    found = {}
    for device in devices:
        state = states.get(device.pk)
        last = state.last_message_at if state else None
        limit = timedelta(seconds=missed * intervals.get(device.pk, device.expected_interval_s))
        found[device.pk] = DeviceStatus(last is not None and now - last <= limit, last, state.last_seq if state else None)
    return found


# ---- when a probe is to be calibrated ----------------------------------------------------------------------------
SOON, LATE = 'soon', 'late'


@dataclass(frozen=True)
class CalibrationDay:
    """When a channel's probe is to be calibrated again, on its site's clock (said by words.calibration_said)."""
    channel: Channel
    last: datetime | None        # its last calibration; None: never calibrated, and `day` counts from the day it was made
    day: date
    state: str                   # LATE: the day has passed; SOON: it is near, or today; '': later
    withheld: bool = False       # it may have been calibrated since, in confidential work hidden from whoever is looking


def calibration_days(channels=None, now=None):
    """{channel id: CalibrationDay} of `channels` (None: every one) that have an interval (`calibrate_every_days`) and are
    listened to: not of a retired channel, nor of one whose device or connection is switched off. A day is near as many
    days before it as the platform owner says (core.platform.calibration_soon_days), and never before half the interval is
    over: a probe calibrated every week would else be near its day all week."""
    now = now or timezone.now()
    found = Channel.objects.filter(calibrate_every_days__isnull=False, device__is_active=True, device__is_deleted=False,
                                   device__connection__is_active=True)
    if channels is not None:
        found = found.filter(pk__in=[channel.pk for channel in channels])
    last = Calibration.objects.filter(channel=OuterRef('pk'), valid_from__lte=now).order_by('-valid_from')
    found = list(found.exclude(state=ChannelStatus.RETIRED).select_related('device__site')
                 .annotate(calibrated_at=Subquery(last.values('valid_from')[:1])))
    soon = platform.calibration_soon_days() if found else 0
    days = {}
    for channel in found:
        zone, every = zone_of(channel.device.site), channel.calibrate_every_days
        day = timezone.localdate(channel.calibrated_at or channel.created_at, zone) + timedelta(days=every)
        left = (day - timezone.localdate(now, zone)).days
        unseen = withheld.times().get(channel.channel_no, ())
        days[channel.pk] = CalibrationDay(channel, channel.calibrated_at, day,
                                          LATE if left < 0 else SOON if left <= min(soon, every // 2) else '',
                                          any(channel.calibrated_at is None or until > channel.calibrated_at
                                              for _begins, until in unseen))
    return days


def calibrations_due(now=None):
    """[CalibrationDay] of the probes to calibrate, the longest waiting first: the day has passed, is today or is near."""
    return sorted((found for found in calibration_days(now=now).values() if found.state),
                  key=lambda found: (found.day, str(found.channel)))


# ---- the Deffeyes replay (owner amendments A6, A7, A8) ---------------------------------------------------------
PAGE = 2000                   # frames at most in one page
# What a frame reads: what a unit's chart is drawn from (farm/water/calculation.py), the required first.
REPLAY_INPUTS = (*calculation.REQUIRED, *calculation.OPTIONAL)
MANUAL, ASSUMED = 'manual', 'assumed'
FROM_CONDUCTIVITY = 'conductivity'          # a frame's salinity by the read's rule from its own probe (R9-6)
CONDUCTIVITY_25 = 'conductivity_25_us_cm'
# How far before the range a carried value may come from: the longest heartbeat's freshness (three days).
CARRY = timedelta(days=3)


@dataclass(frozen=True)
class FrameInput:
    value: float
    origin: str                   # 'sensor', 'system_sensor', 'manual', 'assumed'
    age_s: float                  # seconds between its measurement and the frame
    channel_no: int | None = None
    ph_scale: str = ''            # a pH from a channel on another scale: that scale (`value` is then on NBS)
    as_measured: float | None = None    # such a pH as the probe measured it


@dataclass(frozen=True)
class Candidate:
    """A value one source gave for a frame (`read.choose` reads its `at`)."""
    at: datetime
    input: FrameInput


@dataclass(frozen=True)
class FramePoint:
    dic: float                    # mmol/L
    alkalinity_meq: float
    ph: float
    co2_mg_l: float


@dataclass(frozen=True)
class Frame:
    at: datetime
    inputs: dict                  # code -> FrameInput
    point: FramePoint | None
    missing: tuple = ()           # the required codes without a usable value at that moment
    # why there is no diagram: the pH and the alkalinity cannot go together (deffeyes.why_impossible), or the water of that
    # moment is not for the reader (unshown.words)
    impossible: str = ''
    figure: int | None = None     # the index of its diagram in Frames.figures


@dataclass
class Frames:
    """One page of a replay: frames `cursor` to `next` (None: the last page) of `total`."""
    target: object
    start: datetime
    end: datetime
    step: timedelta
    tier: str
    total: int
    cursor: int
    next: int | None
    frames: list = field(default_factory=list)
    figures: list = field(default_factory=list)   # deffeyes.figure of each different water of the page


def replay_step(step):
    """The ladder's narrowest width at least `step` (the user's step is kept, never widened to fit a cap: A7)."""
    return next((width for width in LADDER if width >= step), LADDER[-1])


def replay_rows(found, first, step, count, tier):
    """{(segment index, frame index): (ts, value)}: each segment's value at each of `count` moments from `first` every
    `step`, taken while it was bound there. ONE query for every segment and moment. Below an hour the live view's rule
    (`value_at`, sensors/provider.py): the newest clean reading at or before the moment, given only when it is no older
    than the channel's freshness (a staler one is never used); above, the hours of the span read once and each moment
    given the last value of the newest hour ENDED by it (never an hour still running at the moment), an hour a segment
    only partly holds giving the last reading of its part (`parts_of`, `newest_sql`)."""
    if not found or count < 1:
        return {}
    numbers = [segment.channel_no for segment in found]
    starts = [segment.start for segment in found]
    ends = [segment.end for segment in found]
    fresh = [segment.fresh_s for segment in found]
    last = first + (count - 1) * step
    if tier == RAW:
        return _raw_rows(numbers, starts, ends, fresh, first, last, step, count)
    rows = {}
    reach = timedelta(seconds=max(fresh)) + HOUR
    # The parts of hours a segment only partly holds (`parts_of`): each its last clean reading, in the same query.
    spans = [parts_of(segment) for segment in found]
    parts = [(index, _start_of(start, HOUR), start, end) for index, (_whole, edges) in enumerate(spans)
             for start, end in edges]
    with connection.cursor() as cursor:
        cursor.execute(
            f'SELECT 0, channel_no, bucket, last_ts, vlast FROM sensors_rollup_1h WHERE channel_no = ANY(%s) '
            f'AND bucket >= %s AND bucket < %s '
            f'UNION ALL SELECT e.ord, e.channel_no, e.hour, r.ts, r.value FROM unnest(%s::int[], %s::timestamptz[], '
            f'%s::timestamptz[], %s::timestamptz[]) WITH ORDINALITY AS e(channel_no, hour, lo, hi, ord) '
            f'CROSS JOIN LATERAL ({newest_sql("e.channel_no", "e.hi", "e.lo", "e.hi")}) r',
            [list(set(numbers)), max(min(starts), first - reach), last,
             [numbers[index] for index, *_rest in parts], [hour for _index, hour, *_rest in parts],
             [start for *_rest, start, _end in parts], [end for *_rest, end in parts],
             min((start for *_rest, start, _end in parts), default=first),
             max((end for *_rest, end in parts), default=first)])
        for ordinal, number, bucket, last_ts, value in cursor.fetchall():
            key = ('part', parts[int(ordinal) - 1][0]) if ordinal else number
            rows.setdefault(key, []).append((bucket, last_ts, value))
    found_rows = {}
    for index, segment in enumerate(found):
        (whole_from, whole_to), _edges = spans[index]
        hours = sorted([row for row in rows.get(segment.channel_no, []) if whole_from <= row[0] < whole_to]
                       + rows.get(('part', index), []))
        ended = [row[0] + HOUR for row in hours]
        for slot in range(count):
            position = bisect_right(ended, first + slot * step) - 1
            if position >= 0:
                found_rows[(index, slot)] = (hours[position][1], hours[position][2])
    return found_rows


# A raw page reads its readings in one of two ways, the same values either way (sensors/tests/test_replay.py
# ValueAtTests): at a step this short or shorter every reading of the span, the last of each step kept (about as many
# readings as frames at 1 Hz); at a longer one a look-up per frame and segment, which reads about one reading per frame
# however dense the readings are. Measured read only on the development data (about 1 Hz, nine segments, 2000 frames):
# at 1 s the span's readings 0.3 s, the look-ups 0.6 to 1.2 s; at 60 s the span's readings (sorted) 7 to 9 s, the
# look-ups 0.65 to 0.95 s.
SPAN_STEP = timedelta(seconds=5)
RUNTIME_EXCLUSION = 'timescaledb.enable_runtime_exclusion'


def _raw_rows(numbers, starts, ends, fresh, first, last, step, count):
    """`replay_rows` below an hour (the live view's rule at each moment, `SPAN_STEP` says which way it is read): the
    newest clean reading of a segment at or before the moment, no older than the channel's freshness (`newest_sql`).
    The page's own bounds are constants, so TimescaleDB leaves out the chunks outside them when it plans."""
    segments = ('WITH s AS (SELECT * FROM unnest(%s::int[], %s::timestamptz[], %s::timestamptz[], %s::int[]) '
                'WITH ORDINALITY AS s(channel_no, valid_from, valid_to, fresh_s, ord))')
    if step <= SPAN_STEP:
        # The newest before the first moment, then per segment and step the last clean reading of the step (the one at
        # or before the moment that ends it), carried to the next moments while it is fresh.
        before = newest_sql('s.channel_no', '%s::timestamptz',
                            'greatest(s.valid_from, %s::timestamptz - make_interval(secs => s.fresh_s))', 's.valid_to')
        sql = (f'{segments} SELECT s.ord, 0, r.ts, r.value FROM s CROSS JOIN LATERAL ({before}) r '
               f'UNION ALL SELECT s.ord, ceil(extract(epoch FROM r.ts - %s) / %s::numeric)::int AS slot, max(r.ts), '
               f'last(r.value, r.ts) FROM s JOIN sensors_reading r ON r.channel_no = s.channel_no AND r.ts > %s '
               f'AND r.ts <= %s AND r.ts >= s.valid_from AND r.ts < s.valid_to AND (r.quality & {BAD_MASK}) = 0 '
               f'GROUP BY s.ord, slot')
        with connection.cursor() as cursor:
            cursor.execute(sql, [numbers, starts, ends, fresh, first, first, first - timedelta(seconds=max(fresh)),
                                 first, first, step.total_seconds(), first, last])
            stepped = {}
            for ordinal, slot, ts, value in cursor.fetchall():
                stepped.setdefault(int(ordinal) - 1, {})[slot] = (ts, value)
        rows = {}
        for index, slots in stepped.items():
            carried, fresh_for = None, timedelta(seconds=fresh[index])
            for slot in range(count):
                carried = slots.get(slot, carried)
                if carried is not None and first + slot * step - carried[0] <= fresh_for:
                    rows[(index, slot)] = carried
        return rows
    # One indexed look-up per segment and moment (`newest_sql`, the primary key (channel_no, ts) read backwards, one
    # row), every pair of the page in one statement. The runtime exclusion of TimescaleDB, which would only find again
    # the chunks left out when planning, is switched off for this one query and then set back to what it was (a caller's
    # enclosing transaction keeps its own setting): it cost about 60 µs on every look-up (0.8 s instead of 0.2 s for
    # 10 000 of them on the development data).
    lookup = newest_sql('s.channel_no', 'm.at', 'greatest(s.valid_from, m.at - make_interval(secs => s.fresh_s))',
                        's.valid_to')
    sql = (f'{segments}, m AS (SELECT * FROM unnest(%s::timestamptz[]) WITH ORDINALITY AS m(at, slot)) '
           f'SELECT s.ord, m.slot, r.ts, r.value FROM s CROSS JOIN m CROSS JOIN LATERAL ({lookup}) r')
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(f"SELECT current_setting('{RUNTIME_EXCLUSION}'), set_config('{RUNTIME_EXCLUSION}', 'off', true)")
        previous = cursor.fetchone()[0]
        cursor.execute(sql, [numbers, starts, ends, fresh, [first + slot * step for slot in range(count)],
                             first - timedelta(seconds=max(fresh)), last])
        found = {(int(ordinal) - 1, int(slot) - 1): (ts, value) for ordinal, slot, ts, value in cursor.fetchall()}
        cursor.execute(f"SELECT set_config('{RUNTIME_EXCLUSION}', %s, true)", [previous])
        return found


class FramesRefused(ValueError):
    """A replay asked for with a range, a step or a cursor it cannot take (`deffeyes_frames`): the asker's to put right,
    never the core's refusal of a water, which is said on its frame."""


def deffeyes_frames(target, start, end, step, cursor=0, size=PAGE):
    """A page of the Frames of a unit's or a system's water from start to end (end not included) every `step` (snapped
    up to the ladder): frames `cursor` on, at most `size`. Per frame and input, by owner rule A9 through the live
    view's one function (`farm.water.read.choose`, over the `tiers` of the target): the newest of the fresh values of the
    unit's own places (each channel's clean value at or before the frame and no older than its freshness, each point's
    fresh manual or lab sample), else of its system's, else (salinity only) the fresh-water assumption, else missing; never a value from after the frame, never one carried
    past its freshness, never one in between. A frame with every required input has the whole diagram of that water
    (A8: farm/water/deffeyes.py's figure with the fish's limits, as the unit's chart draws it), in one box for the page
    (it holds every point of the page); frames whose diagram reads exactly the same values share one figure. A pH from
    a channel on another scale than NBS is put on the NBS scale with the frame's own temperature and salinity, as the
    live view does (`_on_nbs`); where it cannot be, the frame has no pH and no diagram, and `impossible` says why."""
    if end <= start:
        raise FramesRefused('The end comes after the start.')
    step = replay_step(step)
    total = -(-(end - start) // step)
    if not 0 <= cursor < total or size < 1:
        raise FramesRefused('The cursor is a frame of the range.')
    count = min(size, total - cursor)
    first = start + cursor * step
    tier = RAW if step < HOUR else ROLLUP_1H
    page_end = first + count * step
    # The tiers of each part of the page (`tiers_during`): a frame reads those of its own moment.
    parts = tiers_during(target, first, page_end)
    # Whether the system tier's salinity serves the unit: the read's one rule (farm.water.read.Context.salinity_serves;
    # review 5 of water-owner-keys, R5-1). Only a unit has a system tier.
    system_salinity = water_read.system_salinity_rule(_tier_unit(target), first)      # on each frame's day (R6-2)
    flat = [(part, code, rank, segment) for part, (since, until, tiered) in enumerate(parts) for code in REPLAY_INPUTS
            for rank, (conditions, _points) in enumerate(tiered)
            for segment in segments_for(conditions, code, (first if since is None else max(first, since)) - CARRY,
                                        page_end if until is None else min(page_end, until))]
    rows = replay_rows([segment for *_rest, segment in flat], first, step, count, tier)
    points = list({point.pk: point for _since, _until, tiered in parts for _conditions, found in tiered
                   for point in found}.values())
    manual = {code: WaterSeries(points, code, first - WINDOW, page_end) for code in REPLAY_INPUTS}
    # what its units say of the water, those of the frame's moment (round 2, R1); each frame's origin by its salinity
    said_at = calculation.waters_of(target, first)
    limits = {name: float(offer.value) for name, offer in calculation.chart_limits(calculation.fish_limits(target)).items()}
    found = Frames(target, start, end, step, tier, total, cursor, cursor + count if cursor + count < total else None)
    waters, own_probe = [], {}
    hidden = unshown.times(target, first, page_end)
    for slot in range(count):
        at = first + slot * step
        if any(since <= at < until for since, until in hidden):
            waters.append((at, {}, (), unshown.words(), None))
            continue
        part = next(index for index, (_since, until, _tiered) in enumerate(parts) if until is None or at < until)
        tiered, said = parts[part][2], said_at(at)
        inputs, missing = {}, []
        for code in REPLAY_INPUTS:
            # Owner rule A9 at the frame, by the live view's one function (farm.water.read.choose): the newest FRESH
            # value of the first tier that has one, a sensor's before a sample's at one time; a frame is drawn from fresh
            # values only (A9.3), so a stale one is missing, never shown.
            candidates = [[] for _tier in tiered]
            for index, (within, each, rank, segment) in enumerate(flat):
                if within != part or each != code or (index, slot) not in rows:
                    continue
                ts, value = rows[(index, slot)]
                if at - ts <= timedelta(seconds=segment.fresh_s) and withheld.floor(segment.channel_no, at, ts) == ts:
                    candidates[rank].append(Candidate(ts, FrameInput(
                        float(as_parameter(code, value)), segment.origin, (at - ts).total_seconds(), segment.channel_no,
                        segment.ph_scale)))
            for rank, (_conditions, tier_points) in enumerate(tiered):
                for point in tier_points:
                    sample = manual[code].latest(point.pk, at, WINDOW)
                    if sample is not None and is_fresh(parameters.get(code), sample.at, at):
                        candidates[rank].append(Candidate(sample.at, FrameInput(
                            float(sample.value), MANUAL, (at - sample.at).total_seconds())))
            if code == parameters.SALINITY and not system_salinity(at):
                candidates[1:] = [[] for _tier in candidates[1:]]      # a system's salinity that does not serve it
            picked = choose(candidates, at, lambda candidate: True)
            chosen = picked.input if picked is not None else None
            if chosen is None and code == parameters.SALINITY and said.assumed is not None:
                chosen = FrameInput(float(said.assumed), ASSUMED, 0.0)
            if chosen is not None:
                inputs[code] = chosen
            elif code in calculation.REQUIRED:
                missing.append(code)
            if code == CONDUCTIVITY_25:
                # the place's probe at the frame by owner rule A9: its own, else a serving system's, as the read takes
                # it (farm.water.read.Context.moment_probe; review 9, R9-6; review 10, R10-5)
                def newest_probe(tier):
                    return next((each.input for each in sorted(tier, key=lambda c: c.at, reverse=True)
                                 if each.input.origin != MANUAL), None)
                own_probe[slot] = water_read.by_a9(newest_probe(candidates[0]),
                                                   newest_probe(candidates[1]) if len(candidates) > 1 else None,
                                                   system_salinity(at))
        found_rule = water_read.conductivity_rule(said.assumed is not None, own_probe[slot].value
                                                  if own_probe.get(slot) is not None else None)
        if found_rule is not None:
            if found_rule[0] is None:
                inputs.pop(parameters.SALINITY, None)
                missing.append(parameters.SALINITY)
            else:
                inputs[parameters.SALINITY] = FrameInput(float(found_rule[0]), FROM_CONDUCTIVITY,
                                                         own_probe[slot].age_s)
                missing = [each for each in missing if each != parameters.SALINITY]
        analysis, impossible = None, ''
        if inputs.get(PH) is not None and inputs[PH].ph_scale:
            # A pH on another scale than NBS, put on it with the frame's own temperature and salinity, as the live
            # view does (farm/water/read.py Context.sensor_ph); where it cannot be, no diagram and the reason, never the
            # unconverted number.
            converted, impossible = _on_nbs(inputs[PH], inputs, said.scale)
            if converted is None:
                del inputs[PH]
            else:
                inputs[PH] = converted
        if not missing and not impossible:
            analysis, impossible = frame_analysis(
                {**{code: item.value for code, item in inputs.items()}, 'water_origin': water_read.origin_with(
                    found_rule[2] if found_rule is not None else '', said.origin)}, limits)
        waters.append((at, inputs, tuple(missing), impossible, analysis))
    analyses = [analysis for *_rest, analysis in waters]
    found.figures, indexes = page_figures(analyses)
    for (at, inputs, missing, impossible, analysis), index in zip(waters, indexes):
        point = None if analysis is None else FramePoint(analysis.dic, analysis.alkalinity_meq, analysis.water.ph,
                                                         analysis.co2_mg_l)
        found.frames.append(Frame(at, inputs, point, missing, impossible, index))
    return found


def _on_nbs(found, inputs, origin):
    """(FrameInput of the pH on the NBS scale, '') of a frame's pH from a channel on another scale (`found.ph_scale`),
    put on it with the frame's own temperature and salinity (`inputs`) by the one conversion (farm.water.read.ph_on_nbs);
    (None, why) where it cannot be: no temperature or salinity at the frame, water that takes no such pH, or water the
    core cannot work out (its own reason)."""
    temperature, salinity = inputs.get(parameters.TEMPERATURE), inputs.get(parameters.SALINITY)
    why = 'temperature' if temperature is None else 'salinity' if salinity is None else ''
    if why:
        return None, str(messages.unevaluated_ph(messages.ph_sensor_refused(why, found.ph_scale)))
    converted = ph_on_nbs(found.value, found.ph_scale, temperature.value, salinity.value, origin)
    if converted.value is None:
        return None, str(messages.unevaluated_ph(converted.said(found.ph_scale)))
    return replace(found, value=float(converted.value), as_measured=found.value), ''


def frame_analysis(values, limits):
    """(analysis, '') of a frame's water (`values` by calculator field, its water origin among them, `limits` the fish's by
    field, floats), as a unit's chart works it out; (None, why) when the core cannot work it out or its pH and alkalinity
    cannot go together. That is asked first, and what it lets through the core never refuses (sensors/tests/
    test_impossible.py): a refusal after it is a fault of ours, which fails the page and is seen, never one more reason."""
    impossible = deffeyes.why_impossible(values[parameters.TEMPERATURE], values[parameters.SALINITY],
                                         values[parameters.PH], values['alkalinity_mg_l'], **calculation.ions_of(values))
    if impossible:
        return None, impossible
    made = calculation.inputs_from({**values, **limits})
    return deffeyes.analyse(made['water'], made['limits'], made['target'], made['pressure']), ''


def page_figures(analyses):
    """([figure], [index or None]) of a page's analyses (None: no diagram): the whole diagram of each, in one box that
    holds every point of the page (its largest DIC and alkalinity, worked out once), worked out once for each different
    diagram. The diagram reads the water's alkalinity only through its equilibria (formula 3: its ionic strength), and
    never its pH or its oxygen, only where its point sits (sensors/tests/test_page_share.py proves it on random waters),
    so frames equal but for those, with the same equilibria, share one figure, its point left out (None): every frame
    carries its own point in its columns."""
    points = [(analysis.dic, analysis.alkalinity_meq) for analysis in analyses if analysis is not None]
    # The box reads only the largest DIC and the largest alkalinity of the points it holds (deffeyes.box_of), so the
    # page's extent is that one point, worked out once (every point on every figure was O(N^2)).
    extent = [(max(dic for dic, _alkalinity in points), max(alkalinity for _dic, alkalinity in points))] if points else []
    figures, shared, indexes = [], {}, []
    for analysis in analyses:
        index = None
        if analysis is not None:
            key = (replace(analysis.water, ph=0.0, alkalinity_mg_l=0.0, oxygen_mg_l=None), analysis.limits,
                   analysis.target, analysis.equilibria)
            index = shared.get(key)
            if index is None:
                index = shared[key] = len(figures)
                figures.append({**deffeyes.figure(analysis, deffeyes.geometry(analysis, extent=extent)), 'point': None})
        indexes.append(index)
    return figures, indexes


# The ingest beats every 10 s: a connection whose last heartbeat is older than this is down, whatever that heartbeat said.
INGEST_DEAD_AFTER = timedelta(seconds=90)
# Why the ingest does not work, the worst first (`ingest_state`; '' when it does).
NO_CONNECTION, NEVER, DOWN, CUT = 'no_connection', 'never', 'down', 'cut'


@dataclass(frozen=True)
class IngestState:
    reason: str             # of the whole ingest: '' while every active connection works, else one of the reasons above
    reasons: dict           # {connection id: its own reason ('' , NEVER, DOWN or CUT)} of the active connections
    rows: dict              # {connection id: its IngestStatus} of those that have one

    def of(self, connection_id):
        return self.reasons.get(connection_id)

    @property
    def cut(self):
        """The active connections whose heartbeat is fresh and says they are not connected to their broker."""
        return {pk for pk, reason in self.reasons.items() if reason == CUT}


def ingest_state(now):
    """THE answer to "is the ingest working": the overview's tile, Sensors › Connections and the alarm worker's dead man
    read it here. Each active connection's own heartbeat decides: NEVER (none yet), DOWN (older than INGEST_DEAD_AFTER,
    or stamped ahead of the clock: core.elapsed.since), CUT (fresh, but not connected to its broker: nothing it listens
    to comes in; the cross-check of 2026-12-27, XCK-4), '' (it works). The whole: NO_CONNECTION (nothing to ingest),
    NEVER while none was ever heard, else the worst of them. Since when a connection is cut is stored nowhere."""
    from .models import Connection, IngestStatus
    active = list(Connection.objects.filter(is_active=True).values_list('pk', flat=True))
    rows = IngestStatus.objects.in_bulk(active)

    def reason(row):
        if row is None:
            return NEVER
        if elapsed.since(row.heartbeat_at, now) > INGEST_DEAD_AFTER:
            return DOWN
        return '' if row.connected else CUT
    reasons = {pk: reason(rows.get(pk)) for pk in active}
    found = set(reasons.values())
    if not active:
        whole = NO_CONNECTION
    elif found == {NEVER}:
        whole = NEVER
    else:
        whole = DOWN if found & {NEVER, DOWN} else CUT if CUT in found else ''
    return IngestState(whole, reasons, rows)
