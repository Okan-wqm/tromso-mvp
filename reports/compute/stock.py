"""The stock of a site's units over a period, as every monthly report reads it: the fold at the period's start and
end, the period's lines, and the state of a unit just before an operation emptied it. Only the farm's reads
(farm/stock/read.py) and fold; nothing here recomputes a count or a weight."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from farm.models import Batch, Site, Species, StockOperation, Tank
from farm.stock import read
from farm.stock.dates import shown_date
from farm.stock.fold import fold

ZERO = Decimal(0)


def held(unit_stock, batch_ids=None):
    """(fish, grams) of every batch in a unit (farm.stock.read.UnitStock), or of the batches `batch_ids` only, cleaner
    fish included: a unit's own figures are its production fish's, but a report of a hatchery's tank, whatever species it
    holds, reports all its fish."""
    shares = [share for share in unit_stock.shares if batch_ids is None or share.batch.pk in batch_ids]
    return sum(share.count for share in shares), sum((share.grams for share in shares), ZERO)


def uncounted_escapes(units, first, last, warnings):
    """A warning for each suspected escape of the days whose fish nobody has counted: the report's fish and losses are without it."""
    for line in read.uncounted_escapes(units, first, last):
        warnings.append(_('An escape from %(unit)s is suspected on %(date)s and its fish are not counted: no fish of it are in this '
                          'report. Count them and enter the number before it is filed.') % {
            'unit': line.unit.code, 'date': shown_date(line.operation.date)})


class Units(list):
    """The units of a site, and once they are asked for the batches ever in them: read once for every report of the site
    they are given to (due.no_longer_match)."""

    @cached_property
    def batch_ids(self):
        return read.batches_ever_in([unit.pk for unit in self])


def site_units(site):
    """Every unit of the site, deleted ones too (a deleted unit keeps its records)."""
    return Units(Tank.all_objects.filter(production_department__site=site)
                 .select_related('production_department__site').order_by('code'))


@dataclass
class Emptied:
    """A unit just before an operation that emptied it in the period: the day, each batch's fish and grams then, and the
    operation."""
    day: object
    batches: dict           # {batch id: (fish, grams)}
    operation_id: object

    def of(self, batch_ids):
        """(fish, grams) of these batches just before."""
        found = [self.batches[batch_id] for batch_id in batch_ids if batch_id in self.batches]
        return sum(fish for fish, _grams in found), sum((grams for _fish, grams in found), ZERO)


def emptied_in(units, first, last):
    """{unit id: [Emptied]} of the units an operation dated from `first` to `last` left without fish, each time it
    happened and in order: the state just before that operation (the fold's `before` hook at it)."""
    unit_ids = {unit.pk for unit in units}
    lines = [line for line in read.ledger(read.batches_ever_in(unit_ids)) if line.op.date <= last]
    state_before = {}
    found = {}

    def before(op, shares):
        state_before.clear()
        for (unit_id, batch_id), share in shares.items():
            if unit_id in unit_ids and share.count:
                state_before.setdefault(unit_id, {})[batch_id] = (share.count, share.grams)

    def observe(op, shares):
        if not first <= op.date <= last:
            return
        left = {unit_id for (unit_id, _batch_id), share in shares.items() if unit_id in unit_ids and share.count}
        for unit_id, batches in state_before.items():
            if unit_id not in left:
                found.setdefault(unit_id, []).append(Emptied(op.date, dict(batches), op.id))

    fold(lines, observe, before=before)
    return found


@dataclass(frozen=True)
class DayShare:
    """A batch's fish in a unit at the end of a day, as the fold holds them (farm.stock.fold.Share, read as
    farm.stock.read.BatchShare is)."""
    batch: Batch
    count: int
    grams: Decimal
    since: object
    last_weighed: object


def each_day(units, first, last):
    """{day: {unit id: [DayShare]}} at the end of every day from `first` to `last`, of the units that held fish then: one
    fold of the ledger, looked at when a day is over (the state just before the first operation dated later). Of each day
    it is exactly what farm.stock.read.stock_on gives, without folding the years before it once per day."""
    unit_ids = {unit.pk for unit in units}
    batch_ids = read.batches_ever_in(unit_ids)
    batches = read.batches_of(batch_ids)
    left = [first + timedelta(days=number) for number in range((last - first).days + 1)]
    found = {}

    def over(shares, until=None):
        if not left or (until is not None and until <= left[0]):
            return
        held = {}
        for (unit_id, batch_id), share in shares.items():
            if unit_id in unit_ids and share.count:
                held.setdefault(unit_id, []).append(DayShare(batches[batch_id], share.count, share.grams, share.since,
                                                             share.last_weighed))
        while left and (until is None or left[0] < until):
            found[left.pop(0)] = held

    over(fold([line for line in read.ledger(batch_ids) if line.op.date <= last],
              before=lambda op, shares: over(shares, op.date)))
    return found


def scope_rows(units, last, batch_ids=None):
    """[(label, queryset)] of the rows a stock reading of `units` up to `last` reads, for the fingerprint: the
    operations of every batch ever in them dated up to `last` (a void bumps an operation's version, a backdated one
    is a new row), the batches, the units themselves (a unit moved to another site changes its version) and the master
    rows the figures name them by: the sites (their numbers) and the species (their codes)."""
    unit_ids = [unit.pk for unit in units]
    if batch_ids is None:
        batch_ids = units.batch_ids if isinstance(units, Units) else read.batches_ever_in(unit_ids)
    sites = {unit.production_department.site_id for unit in units if unit.production_department.site_id}
    return [
        ('sites', Site.all_objects.filter(pk__in=sites)),
        ('species', Species.all_objects.filter(batches__in=batch_ids).distinct()),
        ('stock_operations', StockOperation.all_objects.filter(movements__batch_id__in=batch_ids, date__lte=last)
         .distinct()),
        ('batches', Batch.all_objects.filter(pk__in=batch_ids)),
        ('units', Tank.all_objects.filter(pk__in=unit_ids)),
    ]
