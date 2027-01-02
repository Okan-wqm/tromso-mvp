"""Judging a water value against the owner's limits, on read. Pure Python, no queries: the read layer
(farm/water/read.py) brings the values, the limits and the fish.

Nothing is stored about a value's status: it follows the limits as they are now (owner decision 2), so
a limit changed today re-judges every sample at once (the source froze it at write time, WQ-21).

- A limit row (`WaterLimit`) is per species, parameter, water type and life stage; the row for the unit's water
  type wins over the row for any water, the row for the stage of the fish over the species' own (`Limits.judging`). Two bands: inside the warning bounds is ok, outside them but
  inside the critical bounds is a warning, outside the critical bounds is critical; a value equal to
  a bound is in the inner band.
- A value is judged against every species it concerns, the fish in its unit on that day (several
  batches, later cleaner fish), and the worst status wins. No fish, or no row for their species: "no
  limit" (owner decision 1: an empty unit's values are shown, not judged).
- A value older than its parameter's freshness is "stale" (shown with its age), never ok. The freshness and the clock
  tolerance are the user's reference data (farm/water/freshness.py), read once per page and per alarm pass.
- A unit's status is the worst status of its fresh values; stale when nothing is fresh. Where the worst is OK and a value it has
  is not judged, it is `PARTLY`, never OK (read.PointWater.not_judged)."""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from decimal import Decimal
from itertools import starmap
from typing import NamedTuple

from django.db import models
from django.utils.translation import gettext_lazy as _

from . import freshness
from .parameters import SAME_QUANTITY

# The water type of a limit row for any water (farm.models.water.WaterLimit).
ANY_WATER = 'any'
# The life stages of a limit row that are known by what the batch was stocked as and by its first feeding; the others (fry and older)
# are known by the fish's weight (farm.models.water.WaterLimit.stage, farm/water/stages.py).
EGGS, ALEVINS = 'eggs', 'alevins'
EGGS_ALEVINS = (EGGS, ALEVINS)


class Status(models.TextChoices):
    """In order, worst first: the order "the worst of" reads."""
    CRITICAL = 'critical', _('Critical')
    WARNING = 'warning', _('Warning')
    # A value the fish have a limit for that the chemistry core refuses to work out (read.Reading.refused: a
    # conductivity past the Davies range): what it is for the fish is not known, so it is never OK and never silent
    # (the verification of 2026-11-18, V-A). Below a judged warning, above OK.
    UNEVALUATED = 'unevaluated', _('Cannot be evaluated')
    # A point's or a sample's alone, never one value's (`partly`): what is judged is OK, and a value it has is not judged
    # (no limit, old, not worked out). A status of its own, so what reads "ok" never takes it for one.
    PARTLY = 'partly', _('OK, not all judged')
    OK = 'ok', _('OK')
    NO_LIMIT = 'no_limit', _('No limit')
    STALE = 'stale', _('Stale')
    NOT_MEASURED = 'not_measured', _('Not measured')


RANK = {status: rank for rank, status in enumerate(Status)}
# How far ahead of the server's clock a value may be stamped and still count is the platform owner's clock tolerance
# (freshness.tolerance). The furthest ahead the sensors' ingest contract lets a device's time be
# (sensors_contract.future_skew_s, at most 3600 s) is the contract's, not a rule: a value between the tolerance and this
# decides a status (read.worst_fresh, said as a clock ahead) but is never shown as the newest; beyond it, it is a data
# error the card says ("timestamp in the future").
MAX_AHEAD = timedelta(seconds=3600)
ALERTS = (Status.CRITICAL, Status.WARNING)


def worst(statuses):
    return min(statuses, key=RANK.__getitem__, default=Status.NOT_MEASURED)


def partly(status, not_judged):
    """The worst of a point's or a sample's values, said for all of them: an OK with a value beside it that is not judged
    (`not_judged`) is PARTLY. What is critical, a warning or cannot be evaluated stays what it is."""
    return Status.PARTLY if status == Status.OK and not_judged else status


def judge(value, limit):
    """One value against one limit row (its four bounds, any of them empty)."""
    if limit.critical_low is not None and value < limit.critical_low:
        return Status.CRITICAL
    if limit.critical_high is not None and value > limit.critical_high:
        return Status.CRITICAL
    if limit.warning_low is not None and value < limit.warning_low:
        return Status.WARNING
    if limit.warning_high is not None and value > limit.warning_high:
        return Status.WARNING
    return Status.OK


BOUND_NAMES = ('critical_low', 'warning_low', 'warning_high', 'critical_high')


def judge_range(low, high, limit):
    """(the least severe, the most severe) judgement by one limit row of a value known only to lie between `low` and
    `high` (either None: no bound on that side): THE one rule of a value judged on bounds, the NH₃ on its safe-side
    basis (low the basis, no high) and an oxygen in its other unit where its salinity or temperature is not known
    (farm/water/read.py `Context._oxygen_within`). The judgement changes only at a row's bounds, so the least severe is
    the least of `judge` at the two ends and at every bound between them, the most severe the worse of the two ends
    (`judge` of a point: the same, both ways)."""
    floor, ceiling = Decimal('-Infinity'), Decimal('Infinity')
    low, high = floor if low is None else low, ceiling if high is None else high
    inside = [bound for bound in (getattr(limit, name) for name in BOUND_NAMES)
              if bound is not None and low <= bound <= high]
    found = [judge(value, limit) for value in (low, high, *inside)]
    return (max(found, key=RANK.__getitem__), worst([judge(low, limit), judge(high, limit)]))


def crossed(value, limit):
    """(bound's name, bound) of the bound of a limit row that `judge` judged a value by: the critical one it is past,
    else the warning one, in `judge`'s own order; None for a value inside the warning bounds. What a short sentence
    names beside the value ("5.00 < critical limit 6.00"); never a second judgement (a test holds it to `judge`)."""
    for name, below in (('critical_low', True), ('critical_high', False), ('warning_low', True), ('warning_high', False)):
        bound = getattr(limit, name)
        if bound is not None and (value < bound if below else value > bound):
            return name, bound
    return None


_tried = ContextVar('a water limit tried before it is saved', default=None)


@contextmanager
def trying(limit, instead_of=None):
    """Inside it every value is judged as if `limit` were saved, in the place of the row whose id is `instead_of`: what it would change
    now (farm/water/effect.py) is asked of the pages' own read and judge, never of a second one."""
    token = _tried.set((limit, instead_of))
    try:
        yield
    finally:
        _tried.reset(token)


class Exposure(NamedTuple):
    """Fish a value concerns: a species in a unit's water and what is known of their life stage (farm/water/stages.py). `young`: the
    stages before the first feeding they may be in (`EGGS_ALEVINS`: hatched or not is not known); () for fish that feed, whose
    weight is at least `least` and at most `most` grams, either None where it is not known."""
    species_id: object
    water_type: str
    young: tuple = ()
    least: object = None
    most: object = None


def _suits(row, least, most):
    """Whether some weight from `least` to `most` g is in the row's range: from its lower weight up to, not including, its upper."""
    return ((row.max_weight_g is None or least is None or least < row.max_weight_g)
            and (row.min_weight_g is None or most is None or most >= row.min_weight_g))


def _beside(row, first, least, most):
    """Whether some weight from `least` to `most` g in the range of `row` is not in the range of `first`."""
    from_g, upper = max(least or 0, row.min_weight_g or 0), first.max_weight_g
    return from_g < (first.min_weight_g or 0) or (
        upper is not None and (most is None or most >= upper) and _suits(row, max(least or 0, upper), most))


def _cover(rows, least, most):
    """Whether every weight from `least` to `most` g is in the range of one of `rows`."""
    reached = least or 0
    for row in sorted(rows, key=lambda row: row.min_weight_g or 0):
        if (row.min_weight_g or 0) > reached:
            return False
        if row.max_weight_g is None:
            return True
        reached = max(reached, row.max_weight_g)
    return most is not None and most < reached


class Limits:
    """The live limit rows, found by species, parameter, water type and life stage; with the one that is tried (`trying`)."""

    def __init__(self, rows):
        limit, instead_of = _tried.get() or (None, None)
        if limit is not None:
            rows = [*(row for row in rows if row.pk != instead_of), limit]
        self.rows = {(row.species_id, row.parameter, row.water_type, row.stage): row for row in rows}
        self.weighed = defaultdict(set)          # (species, parameter) -> the stages that have a row by weight
        for species_id, parameter, _water_type, stage in self.rows:
            if stage and stage not in EGGS_ALEVINS:
                self.weighed[(species_id, parameter)].add(stage)
        self.by_weight = {species_id for species_id, _parameter in self.weighed}
        self._judging = {}                       # (parameter, Exposure) -> its rows (`judging`): asked for every value of a page

    def applying(self, species_id, parameter, water_type, stage=''):
        """The row of the stage ('': the species' own) for the water type, else the one for any water, else None."""
        return (self.rows.get((species_id, parameter, water_type, stage))
                or self.rows.get((species_id, parameter, ANY_WATER, stage)))

    def judging(self, parameter, fish):
        """THE rows that judge `parameter` for the fish of an Exposure, strictest to win (`assess`): for eggs and alevins the row of each
        stage they may be in, for fish that feed the row of every weight they may have; the species' own for a stage or a weight that
        has none, so what is not set for a stage is judged as it was before there were stages. The oxygen is one quantity: a row of the
        stage in its other unit is the stage's (it judges the value there, read.Context.judge), and the species' own stays out."""
        fish = Exposure(*fish)
        if (parameter, fish) in self._judging:
            return self._judging[(parameter, fish)]
        species_id, water_type = fish.species_id, fish.water_type
        own, other = self.applying(species_id, parameter, water_type), SAME_QUANTITY.get(parameter)
        if fish.young:
            found = [self.applying(species_id, parameter, water_type, stage)
                     or (None if other and self.applying(species_id, other, water_type, stage) else own) for stage in fish.young]
        else:
            found = self._of_weight(parameter, fish)
            if not _cover([*found, *(self._of_weight(other, fish) if other else ())], fish.least, fish.most):
                found.append(own)
        rows = self._judging[(parameter, fish)] = [row for at, row in enumerate(found) if row is not None and row not in found[:at]]
        return rows

    def _of_weight(self, parameter, fish):
        """The rows by weight of `parameter` for every weight the fish may have, in the order of their weights: of a stage the row for the
        water type, and the one for any water only for a weight that one is not for."""
        found = []
        for stage in self.weighed.get((fish.species_id, parameter), ()):
            rows = [row for row in (self.rows.get((fish.species_id, parameter, kind, stage)) for kind in (fish.water_type, ANY_WATER))
                    if row is not None and _suits(row, fish.least, fish.most)]
            found += rows[:1] + [row for row in rows[1:] if _beside(row, rows[0], fish.least, fish.most)]
        return sorted(found, key=lambda row: (row.min_weight_g or 0, row.stage))

    def borrowed(self, parameter, exposures):
        """The stages (`EGGS_ALEVINS`, in their order) of eggs or alevins among `exposures` that the species' own row judges, which is the
        grown fish's, as no row is set for them: said beside the status (read.PointWater.why_borrowed)."""
        other = SAME_QUANTITY.get(parameter)
        lack = {stage for fish in starmap(Exposure, exposures) for stage in fish.young
                if self.applying(fish.species_id, parameter, fish.water_type) is not None
                and not any(self.applying(fish.species_id, code, fish.water_type, stage) for code in (parameter, other) if code)}
        return tuple(stage for stage in EGGS_ALEVINS if stage in lack)

    def rows_for(self, parameter, exposures):
        """The rows that judge `parameter` for the fish of `exposures`, each once: what `assess` and `assess_range` judge
        by."""
        found = []
        for fish in exposures:
            found.extend(row for row in self.judging(parameter, fish) if row not in found)
        return found

    def assess(self, parameter, value, exposures):
        """(status, the rows that judged it) for a value and the fish it concerns: `exposures` is a list
        of Exposure, one per species and stage in its unit (a loop sample: per unit of the loop)."""
        found = self.rows_for(parameter, exposures)
        if not found:
            return Status.NO_LIMIT, []
        return worst(judge(value, row) for row in found), found

    def assess_range(self, parameter, low, high, exposures):
        """(the least severe status, the most severe status, the rows that judged it) of a value known only to lie
        between `low` and `high` (`judge_range`), for the fish it concerns: each species is at least its row's least
        severe judgement and at most its most severe; the value's are the worst of each. No row: (NO_LIMIT, NO_LIMIT,
        [])."""
        found = self.rows_for(parameter, exposures)
        if not found:
            return Status.NO_LIMIT, Status.NO_LIMIT, []
        ranges = [judge_range(low, high, row) for row in found]
        return worst(least for least, _most in ranges), worst(most for _least, most in ranges), found

    def uncovered(self, parameter, exposures):
        """The species of `exposures` that no row judges `parameter` for, in their order: a unit with salmon judged and
        lumpfish beside them with no row is not judged for the lumpfish, whatever the salmon's row says."""
        return tuple(dict.fromkeys(fish[0] for fish in exposures if not self.judging(parameter, fish)))


def ahead(measured_at, now):
    """Whether a value is stamped further ahead of `now` than the clock tolerance (freshness.tolerance): a device whose
    clock runs ahead (the sensors' contract lets a device be up to an hour ahead). Such a value is never fresh and never
    the newest (read.newest)."""
    return measured_at - now > freshness.tolerance()


def is_fresh(parameter, measured_at, now, fresh_for=None, until=None):
    """The one freshness rule: a value says something about the water now for its parameter's freshness (the user's
    row, freshness.hours), or, for a live value, for `fresh_for` seconds (a sensor channel's heartbeats); a worked-out
    value until `until`, the moment its first input stops being fresh (freshness.derived_until, read.Reading.fresh_until:
    never fresher than its oldest input, so it is refused without it); a value from further ahead than the clock
    tolerance says nothing (`ahead`)."""
    if ahead(measured_at, now):
        return False
    if until is None:
        if parameter.inputs:
            raise ValueError(f'{parameter.code} is worked out: it is fresh only while its inputs are '
                             f'(read.Reading.fresh_until), never for its own hours alone')
        until = freshness.fresh_until(parameter.code, measured_at, fresh_for)
    return now <= until
