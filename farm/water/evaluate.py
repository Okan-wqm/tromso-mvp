"""Judging a water value against the owner's limits, on read. Pure Python, no queries: the read layer
(farm/water/read.py) brings the values, the limits and the fish.

Nothing is stored about a value's status: it follows the limits as they are now (owner decision 2), so
a limit changed today re-judges every sample at once (the source froze it at write time, WQ-21).

- A limit row (`WaterLimit`) is per species, parameter and water type; the row for the unit's water
  type wins over the row for any water. Two bands: inside the warning bounds is ok, outside them but
  inside the critical bounds is a warning, outside the critical bounds is critical; a value equal to
  a bound is in the inner band.
- A value is judged against every species it concerns, the fish in its unit on that day (several
  batches, later cleaner fish), and the worst status wins. No fish, or no row for their species: "no
  limit" (owner decision 1: an empty unit's values are shown, not judged).
- A value older than its parameter's freshness is "stale" (shown with its age), never ok. The freshness and the clock
  tolerance are the user's reference data (farm/water/freshness.py), read once per page and per alarm pass.
- A unit's status is the worst status of its fresh values; stale when nothing is fresh. Where the worst is OK and a value it has
  is not judged, it is `PARTLY`, never OK (read.PointWater.not_judged)."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from decimal import Decimal

from django.db import models
from django.utils.translation import gettext_lazy as _

from . import freshness

# The water type of a limit row for any water (farm.models.water.WaterLimit).
ANY_WATER = 'any'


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


class Limits:
    """The live limit rows, found by species, parameter and water type; with the one that is tried (`trying`)."""

    def __init__(self, rows):
        limit, instead_of = _tried.get() or (None, None)
        if limit is not None:
            rows = [*(row for row in rows if row.pk != instead_of), limit]
        self.rows = {(row.species_id, row.parameter, row.water_type): row for row in rows}

    def applying(self, species_id, parameter, water_type):
        """The row for the water type, else the row for any water, else None."""
        return self.rows.get((species_id, parameter, water_type)) or self.rows.get((species_id, parameter, ANY_WATER))

    def rows_for(self, parameter, exposures):
        """The rows that judge `parameter` for the fish of `exposures`, each once: what `assess` and `assess_range` judge
        by."""
        found = []
        for species_id, water_type in exposures:
            row = self.applying(species_id, parameter, water_type)
            if row is not None and row not in found:
                found.append(row)
        return found

    def assess(self, parameter, value, exposures):
        """(status, the rows that judged it) for a value and the fish it concerns: `exposures` is a list
        of (species id, water type), one per species in its unit (a loop sample: per unit of the loop)."""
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
        return tuple(dict.fromkeys(species_id for species_id, water_type in exposures
                                   if self.applying(species_id, parameter, water_type) is None))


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
