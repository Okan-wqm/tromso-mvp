"""The water a batch lived in, day by day, and what it adds up to in degree-days: the one definition and the one
accrual for every reader, the medicine withdrawal (farm/health/withdrawal.py) and the purging fast before a harvest
(farm/handling/fasting.py). Ending a withdrawal too early is the dangerous direction: every rule below takes the safe
side (the coordinator's decisions of 2026-11-26 on the architecture audit's H-2 and M-3 and on the independent review
of the first round, REVIEW-1: never an earlier end without a question).

- **Where a unit's water is read**: owner rule A9's tiers, from the one resolver (farm/water/read.py `tiers`): the
  unit's OWN places (its own-water points: middle, depth, outlets, drain; never the inlet), and only when the day has
  nothing there, its SYSTEM's (the loop point, or the system's own sensors when it has no loop point).
- **A day's temperature** at a unit, per farm-local day on the clock of the place it is read at, is **the lowest of
  everything measured in the first tier that has a measurement that day**, probe days and water samples together:
  - **a probe day** is a CLOSED day of a temperature probe (farm.models.ProbeDay, a stored fact written when the day
    is over by farm/water/services.py and changed only through the withdrawal guard; never the live readings): the
    time-weighted mean of the day's good readings, counted when at least `sensor_day_hours` (20) of the day's hours
    hold a good reading and as many hours are covered, a reading standing for the water until the channel's next
    stored row and at most `sensor_hold_seconds` (an hour), the channel has a range set and the mean lies inside the
    parameter's plausible range. Today is never a probe day: it is not over;
  - **the water samples**: the mean of the day's live samples at a point.
- **The system is the one the unit was in that day** (`tiers_over`, farm/loops.py; FAC-1): moving a unit changes no day
  before the move, whatever the new system's water is and was. On the day of a move both count, the lowest of the two;
  where one of them (or the time in none) had nothing measured, that part of the day counts as a day with nothing
  measured does, never as the other's. A point made inactive counts for the days before it was (FAC-V2).
  A probe day and the samples of the same tier that differ by more than `probe_sample_tolerance_c` are said (the
  lower counts all the same).
- **A day a probe is still expected for** (its place had a probe day row on the last day the daily job closed, and
  this day is after it) is NOT CLOSED YET: it is projected, never assumed and never read from the samples alone, and
  a sum that needs such a day is "about" and cannot free fish (farm/health/withdrawal.py).
- **A past day with nothing measured** counts at **the species' assumed water temperature**
  (`Species.withdrawal_temperature_c`, Setup › Reference data › Species), **but never above the cap**: the coldest
  daily mean measured in the `assumption_cap_days` (7) days before the gap of unmeasured days began (the cap does not
  run out inside a gap: it lifts only when a measurement says so), and not above the first day measured after the
  gap when there is one, in the same water: once the unit was moved to another system with the fish in it, what is measured
  there says nothing of the days before (so a move holds no fish a past day had freed). The days after a move are capped by the
  water the unit left and by the coldest of the last days measured in the system it came into, before it came too
  (`system_cap`): a colder loop nobody measured since never counts as warm as the one before it. The gap is followed back
  however long before the walk it began, within CAP_HORIZON_DAYS of the walk's first day (a bound of the walk, never of
  today: REVIEW-2, N-1; nothing within it, nothing caps, and the text says so); a projection at the assumed temperature is
  capped the same way (N-9). **0 °C when the species has no assumed temperature.**
- A batch in several units that day takes the lowest unit's (a unit not closed yet makes the batch's day not closed).
  **A unit with nothing measured that day is one of them**: it counts as a day with nothing measured does, at the
  assumed temperature under the batch's cap and under its own (its own water, before the gap of ITS days without a
  measurement and on the first day after it), or at 0 °C; a unit is never left out because nobody measured it.
- **A daily mean of 0 °C or below adds nothing**: degree-days never go down.
- **A projection** is the mean of what the batch's last PROJECTION_DAYS (7) measured days within LOOKBACK_DAYS (30) of
  today counted; with none measured, the species' assumed temperature; with neither, nothing (`unknown`). A projection
  of 0 °C or below adds nothing a day, so a sum still to reach is never reached (`unreachable`).
- **Every sum says its sources**: how many days came from the sensors, the samples, an assumption (capped or not, or
  0 °C), how many are not closed yet and how many are projected (`Accrual.days`, `accrual_text`).

The three numbers in backticks are the platform owner's settings (core.platform.degree_day_rules), changed only
through the withdrawal guard. `BatchWater` reads everything it needs for a set of batches at once (their presence in
the units, the units, their species, the samples, the closed probe days): its questions never query per batch, and no
page reads the sensors' readings. `BatchWater.walk` is the one accrual: forward from a day (the withdrawal, the fast's
degree-days, the day a purge is complete) or backward (when a fast must start)."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from functools import partial
from itertools import pairwise

from django.db.models import Max, Q
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import platform
from farm.models import Batch, ClosingCatchUp, ProbeDay, ProbeDayClosing, Tank, WaterMeasurement
from farm.models.site import zone_of
from farm.models.water_point import local_time, site_of
from farm.stock.dates import end_of, shown_date, start_of
from farm.stock.read import Presence

from . import parameters, sources
from .read import SYSTEM, UNIT, Series, tiers_over

DAY = timedelta(days=1)
TEMPERATURE = parameters.TEMPERATURE
ZERO = Decimal(0)
PROJECTION_DAYS = 7     # the days with a temperature a projection takes the mean of
LOOKBACK_DAYS = 30      # how far back from today a projection looks for measured days
# A probe is still expected at a place that had a closed row on one of this many last closed days of its clock: a day it
# was silent (dead for a day, a cleaning flagged as maintenance) does not let the next day count from the samples before
# the job closes it (REVIEW-2, N-2), and a probe removed for good stops being expected this many days after its last row,
# so it never holds fish for ever (only days after the clock's last closing are ever not closed). A week: the cap's.
EXPECTED_DAYS = 7
# How far before the first day of a walk the gap of unmeasured days it begins in is followed back for its cap: a year.
# A gap may begin long before the walk (one sample, then weeks without one), and the cap is the coldest of the days
# before the GAP began; a bound is needed for the read, and it is the walk's, never today's, so the cap of a day
# never changes as the days go by. Beyond it nothing caps the assumed temperature, as before the cap existed, and the
# text says so.
CAP_HORIZON_DAYS = 365

# Where a day's temperature came from (Accrual.days counts them). UNCLOSED: a past day a probe is still expected for;
# PENDING: today or a day to come, not measured.
SENSOR, SAMPLES, ASSUMED, CAPPED, NOTHING, PROJECTED, UNCLOSED, PENDING = (
    'sensor', 'samples', 'assumed', 'capped', 'zero', 'projected', 'unclosed', 'pending')
MISSING = (ASSUMED, CAPPED, NOTHING)


@dataclass(frozen=True)
class Measured:
    """A measured daily mean and its source (SENSOR or SAMPLES); `differs`: by how much the probe day and the samples
    of its tier disagreed, when it is more than the tolerance (None otherwise)."""
    value: Decimal
    source: str
    differs: Decimal | None = None
    partly: bool = False              # of the unit's day in two systems (it was moved), one of them had nothing measured


NOT_CLOSED = object()        # what a day a probe is still expected for answers instead of a Measured


def zone_key(site):
    """The clock a place's probe days are closed on: its site's time zone, by name (ProbeDayClosing.timezone)."""
    return zone_of(site).key


class Temperatures:
    """The daily mean water temperature of units from `first` to `last`, read once: the samples of their points in one
    query, the closed probe days of their places in one, the newest closing of each clock in one. A day outside the
    range was not read: asking for it is an error, never "not measured". `extend` reads further back, when a gap of
    unmeasured days reaches back before `first` (`last_measured` finds how far, in two indexed queries)."""

    def __init__(self, units, first, last, tolerance=None):
        units = list(units)
        self.units, self.first, self.last = units, first, last
        # (the platform's setting when the caller has not read the rules already)
        self.tolerance = platform.degree_day_rules()[3] if tolerance is None else tolerance
        # Where each unit's water was read over time, since always: a gap is followed back before `first` (`extend`).
        self.timelines = tiers_over(units, nested=False)
        self.by_id = {unit.pk: unit for unit in units}
        everywhere = [tier for found in self.timelines.values() for tier in found.everywhere]
        self.points = {point.pk: point for tier in everywhere for point in tier.points}
        self.stays = {unit.pk: self._stays_of(unit) for unit in units}     # {unit id: {place: [(first day, last day)]}}
        self.moves = {unit.pk: self._moves_of(unit) for unit in units}     # {unit id: [the days it was moved]}
        # The sensors' places: each target with the clock its days are closed on (a point's site; a system's).
        self.clocks = {}
        for tier in everywhere:
            for point in tier.points:
                self.clocks[(sources.POINT, point.pk)] = zone_key(site_of(point))
            for target, _origin in tier.targets:
                if target not in self.clocks:              # a system's own sensors
                    self.clocks[target] = zone_key(tier.owner.site)
        # by the place, then the day (`_read`): years of days, asked a place at a time
        self.samples, self.probes, self.rowed, self.closed = defaultdict(dict), defaultdict(dict), defaultdict(set), {}
        self._empty = []                     # [(low, high)]: sorted, disjoint: days found empty (`last_measured`)
        self._newest = None                  # (low, high, {place: its newest day from low to before high})
        last_closed = {}
        if self.clocks and first <= last:
            last_closed = dict(ProbeDayClosing.objects.values('timezone').annotate(last=Max('day'))
                               .values_list('timezone', 'last'))
            self.closed = {target: last_closed[clock] for target, clock in self.clocks.items()
                           if clock in last_closed}
        self._read(first, last, set(last_closed.values()))

    def _stays_of(self, unit):
        """{place: [(first day, last day)]}: the days each place of the unit's water counted for it, on its clock."""
        found, zone = defaultdict(list), zone_of(unit.production_department.site)
        for each in self.timelines[unit.pk].spans:
            days = (each.since.astimezone(zone).date() if each.since is not None else date.min,
                    each.until.astimezone(zone).date() if each.until is not None else date.max)
            for tier in each.tiers:
                for place in _places_of(tier):
                    found[place].append(days)
        return found

    def _moves_of(self, unit):
        """[day]: the days the unit was put into another system or taken out of one, on its clock, oldest first."""
        zone, spans = zone_of(unit.production_department.site), self.timelines[unit.pk].spans
        return [after.since.astimezone(zone).date() for before, after in pairwise(spans)
                if _system_tier(before) != _system_tier(after)]

    def moved_after(self, unit_id, day):
        """The first day after `day` the unit was moved to another system on, or None."""
        return next((each for each in self.moves.get(unit_id, ()) if each > day), None)

    def moved_into(self, unit_id, day):
        """[Tier] of the systems the unit was in on `day`, when it was moved on that day or before: what was measured in
        them before it came is not among its own days (`BatchWater.system_cap`). None for a unit that was not."""
        if not any(each <= day for each in self.moves.get(unit_id, ())):
            return []
        unit = self.by_id[unit_id]
        spans = self.timelines[unit_id].between(start_of(day, unit), end_of(day, unit))
        return [tier for tier in dict.fromkeys(map(_system_tier, spans)) if tier is not None]

    def _read(self, first, last, closings=()):
        """Reads the samples and the closed probe days of `first` to `last` (and of the EXPECTED_DAYS last closed days
        of `closings`, what says whether a probe is still expected): `samples` {point id: {day: mean}}, `probes` {target:
        {day: the lowest mean that counts}}, `rowed` {target: {the days with any live row}}."""
        if first > last:
            return
        if self.points:
            series = Series(self.points.values(), TEMPERATURE, *span(self.units, first, last))
            for point_id, point in self.points.items():
                values, zone = defaultdict(list), zone_of(site_of(point))
                for moment, value in zip(series.moments[point_id], series.values[point_id]):
                    values[moment.astimezone(zone).date()].append(value)
                self.samples[point_id].update({day: sum(found, ZERO) / len(found) for day, found in values.items()
                                               if first <= day <= last})
        if not self.clocks:
            return
        days = Q(day__gte=first, day__lte=last)
        for closed in closings:                       # and the last closed days a probe is expected after
            days |= Q(day__gt=closed - EXPECTED_DAYS * DAY, day__lte=closed)
        of_place = {}                                 # a point's or a system's id: its days in `rowed` and in `probes`
        for point_id, system_id, day, mean, counts in _probe_days(self.clocks).filter(days).order_by().values_list(
                'point_id', 'system_id', 'day', 'mean_c', 'counts'):
            place = point_id or system_id
            if place not in of_place:
                target = (sources.POINT, point_id) if point_id else (sources.SYSTEM, system_id)
                of_place[place] = self.rowed[target], self.probes[target]
            rowed, lowest = of_place[place]
            # Every row of a place and day counts with every other (two channels at a place: the lowest, whatever the
            # order of the rows); a row of a last closed day outside the range only says a probe is expected there, and
            # its mean is read when a read of its day comes (REVIEW-3, R3-1).
            rowed.add(day)
            if counts and first <= day <= last:
                lowest[day] = min(mean, lowest.get(day, mean))

    def last_measured_in(self, unit_id, floor, before):
        """`last_measured` of one unit's own places and its system's: the newest day of every place is asked at once and
        kept, so a page of batches in many units without a measurement asks no more than one of them. What is kept
        answers a later question as long as it covers it: from its lowest day, and for a place whose newest day lies
        before `before` (an older one may be behind a newer). A place counts on the unit's days there alone
        (`_stays_of`): the day answered is no later than the last of them, where the caller looks again."""
        return self._last_measured(self.stays.get(unit_id, {}), floor, before)

    def last_measured_of(self, tier, floor, before):
        """`last_measured` of one system's Tier, on any day, whichever units were in it then."""
        return self._last_measured(dict.fromkeys(_places_of(tier), [(date.min, date.max)]), floor, before)

    def _last_measured(self, stays, floor, before):
        """The latest day from `floor` to the day before `before` measured at one of the places of `stays` ({place: [(first
        day, last day)]}) on its days there (`last_measured_in`)."""
        places = list(stays)
        if self._newest is None or not self._covers(places, floor, before):
            self._newest = floor, before, self._newest_of_places(floor, before)
        newest = self._newest[2]
        return max((min(newest[place], last) for place, days in stays.items() if place in newest for first, last in days
                    if first <= newest[place] and min(newest[place], last) >= floor), default=None)

    def _covers(self, places, floor, before):
        low, high, newest = self._newest
        return low <= floor and before <= high and all(newest[place] < before for place in places if place in newest)

    def last_measured(self, floor, before):
        """The latest day from `floor` to the day before `before` on which one of the units' places has a sample or a
        probe day that counts, each place's day on its own clock; None when none has (two indexed queries). A place's
        day, not yet the batch's: the batch may not have been in that unit then, and the caller looks again from there.
        The days found empty are remembered for the read (`_empty`: intervals of days, disjoint), and a search asks
        only the parts of its days not yet proven empty, the latest first, until one has a day (two queries a part):
        the same days again, for another batch or another course, ask nothing, and a search from a lower floor asks
        only the days below. What the memory holds was asked of the same places, so it never changes an answer
        (REVIEW-3, R3-2; REVIEW-4, R4-1)."""
        for low, high in self._unproven(floor, before):
            found = self._latest(low, high)
            if found is not None:
                return found
            self._proven_empty(low, high)
        return None

    def _unproven(self, floor, before):
        """[(low, high)]: the parts of the days from `floor` to the day before `before` that no search found empty yet,
        the latest first."""
        parts, top = [], before
        for low, high in reversed(self._empty):         # sorted, disjoint
            if top <= floor:
                break
            if low >= top:
                continue
            if high < top:
                parts.append((max(high, floor), top))
            top = low
        if top > floor:
            parts.append((floor, top))
        return [(low, high) for low, high in parts if low < high]

    def _proven_empty(self, low, high):
        """Remembers that nothing was measured at the places from `low` to the day before `high`."""
        merged = []
        for first, last in sorted([*self._empty, (low, high)]):
            if merged and first <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], last))
            else:
                merged.append((first, last))
        self._empty = merged

    def _latest(self, floor, before):
        """The latest day from `floor` to the day before `before` measured at one of the places, or None."""
        return max(self._newest_of_places(floor, before).values(), default=None)

    def _newest_of_places(self, floor, before):
        """`newest_of` the units' places."""
        return newest_of(self.points, self.clocks, floor, before)

    def extend(self, first):
        """Reads the days from `first` up to the first day read, when it is earlier."""
        if first < self.first:
            self._read(first, self.first - DAY)
            self.first = first

    def _expected(self, target, day):
        """Whether a probe day is still expected at `target` for `day`: the day is after the last one its clock was
        closed for, the place had a probe day row on one of the EXPECTED_DAYS last closed days, and has none for the
        day itself (a backfilled or corrected one counts as it stands)."""
        closed = self.closed.get(target)
        if closed is None or day <= closed:
            return False
        rowed = self.rowed.get(target, ())
        return day not in rowed and any(closed - back * DAY in rowed for back in range(EXPECTED_DAYS))

    def of(self, unit_id, day):
        """The unit's day: a Measured (the lowest of the probe days and the samples of the first tier that has any:
        its own places, else its system's), NOT_CLOSED when a probe of that tier is still expected for the day, or
        None when nothing was measured. On a day its places changed (it was moved, a point replaced) the own places of
        the whole day count together, and with nothing there the systems it was in, each asked (`_systems_day`).
        LookupError for a day that was not read."""
        return self._day(unit_id, day)

    def as_left(self, unit_id, day):
        """What the day of a move says of the days before it: the unit's own places, else the system it was in as the day
        began, never the one it was moved into. As `of`."""
        return self._day(unit_id, day, slice(1))

    def of_system(self, tier, day):
        """What was measured on `day` in one system's Tier, whichever units were in it: as `of`."""
        self._was_read(day)
        return self._measured(tier.points, [target for target, _origin in tier.targets], day)

    def _was_read(self, day):
        if not self.first <= day <= self.last:
            raise LookupError(f'The water of {day:%Y-%m-%d} was not read ({self.first:%Y-%m-%d} to '
                              f'{self.last:%Y-%m-%d}): an unread day is not an unmeasured one.')

    def _day(self, unit_id, day, systems=slice(None)):
        self._was_read(day)
        timeline = self.timelines.get(unit_id)
        if timeline is None:
            return None
        spans = timeline.spans
        if len(spans) > 1:
            unit = self.by_id[unit_id]
            spans = timeline.between(start_of(day, unit), end_of(day, unit))
        own = [tier for each in spans for tier in each.tiers if tier.via == UNIT]
        found = self._measured(dict.fromkeys(point for tier in own for point in tier.points),
                               dict.fromkeys(target for tier in own for target, _origin in tier.targets), day)
        return found if found is not None else self._systems_day(spans[systems], day)

    def _systems_day(self, spans, day):
        """The day of a unit in the systems of `spans`, those it was in that day: one, as it is; two (the day it was
        moved), NOT_CLOSED when either is not closed, else the lowest measured of the two, saying when one of them, or
        the time it was in none, had nothing measured (`partly`: BatchWater.day counts that part as such a day)."""
        systems = dict.fromkeys(map(_system_tier, spans))
        found = [None if tier is None else self.of_system(tier, day) for tier in systems]
        if any(each is NOT_CLOSED for each in found):
            return NOT_CLOSED
        measured = [each for each in found if each is not None]
        lowest = min(measured, key=lambda each: each.value, default=None)
        return lowest if len(measured) in (0, len(found)) else replace(lowest, partly=True)

    def _measured(self, points, targets, day):
        """What was measured on `day` at one tier's points and sensors: a Measured, NOT_CLOSED or None (`of`)."""
        if any(self._expected(target, day) for target in targets):
            return NOT_CLOSED
        probes = [days[day] for days in (self.probes.get(target, {}) for target in targets) if day in days]
        samples = [days[day] for days in (self.samples.get(point.pk, {}) for point in points) if day in days]
        if probes and samples:
            probe, sample = min(probes), min(samples)
            differs = abs(probe - sample) if abs(probe - sample) > self.tolerance else None
            return Measured(min(probe, sample), SENSOR if probe <= sample else SAMPLES, differs)
        if probes:
            return Measured(min(probes), SENSOR)
        if samples:
            return Measured(min(samples), SAMPLES)
        return None


def _probe_days(places):
    """The live probe days of these places ((kind, id) pairs, as `_places_of` names them)."""
    point_ids = [pk for kind, pk in places if kind == sources.POINT]
    system_ids = [pk for kind, pk in places if kind == sources.SYSTEM]
    return (ProbeDay.objects.filter(voided_at__isnull=True)
            .filter(Q(point_id__in=point_ids) | Q(system_id__in=system_ids)))


def newest_of(points, places, floor, before):
    """{place: the latest day from `floor` (None: ever) to the day before `before` measured there}, of the `places` ((kind,
    id) pairs) that have one (two queries: the samples of `points`, {id: point}, each point's days on its own clock; the
    probe days that count)."""
    found = {}
    if points:
        by_clock = defaultdict(list)
        for point in points.values():
            by_clock[zone_of(site_of(point))].append(point.pk)
        condition = Q()
        for zone, point_ids in by_clock.items():
            of_clock = Q(point__in=point_ids, measured_at__lt=datetime.combine(before, time.min, tzinfo=zone))
            if floor is not None:
                of_clock &= Q(measured_at__gte=datetime.combine(floor, time.min, tzinfo=zone))
            condition |= of_clock
        for point_id, moment in (WaterMeasurement.objects.filter(condition, temperature_c__isnull=False)
                                 .values('point_id').annotate(newest=Max('measured_at'))
                                 .values_list('point_id', 'newest').order_by('point_id')):
            found[(sources.POINT, point_id)] = local_time(moment, points[point_id]).date()
    if places:
        days = Q(day__lt=before) if floor is None else Q(day__gte=floor, day__lt=before)
        for point_id, system_id, day in (_probe_days(places).filter(days, counts=True)
                                         .values('point_id', 'system_id').annotate(newest=Max('day'))
                                         .values_list('point_id', 'system_id', 'newest')
                                         .order_by('point_id', 'system_id')):
            place = (sources.POINT, point_id) if point_id else (sources.SYSTEM, system_id)
            found[place] = max(day, found.get(place, day))
    return found


def unmeasured_since(units, day):
    """{unit id: the first day of the days nobody measured in it before `day`; None: nobody ever had}. Such days count no
    more than what is measured after them (`BatchWater.unit_cap`), so they are the days before its own that a temperature
    of `day` counts for in the unit, whichever of its places it is measured at: a new point in a tank another point has
    measured for years reaches back to that one's last day, not to the tank's first. Each place counts on the days it was
    the unit's water, as it stood then (`Temperatures.stays`). Looked for in the last month first: of a unit measured every
    week the years before are not read."""
    units = list(units)
    water = Temperatures(units, day, day - DAY)              # where the water of each was read; no day of it is
    since = dict.fromkeys(water.stays)
    for floor in (day - LOOKBACK_DAYS * DAY, None):
        asked = defaultdict(list)                            # {the day asked up to: [(unit id, place, first day there)]}
        for unit_id in (pk for pk, found in since.items() if found is None):
            for place, stays in water.stays[unit_id].items():
                for first, last in stays:
                    before = day if last >= day else last + DAY
                    if first < before:
                        asked[before].append((unit_id, place, first))
        for before, wanted in asked.items():
            places = {place for _unit_id, place, _first in wanted}
            newest = newest_of({pk: point for pk, point in water.points.items() if (sources.POINT, pk) in places}, places,
                               floor, before)
            for unit_id, place, first in wanted:
                if place in newest and newest[place] >= first:
                    since[unit_id] = max(newest[place] + DAY, since[unit_id] or date.min)
    return since


def _system_tier(span):
    """The system's Tier of a Span; None while the unit was in none."""
    return next((tier for tier in span.tiers if tier.via == SYSTEM), None)


def _places_of(tier):
    """The places of a Tier, as the probe days and the samples of a Temperatures name them: its points, and its sensors'."""
    return dict.fromkeys([*((sources.POINT, point.pk) for point in tier.points),
                          *(target for target, _origin in tier.targets)])


def span(units, first, last):
    """(start, end): the moments a Temperatures of these units reads its samples between, from the first moment of
    `first` to the last of `last`, the earliest and the latest on the clocks of the units' sites; None without units.
    A sample counts on the day of its point's clock, so a point on a site of another clock (a system's loop point) can
    have samples of `first` before the start: what is read depends on the units' clocks (`BatchWater.of_each`)."""
    units = list(units)
    if not units:
        return None
    return min(start_of(first, unit) for unit in units), max(end_of(last, unit) for unit in units)


@dataclass(frozen=True)
class Counted:
    """What one day counts for: its temperature and where it came from (`how`). `value` is None for a day that is not
    closed, not over or still to come: the walk projects it. `differs`: a probe day and the samples disagreed."""
    value: Decimal | None
    how: str
    differs: Decimal | None = None
    partly: bool = False              # nothing was measured in the unit it is counted for, and something in another
    uncapped: bool = False            # an assumed day with nothing measured within CAP_HORIZON_DAYS to cap it


@dataclass
class Accrual:
    """The degree-days of a walk over days (`BatchWater.walk`): `total` (projected days too) and `counted` (the days
    not projected), how many days came from each source (`days`: SENSOR, SAMPLES, ASSUMED, CAPPED, NOTHING, UNCLOSED,
    PROJECTED), the species' `assumed` temperature, the projection's temperature and whether it was the assumed one,
    `reached` (the day the sum reached what was asked), `last` (the last day walked), `unknown` (a day had nothing to
    be projected at), `unreachable` (the projection is 0 °C or below: what is still asked is never reached), the days a
    probe and the samples disagreed on (`differed`), and the settings it was counted with."""
    total: Decimal = ZERO
    counted: Decimal = ZERO
    days: Counter = field(default_factory=Counter)
    assumed: Decimal | None = None
    projected_at: Decimal | None = None
    projected_at_assumed: bool = False
    reached: date | None = None
    last: date | None = None
    unknown: bool = False
    unreachable: bool = False
    differed: list = field(default_factory=list)
    values: dict = field(default_factory=dict)      # {day: what it added}, of the days counted (not projected)
    uncapped: int = 0                 # assumed days nothing within CAP_HORIZON_DAYS caps
    partly: int = 0                   # days counted for a unit without a measurement while another unit had one
    hows: dict = field(default_factory=dict)        # {day: where it came from}, of the days counted
    horizon: date | None = None       # the walk's floor: how far back a gap's cap was looked for
    cap_days: int = 0
    tolerance: Decimal = ZERO

    @property
    def missing(self):
        """Past days counted without a measurement: at the assumed temperature, capped or not, or as 0 °C."""
        return sum(self.days[how] for how in MISSING)

    @property
    def projected(self):
        """The days counted at a projection: those not over or still to come, and those not closed yet."""
        return self.days[PROJECTED] + self.days[UNCLOSED]

    @property
    def unclosed(self):
        """The past days a probe is still expected for: while there are any, the sum cannot free fish."""
        return self.days[UNCLOSED]


class BatchWater:
    """The water of a set of batches on the farm's `today`, with the temperatures read from `first` (None: from the
    first day any of the batches was on the farm) and the cap's days earlier (a gap of unmeasured days is traced back
    so far for its cap), and at least the LOOKBACK_DAYS before today (a projection's days). `presence`
    (farm.stock.read.Presence of the batches) can be handed in by a caller that has it already; `read_from`: the exact
    first day to read (`of_each`)."""

    def __init__(self, batch_ids, today, first=None, presence=None, read_from=None):
        self.batch_ids, self.today = set(batch_ids), today
        self.presence = presence if presence is not None else Presence.of_batches(self.batch_ids)
        unit_ids = {unit_id for units in self.presence.units.values() for unit_id in units}
        self.units = Tank.all_objects.select_related('production_department__site').in_bulk(unit_ids)
        # The batches' species in one query: the assumed temperature of a day without a measured one.
        self.batches = Batch.all_objects.select_related('species').in_bulk(self.batch_ids)
        _hours, _hold, self.cap_days, self.tolerance = platform.degree_day_rules()
        if read_from is None:
            if first is None:
                first = min((self.began(batch_id) for batch_id in self.batch_ids), default=today)
            read_from = self.first_day(today, first, self.cap_days)
        self.temperatures = Temperatures(list(self.units.values()), read_from, today, self.tolerance)
        self._projections, self._days, self._caps = {}, {}, defaultdict(dict)

    @staticmethod
    def first_day(today, first, cap_days):
        """The first day the temperatures are read for: the cap's days before `first` (a walk from `first` caps a gap
        with the measured days no further back than that: `cap`), and at least LOOKBACK_DAYS back from today (a
        projection takes the last measured days within them)."""
        return min(first - cap_days * DAY, today - LOOKBACK_DAYS * DAY)

    @classmethod
    def of_each(cls, asked):
        """{(batch id, today, first): BatchWater} of every (batch id, today, first) asked (`first` None: from the
        batch's first day on the farm): one whose every answer about that batch is what `BatchWater({batch id}, today,
        first)` gives, the batch read alone, with the batches whose reads are the same read together (a page of fifty
        rows reads the water about once, not fifty times).

        Batches share one only when they share the day, the first day read and `span`, the moments their samples are
        read between on the clocks of the units each batch was ever in. Everything else a BatchWater holds is each
        batch's own: its presence, its species, the tiers of each unit, a point's daily means of samples, which are
        its samples between those moments of a day on its own clock, and a place's closed probe days, each on its own
        clock. A batch beside batches of other clocks would read a wider span, and a loop point on a site of a third
        clock could then count a sample on the first day read that the batch alone does not: a different mean, a
        different date (verification of wip/plans-perf, finding 2)."""
        asked = set(asked)
        if not asked:
            return {}
        presence = Presence.of_batches({batch_id for batch_id, _today, _first in asked})
        units = Tank.all_objects.select_related('production_department__site').in_bulk(
            {unit_id for unit_ids in presence.units.values() for unit_id in unit_ids})
        cap_days = platform.degree_day_rules()[2]
        keys = {}
        for batch_id, today, first in asked:
            first_day = cls.first_day(today, _began(presence, batch_id, today) if first is None else first, cap_days)
            read = span([units[unit_id] for unit_id in presence.units.get(batch_id, ())], first_day, today)
            keys[(batch_id, today, first)] = (today, first_day, read)
        groups = defaultdict(set)
        for (batch_id, _today, _first), key in keys.items():
            groups[key].add(batch_id)
        # One group holds every batch asked: the presence read above is the one it would read.
        waters = {key: cls(batch_ids, key[0], read_from=key[1], presence=presence if len(groups) == 1 else None)
                  for key, batch_ids in groups.items()}
        return {each: waters[key] for each, key in keys.items()}

    def began(self, batch_id):
        """The first day the batch had fish on the farm (today for a batch with no line)."""
        return _began(self.presence, batch_id, self.today)

    def assumed(self, batch_id):
        """The batch species' assumed water temperature; None when it has none."""
        return self.batches[batch_id].species.withdrawal_temperature_c

    def in_units(self, batch_id, day):
        """{unit id: its day}: what each unit the batch was in on `day` answers (Temperatures.of): a Measured,
        NOT_CLOSED, or None: nothing measured there. {} for a day still to come."""
        key = (batch_id, day)
        if key not in self._days:
            self._days[key] = {} if day > self.today else {
                unit_id: self.temperatures.of(unit_id, day) for unit_id in self.presence.units_of(batch_id, day)}
        return self._days[key]

    def measured(self, batch_id, day):
        """What was measured of the batch's day: the lowest Measured of its units', NOT_CLOSED when a unit's probe day
        is still expected (it may be the lowest), None when nothing was measured in any (or the day is still to come).
        What the day COUNTS for is `day`: a unit without a measurement may count lower than this."""
        found = self.in_units(batch_id, day).values()
        if any(each is NOT_CLOSED for each in found):
            return NOT_CLOSED
        return min((each for each in found if each is not None), key=lambda each: each.value, default=None)

    def _value(self, batch_id, day, floor):
        """The batch's measured mean of `day`, or None (not measured, not closed, or before `floor`: what a walk may not
        look back to). A day after `floor` that was not read is an error (Temperatures.of), never "not measured"."""
        if day < floor:
            return None
        found = self.measured(batch_id, day)
        return found.value if isinstance(found, Measured) else None

    def cap(self, batch_id, day, floor):
        """What caps the assumed temperature of `day` for the batch, a day without a measurement in at least one of its
        units: the coldest daily mean measured of the batch around the gap of days with nothing measured in any of
        them (`_cap`)."""
        def moved_after(each):
            """The first day after `each` a unit was moved on with the batch in it: of each unit every move is looked at, for
            its next one may have been before the fish came there, or after they left."""
            return min((move for unit_id in self.presence.units.get(batch_id, ())
                        for move in self.temperatures.moves.get(unit_id, ())
                        if move > each and self.presence.present(unit_id, batch_id, move)), default=None)

        def as_left(each):
            return _lowest(self.temperatures.as_left(unit_id, each)
                           for unit_id in self.presence.units_of(batch_id, each))
        return self._cap(('batch', batch_id, floor), day, floor, lambda each: self._value(batch_id, each, floor),
                         self.temperatures.last_measured, moved_after, as_left)

    def unit_cap(self, unit_id, day, floor):
        """What caps the assumed temperature of `day` in a unit nothing was measured in: the coldest daily mean of the
        unit's own water around the gap of ITS days without a measurement (`_cap`), whether the batch was in it then or
        not. So a unit measured once and never again keeps the cap of that measurement, whatever is measured in the
        batch's other units meanwhile."""
        def value(each):
            return _lowest([self.temperatures.of(unit_id, each)]) if each >= floor else None
        return self._cap(('unit', unit_id, floor), day, floor, value,
                         partial(self.temperatures.last_measured_in, unit_id),
                         partial(self.temperatures.moved_after, unit_id),
                         lambda each: _lowest([self.temperatures.as_left(unit_id, each)]))

    def system_cap(self, tier, day, floor):
        """What caps the assumed temperature of `day` for fish whose unit was moved into this system: the coldest daily mean
        measured in the system before the gap of ITS days without a measurement (`_cap`), before the unit came too, as a
        unit fish are moved into gives them its own (`unit_cap`). What is measured in it after the gap counts for the days
        the unit is in it (`unit_cap`), never once it has left."""
        def value(each):
            return _lowest([self.temperatures.of_system(tier, each)]) if each >= floor else None
        return self._cap(('system', tier, floor), day, floor, value, partial(self.temperatures.last_measured_of, tier))

    def _cap(self, whose, day, floor, value, last_measured, moved_after=lambda _day: None, as_left=None):
        """The cap of `day` in the series of days `value` answers (None: nothing measured): the coldest daily mean
        measured in the cap's days (calendar days) before the gap of unmeasured days it lies in began, and the first day
        measured after the gap, the lower of them; None when neither is there. The gap is followed back as far as it
        goes, however long before the walk it began (the water is read further back when it reaches the first day read:
        `last_measured`, `extend`), but no further than `floor`, CAP_HORIZON_DAYS before the walk's first day: a bound
        of the walk, never of today, so a cap never runs out as the days go by (REVIEW-2, N-1). Worked out once a gap:
        every day of it has the same cap (N-4). A `day` that is measured itself (another unit of the batch was) joins
        the gaps beside it for its own cap, which is kept for that day alone: they are two gaps, and it ends one. The gap
        ends on the day of a move to another system (`moved_after`), whose own measurement counts for it only as the water
        was left (`as_left`; without it nothing after the gap counts): what is measured after it is another water (FAC-1).
        What was measured before a move still caps the days after it: the safe side."""
        caps = self._caps[whose]
        if day not in caps:
            first = day
            while True:
                while first - DAY >= max(floor, self.temperatures.first) and value(first - DAY) is None:
                    first -= DAY
                if first - DAY < floor or first - DAY >= self.temperatures.first:
                    break                        # the horizon, or a measured day
                found = last_measured(floor, self.temperatures.first)
                if found is None:                # nothing measured within the horizon: the gap is as long as it
                    first = floor
                    break
                self.temperatures.extend(found - self.cap_days * DAY)
            last, moved = day, moved_after(day)
            while last + DAY <= self.today and last + DAY != moved and value(last + DAY) is None:
                last += DAY
            before = first - DAY
            if before >= floor:
                self.temperatures.extend(before - (self.cap_days - 1) * DAY)
            found = [value(before - back * DAY) for back in range(self.cap_days)]
            if as_left is not None and last + DAY <= self.today:
                found.append(as_left(last + DAY) if last + DAY == moved else value(last + DAY))
            cap = min((each for each in found if each is not None), default=None)
            gap, last = (first, last) if value(day) is None else (day, day)
            while gap <= last:
                if moved_after(gap) == moved:               # the days before an earlier move end at that one
                    caps[gap] = cap
                gap += DAY
        return caps[day]

    def day(self, batch_id, day, floor):
        """What `day` counts for the batch (the module's rules): the lowest of every unit it was in, one with nothing
        measured included; `floor`: how far back a gap's cap may look, a bound of the walk the day is counted in
        (`walk`), never of the days read or of today. Today counts as soon as something was measured of it, as the
        withdrawal has always done, and changes with the day's other measurements until it is over."""
        measured = self.measured(batch_id, day)
        if not isinstance(measured, Measured):
            if day >= self.today:
                return Counted(None, PENDING)
            if measured is NOT_CLOSED:
                return Counted(None, UNCLOSED)
        # a unit nothing was measured in, and one moved that day out of or into a system nothing was measured in
        unmeasured = [unit_id for unit_id, found in self.in_units(batch_id, day).items()
                      if found is None or (isinstance(found, Measured) and found.partly)]
        if measured is None:
            return self._assumed_day(batch_id, day, floor, unmeasured)
        counted = Counted(measured.value, measured.source, measured.differs)
        if not unmeasured:
            return counted
        assumed = self._assumed_day(batch_id, day, floor, unmeasured, measured)
        return replace(assumed, differs=counted.differs, partly=True) if assumed.value < counted.value else counted

    def _assumed_day(self, batch_id, day, floor, unit_ids, measured=None):
        """What the fish in `unit_ids`, the batch's units nothing was measured in on `day`, count at: the species'
        assumed temperature under the batch's cap, each of the units' own, that of a system one of them was moved into and
        what was `measured` in the others that day; 0 °C when the species has none."""
        assumed = self.assumed(batch_id)
        if assumed is None:
            return Counted(ZERO, NOTHING)
        caps = [self.cap(batch_id, day, floor), *(self.unit_cap(unit_id, day, floor) for unit_id in unit_ids),
                *(self.system_cap(tier, day, floor) for unit_id in unit_ids
                  for tier in self.temperatures.moved_into(unit_id, day)),
                measured.value if measured is not None else None]
        cap = min((each for each in caps if each is not None), default=None)
        if cap is not None and cap < assumed:
            return Counted(cap, CAPPED)
        return Counted(assumed, ASSUMED, uncapped=cap is None)

    def projection(self, batch_id, floor):
        """(the temperature a day is projected at, whether it is the species' assumed one): the mean of the batch's
        last PROJECTION_DAYS measured days within LOOKBACK_DAYS of today, each at what it counts for (`day`: a unit not
        measured that day may count lower than the measured one); with none measured the assumed temperature, capped as
        a past day of the gaps today lies in is, the batch's and its units' (REVIEW-2, N-9; `floor` as for `cap`);
        (None, False) with neither."""
        if (batch_id, floor) not in self._projections:
            found, day = [], self.today
            while day > self.today - LOOKBACK_DAYS * DAY and len(found) < PROJECTION_DAYS:
                if self._value(batch_id, day, self.temperatures.first) is not None:
                    found.append(self.day(batch_id, day, floor).value)
                day -= DAY
            if found:
                self._projections[(batch_id, floor)] = (sum(found, ZERO) / len(found), False)
            else:
                known = self.assumed(batch_id) is not None
                units = self.in_units(batch_id, self.today)
                at = self._assumed_day(batch_id, self.today, floor, units).value if known else None
                self._projections[(batch_id, floor)] = (at, known)
        return self._projections[(batch_id, floor)]

    def walk(self, batch_id, start, backward=False, needed=None, days=None):
        """THE accrual: the degree-days of the batch's days from `start`, forward (or `backward`), until the sum reaches
        `needed` (`reached` is that day) or after `days` days; at least one of them is given. A day counts at its
        temperature (the module's rules), 0 °C or below as 0; a day not closed, not over or still to come at the
        projection (with none, `unknown`, and the walk stops). Forward, every day from today's projected one on is
        projected too: the days still needed are worked out at once (`unreachable` when the projection adds nothing).
        The cap of a gap looks back no further than CAP_HORIZON_DAYS before the walk's first day (`cap`)."""
        if needed is None and days is None:
            raise ValueError('A walk needs a sum to reach or a number of days.')
        if backward and days is None:
            raise ValueError('A walk back needs its number of days: its first day bounds the cap (REVIEW-3, R3-6).')
        earliest = start if not backward else start - (max(days, 1) - 1) * DAY
        floor = min(earliest, start) - CAP_HORIZON_DAYS * DAY
        accrual = Accrual(assumed=self.assumed(batch_id), cap_days=self.cap_days, tolerance=self.tolerance,
                          horizon=floor)
        step, day, walked = (-DAY if backward else DAY), start, 0
        while (days is None or walked < days) and not (needed is not None and accrual.total >= needed):
            counted = self.day(batch_id, day, floor)
            if counted.value is None:
                mean, at_assumed = self.projection(batch_id, floor)
                if mean is None:
                    accrual.unknown = True
                    break
                accrual.projected_at, accrual.projected_at_assumed = mean, at_assumed
                value = max(mean, ZERO)
                if counted.how == PENDING and not backward and needed is not None:
                    self._project_rest(accrual, day, value, needed, None if days is None else days - walked)
                    break
                accrual.days[PROJECTED if counted.how == PENDING else UNCLOSED] += 1
            else:
                value = max(counted.value, ZERO)
                accrual.days[counted.how] += 1
                accrual.counted += value
                accrual.values[day] = value
                accrual.hows[day] = counted.how
                accrual.uncapped += counted.uncapped
                accrual.partly += counted.partly
                if counted.differs is not None:
                    accrual.differed.append(day)
            accrual.total += value
            accrual.last, walked = day, walked + 1
            if needed is not None and accrual.total >= needed:
                accrual.reached = day
            day += step
        return accrual

    @staticmethod
    def _project_rest(accrual, day, value, needed, left):
        """A forward walk's projected days from `day` (today or later) on, all at `value`, at once: as many as reach
        `needed`, at most `left` (None: no bound); none reach it at 0 °C (`unreachable`)."""
        if value <= 0:
            count, accrual.unreachable = left or 0, True
        else:
            count = int(((needed - accrual.total) / value).to_integral_value(rounding=ROUND_CEILING))
            count = count if left is None else min(count, left)
        if count:
            accrual.days[PROJECTED] += count
            accrual.total += count * value
            accrual.last = day + (count - 1) * DAY
            if accrual.total >= needed:
                accrual.reached = accrual.last

    def accrue(self, batch_id, first, last):
        """The degree-days of the days from `first` to `last` (both counted): a walk of those days."""
        return self.walk(batch_id, first, days=max((last - first).days + 1, 0))


def _lowest(days):
    """The lowest value Measured among the answers of units' days, None when one is not closed or none is measured."""
    days = list(days)
    if any(each is NOT_CLOSED for each in days):
        return None
    return min((each.value for each in days if each is not None), default=None)


def _began(presence, batch_id, today):
    """The first day a batch had fish in any unit (`today` for a batch with no line)."""
    return min((days[0] for (_unit, batch), (days, _counts) in presence.timelines.items() if batch == batch_id),
               default=today)


def _plain(value):
    """8.0 as the language writes it, one decimal."""
    return formats.number_format(value, 1)


def degree_days_text(value):
    """150 degree-days, 12.5 degree-days: a value as the pages say it (a decimal only when it has one)."""
    value = Decimal(value)
    count = formats.number_format(value, decimal_pos=0 if value == value.to_integral_value() else 1)
    return ngettext('%(count)s degree-day', '%(count)s degree-days', 1 if value == 1 else 2) % {'count': count}


def missing_sentence(count, assumed):
    """The sentence that says how many past days had no measured water temperature and were counted at the species'
    assumed temperature as it is, or as 0 °C with the way to set one."""
    params = {'count': count}
    if assumed is not None:
        params['temperature'] = _plain(assumed)
        return ngettext(
            '%(count)d day without a measured water temperature is counted at the assumed %(temperature)s °C '
            '(the species’ setting in Reference data).',
            '%(count)d days without a measured water temperature are counted at the assumed %(temperature)s °C '
            '(the species’ setting in Reference data).', count) % params
    return ngettext(
        '%(count)d day without a measured water temperature is counted as 0 °C: set the species’ assumed '
        'temperature in Reference data › Species.',
        '%(count)d days without a measured water temperature are counted as 0 °C: set the species’ assumed '
        'temperature in Reference data › Species.', count) % params


def capped_sentence(count, cap_days):
    """The sentence that says how many past days without a measurement were counted below the species' assumed
    temperature, at the coldest day measured around their gap."""
    return ngettext(
        '%(count)d day without a measured water temperature is counted below the species’ assumed temperature: at '
        'the coldest daily mean measured in the %(days)d days before the gap began, or the first day measured after '
        'it when that is colder.',
        '%(count)d days without a measured water temperature are counted below the species’ assumed temperature: at '
        'the coldest daily mean measured in the %(days)d days before their gap began, or the first day measured '
        'after it when that is colder.', count) % {'count': count, 'days': cap_days}


def projected_sentence(assumed):
    """The sentence that says a projection was made at the species' assumed temperature, nothing having been
    measured lately."""
    return _('Projected at the assumed %(temperature)s °C (the species’ setting in Reference data): no water '
             'temperature was measured in the last %(days)d days.') % {'temperature': _plain(assumed),
                                                                       'days': LOOKBACK_DAYS}


def accrual_text(accrual):
    """What every reader that adds degrees up says of them: how many days came from each source ("Days counted: 5 days
    measured by the sensors, 2 days from water samples, 1 day without a measurement, 1 sensor day not closed yet, 3
    days projected."), then how the days without a measurement were counted, and the days a probe and the samples
    disagreed on. '' for no accrual."""
    if accrual is None:
        return ''
    days = accrual.days
    parts = [text % {'count': count} for text, count in (
        (ngettext('%(count)d day measured by the sensors', '%(count)d days measured by the sensors', days[SENSOR]),
         days[SENSOR]),
        (ngettext('%(count)d day from water samples', '%(count)d days from water samples', days[SAMPLES]),
         days[SAMPLES]),
        (ngettext('%(count)d day without a measurement', '%(count)d days without a measurement', accrual.missing),
         accrual.missing),
        (ngettext('%(count)d sensor day not closed yet', '%(count)d sensor days not closed yet', days[UNCLOSED]),
         days[UNCLOSED]),
        (ngettext('%(count)d day projected', '%(count)d days projected', days[PROJECTED]), days[PROJECTED]),
    ) if count]
    sentences = [_('Days counted: %(parts)s.') % {'parts': ', '.join(parts)}] if parts else []
    if days[ASSUMED] or days[NOTHING]:
        sentences.append(missing_sentence(days[ASSUMED] + days[NOTHING], accrual.assumed))
    if days[CAPPED]:
        sentences.append(capped_sentence(days[CAPPED], accrual.cap_days))
    if accrual.partly:
        sentences.append(ngettext(
            'On %(count)d day not every unit of these fish was measured: the lowest counts, and that was a unit '
            'without a measurement. Record the water temperature in every unit they are in.',
            'On %(count)d days not every unit of these fish was measured: the lowest counts, and that was a unit '
            'without a measurement. Record the water temperature in every unit they are in.', accrual.partly)
            % {'count': accrual.partly})
    if accrual.uncapped:
        sentences.append(ngettext(
            'Nothing measured for these fish caps %(count)d day counted at the assumed temperature: nothing was '
            'measured for them from %(from)s, %(days)d days before the first day counted, to the start of its gap.',
            'Nothing measured for these fish caps %(count)d days counted at the assumed temperature: nothing was '
            'measured for them from %(from)s, %(days)d days before the first day counted, to the start of their '
            'gaps.', accrual.uncapped) % {'count': accrual.uncapped, 'from': shown_date(accrual.horizon),
                                          'days': CAP_HORIZON_DAYS}
        )
    if accrual.differed:
        count = len(accrual.differed)
        sentences.append(ngettext(
            'On %(count)d day (%(day)s) the probe’s daily mean and the water samples differed by more than '
            '%(tolerance)s °C: the lower was counted. Check the probe.',
            'On %(count)d days (the first %(day)s) the probe’s daily mean and the water samples differed by more than '
            '%(tolerance)s °C: the lower was counted. Check the probe.', count) % {
            'count': count, 'day': shown_date(min(accrual.differed)), 'tolerance': _plain(accrual.tolerance)})
    return ' '.join(sentences)


def probe_days_among(units):
    """The probe day rows (a queryset), voided ones too, of the places the degree-days of these units read (their tiers over
    time), each on the days the place counted for one of them."""
    condition = Q()
    units = list(units)
    timelines = tiers_over(units, nested=False)
    for unit in units:
        zone = zone_of(unit.production_department.site)
        for each in timelines[unit.pk].spans:
            targets = {target for tier in each.tiers for target, _origin in tier.targets}
            if not targets:
                continue
            days = Q()
            if each.since is not None:
                days &= Q(day__gte=each.since.astimezone(zone).date())
            if each.until is not None:
                days &= Q(day__lte=each.until.astimezone(zone).date())
            condition |= days & (Q(point_id__in=[pk for kind, pk in targets if kind == sources.POINT])
                                 | Q(system_id__in=[pk for kind, pk in targets if kind == sources.SYSTEM]))
    if not condition:
        return ProbeDay.objects.none()
    return ProbeDay.objects.filter(condition)


def probe_days_of(units):
    """`probe_days_among` these units, oldest first: what `manage.py probe_days list` shows."""
    return list(probe_days_among(units).select_related('point', 'system').order_by('day', 'id'))


def probe_day(pk):
    """The probe day row of that id, or None."""
    return ProbeDay.objects.filter(pk=pk).first()


@dataclass(frozen=True)
class CatchUp:
    """A catch-up of closed days under way on one clock (farm.ClosingCatchUp), as far as it is now: since when, the last of
    its days, and the last day closed on that clock (None: none yet)."""
    clock: str
    since: datetime
    through: date
    closed_through: date | None

    @property
    def left(self):
        """How many of its days are not closed yet; a clock with no closed day begins with one (services._pending)."""
        return 1 if self.closed_through is None else max((self.through - self.closed_through).days, 0)


def catch_ups():
    """[CatchUp] of the closing of the probe days (farm/water/services.py `catch_up_probe_days`) while one is under way, a
    clock each; [] otherwise. The withdrawals it holds meanwhile are not counted here: some may be in confidential work."""
    found = list(ClosingCatchUp.objects.order_by('timezone'))
    last = dict(ProbeDayClosing.objects.filter(timezone__in=[each.timezone for each in found]).order_by()
                .values('timezone').annotate(last=Max('day')).values_list('timezone', 'last')) if found else {}
    return [CatchUp(each.timezone, each.created_at, each.through, last.get(each.timezone)) for each in found]
