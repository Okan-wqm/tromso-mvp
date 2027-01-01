"""Which places wait for a water sample today (the owner's suggestions, C7 and A2): THE one reader of it, for the water round, Water
chemistry's line and whoever else asks whether a unit's water was measured.

How often a parameter is sampled is the farm's own (farm.WaterFreshness `sample_days`; empty: nobody is reminded of it), in days on
the site's clock: every day means a value of today. A place is asked for what is measured there: at a unit that holds fish, and at
the loop of a system with such a unit, the parameters with a value there in the last year (KNOWN_DAYS), so that a cage is not asked
for the alkalinity the recirculation hall measures. A unit where none of them has one is asked for all of them, unless its water is
measured at its loop; one it has not measured itself for longer than the pages read back is the loop's once the loop has a newer value.
A value a sensor sent counts as a sample does, and one still fresh is enough; oxygen in mg/L and in % are one quantity.

A unit whose fish the person looking may not see is left out, and so is a place with a sample of these days they may not read: that
nothing was sampled there would be said of work they are not told of."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import Count, OuterRef, Q, Subquery
from django.utils import timezone

from core import sealing
from farm.models import SamplingPoint, Tank, WaterMeasurement
from farm.models.water_point import local_time, owner_key
from farm.stock import read as stock_read

from . import freshness, parameters, read, sources
from .evaluate import is_fresh

KNOWN_DAYS = 365        # how far back a value of a parameter says that it is measured at a place
TODAY_DAYS = 2          # how far back today on a site's clock can have begun


@dataclass(frozen=True)
class Waits:
    """A parameter a place waits for, and when it was last measured there (None: not in the last year)."""
    parameter: parameters.Parameter
    last: datetime | None


@dataclass(frozen=True)
class Waiting:
    """A place that waits for a sample today: a unit, or a system (its loop), and the point it is taken at (None: a unit without a
    sampling point)."""
    owner: object
    point: object
    waits: tuple            # Waits, in the parameters' order


@dataclass(frozen=True)
class Due:
    """The places that wait, and whether a source of live values could not be read (the samples alone were then asked)."""
    places: tuple = ()      # Waiting
    sensors_failed: bool = False


def _quantity(code):
    """What a parameter is counted as here: the two oxygen units are one quantity."""
    return parameters.OXYGEN_MG_L if code == parameters.OXYGEN_PCT else code


def intervals():
    """{quantity: days} of the parameters sampled at an interval, in the parameters' order; of the two oxygen units the shorter,
    where both have one."""
    found, every = {}, freshness.sample_days()
    for code in parameters.COLUMNS:
        if code in every:
            found[_quantity(code)] = min(every[code], found.get(_quantity(code), every[code]))
    return found


def _hidden(point_ids, since):
    """The ids of the points with a sample since then, the longest interval, that the person looking may not read. Empty, with no statement, when no
    confidential work is hidden from them."""
    if not any(sealing.reach().hidden.values()):
        return set()

    def by_point():
        return dict(WaterMeasurement.objects.filter(point__in=point_ids, measured_at__gte=since).order_by().values('point_id')
                    .annotate(found=Count('id')).values_list('point_id', 'found'))
    seen = by_point()
    with sealing.system('the water samples due: which points have a sample the person looking may not read'):
        return {point_id for point_id, found in by_point().items() if seen.get(point_id) != found}


def _sampled(point_ids, codes, since):
    """{point id: {quantity: when it was last sampled there}}, one row a point: each quantity's newest by the point's index, from the
    newest sample back to the first that has it, never the whole time since. One question a quantity: asked for an oxygen unit of its
    own, a point where it is only ever measured in the other would read them all."""
    samples = WaterMeasurement.objects.filter(point=OuterRef('pk'), measured_at__gte=since).order_by('-measured_at')
    has = {}
    for code in codes:
        has[_quantity(code)] = has.get(_quantity(code), Q()) | Q(**{f'{code}__isnull': False})
    rows = SamplingPoint.objects.filter(pk__in=point_ids).order_by().values('pk').annotate(
        **{f'last_{quantity}': Subquery(samples.filter(either).values('measured_at')[:1]) for quantity, either in has.items()})
    return {row['pk']: _latest((quantity, row[f'last_{quantity}']) for quantity in has) for row in rows}


def _latest(moments):
    """{quantity: the latest of its moments}, of (quantity, moment or None)."""
    found = {}
    for quantity, moment in moments:
        if moment is not None and (quantity not in found or moment > found[quantity]):
            found[quantity] = moment
    return found


class _Taken:
    """What was measured of some quantities at the places of some units, own and loop's, read once: the newest sample of each in the last
    `back` days and the sensors' latest values. `hidden_for`: how many days back a sample the person may not read leaves its places
    out."""

    def __init__(self, units, quantities, back, hidden_for, now):
        self.now, self.tiers = now, read.tiers(units, nested=False)
        self.codes = [code for code in parameters.COLUMNS if _quantity(code) in quantities]
        points = {point.pk for found in self.tiers.values() for tier in found for point in tier.points}
        self._hidden = _hidden(points, now - timedelta(days=hidden_for))
        self._sampled = _sampled(points, self.codes, now - timedelta(days=back))
        self._sent = sources.latest({target for found in self.tiers.values() for tier in found for target, _origin in tier.targets}, now)
        self.sensors_failed = self._sent.failed

    def hidden(self, unit):
        return any(point.pk in self._hidden for tier in self.tiers[unit.pk] for point in tier.points)

    def at(self, places):
        """({quantity: when it was last measured at these tiers}, the quantities a sensor there has a fresh value of)."""
        sent = [(code, value) for tier in places for target, _origin in tier.targets
                for code, values in self._sent.values.get(target, {}).items() if code in self.codes for value in values]
        return (_latest([*(pair for tier in places for point in tier.points for pair in self._sampled.get(point.pk, {}).items()),
                         *((_quantity(code), value.at) for code, value in sent)]),
                {_quantity(code) for code, value in sent if is_fresh(parameters.get(code), value.at, self.now, value.fresh_for)})


@dataclass(frozen=True)
class Today:
    """Whether a quantity was measured today, by unit id; a unit left out is one the person may not be told of."""
    units: dict             # {unit id: bool}
    sensors_failed: bool = False


def measured_today(units, code, now=None):
    """Today: whether a value of the parameter `code` was taken today, on the site's clock, for the water of each of these units: at the unit
    or at its loop, a sample or a sensor's value, whatever interval the farm set. As many statements for one unit as for a hundred."""
    now, quantity = now or timezone.now(), _quantity(code)
    units = stock_read.data_shown(units)
    if not units:
        return Today({})
    taken, found = _Taken(units, {quantity}, TODAY_DAYS, TODAY_DAYS, now), {}
    for unit in units:
        if not taken.hidden(unit):
            last = taken.at(taken.tiers[unit.pk])[0].get(quantity)
            found[unit.pk] = last is not None and local_time(last, unit).date() >= local_time(now, unit).date()
    return Today(found, taken.sensors_failed)


def waiting(sites, now=None):
    """Due: the places of these sites that wait for a sample today, by site, production department and code, a loop before its units.
    As many statements for one place as for a hundred."""
    now, days = now or timezone.now(), intervals()
    if not days:
        return Due()
    units = list(Tank.objects.filter(production_department__site__in=sites).select_related('production_department__site', 'system')
                 .order_by('production_department__site__name', 'production_department__name', 'code'))
    stocked = {row['unit_id'] for row in stock_read.fish_now('unit_id', unit_id__in=[unit.pk for unit in units])}
    units = stock_read.data_shown([unit for unit in units if unit.pk in stocked])
    if not units:
        return Due()
    taken = _Taken(units, set(days), KNOWN_DAYS, max(days.values()) + 1, now)

    def owed(owner, wanted, last, fresh):
        today = local_time(now, owner).date()
        return tuple(Waits(parameters.get(code), last.get(code)) for code in parameters.COLUMNS
                     if code in wanted and code not in fresh
                     and (code not in last or (today - local_time(last[code], owner).date()).days >= days[code]))

    found, loops = [], set()
    for unit in units:
        if taken.hidden(unit):
            continue
        tiers = taken.tiers[unit.pk]
        # its loop, where a sample can be taken; a system without one has its sensors alone, and their values are the unit's own here
        loop = next((tier for tier in tiers if tier.via != read.UNIT and tier.points), None)
        at_loop, fresh_at_loop = taken.at([loop] if loop else [])
        if loop and owner_key(loop.owner) not in loops:
            loops.add(owner_key(loop.owner))
            if waits := owed(loop.owner, set(at_loop), at_loop, fresh_at_loop):
                found.append(Waiting(loop.owner, loop.points[0], waits))
        last, fresh = taken.at([tier for tier in tiers if tier is not loop])
        wanted = {quantity for quantity, moment in last.items()
                  if now - moment <= read.WINDOW or at_loop.get(quantity, moment) <= moment}
        if not last and not at_loop:
            wanted = set(days)
        if waits := owed(unit, wanted, last, fresh):
            point = next((tier.points[0] for tier in tiers if tier.via == read.UNIT), None)
            found.append(Waiting(unit, point, waits))
    return Due(tuple(found), taken.sensors_failed)
