"""What a water limit would change now, before it is saved (the owner's suggestions, A10): the units' water read twice by the pages'
one read and its one judge (read.unit_water), as the limits stand and with this one in its place (evaluate.trying). Nothing is
written, and nothing is judged here.

Counted are the units that hold fish the limit is for (its species, and its life stage where it has one), that the person looking may see. A value no longer fresh, and one never taken,
say nothing of today: those units are counted apart, never as OK."""
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from farm.models import Tank, WaterLimit
from farm.models.water import BOUNDS
from farm.stock.dates import local_today
from farm.stock import read as stock_read

from . import evaluate, parameters, read
from .evaluate import Status

NAMED = 5               # units named beside a count; the rest are counted
OLD = 'old'             # nothing fresh: a value that is no longer, or none


@dataclass
class Effect:
    """The units by what they would be with the limit (`after`: {status: [unit]}, OLD and NOT_MEASURED apart), those that it
    changes (`changed`) and how many were critical and warned of before."""
    after: dict = field(default_factory=dict)
    changed: int = 0
    critical_before: int = 0
    warning_before: int = 0

    def said(self):
        """The sentences for the form, or '' where no unit holds the species."""
        if not self.after:
            return ''
        told = []
        for status, before, words in (
                (Status.CRITICAL, self.critical_before, _critical), (Status.WARNING, self.warning_before, _warning)):
            units = self.after.get(status, [])
            if status == Status.WARNING and not units and not before:
                continue
            told.append(words(len(units)) + (f' ({_named(units)})' if units else '')
                        + ', ' + _('%(count)s until now') % {'count': before})
        if fine := self.after.get(Status.OK):
            told.append(_('%(count)s OK') % {'count': len(fine)})
        text = _('With this limit, by the water as it is now: %(told)s.') % {'told': '; '.join(told)}
        apart = [words(len(self.after[key])) for key, words in (
            (Status.UNEVALUATED, _unevaluated), (OLD, _old), (Status.NOT_MEASURED, _unmeasured)) if self.after.get(key)]
        if apart:
            text += ' ' + _('Not judged: %(units)s.') % {'units': ', '.join(apart)}
        lost = self.after.get(Status.NO_LIMIT)
        if lost:
            text += ' ' + ngettext('%(count)d unit would have no limit for it: %(units)s.',
                                   '%(count)d units would have no limit for it: %(units)s.', len(lost)) % {
                'count': len(lost), 'units': _named(lost)}
        return text


def _critical(count):
    return ngettext('%(count)d unit critical', '%(count)d units critical', count) % {'count': count}


def _warning(count):
    return ngettext('%(count)d unit with a warning', '%(count)d units with a warning', count) % {'count': count}


def _unevaluated(count):
    return ngettext('%(count)d unit whose value cannot be evaluated', '%(count)d units whose value cannot be evaluated', count) % {
        'count': count}


def _old(count):
    return ngettext('%(count)d unit whose last value is too old', '%(count)d units whose last value is too old', count) % {'count': count}


def _unmeasured(count):
    return ngettext('%(count)d unit without a value', '%(count)d units without a value', count) % {'count': count}


def _named(units):
    codes = [unit.code for unit in units[:NAMED]]
    return ', '.join(codes) + (f' +{len(units) - NAMED}' if len(units) > NAMED else '')


def _status(water, codes):
    """What a unit is by its values of one quantity, as its page says each: the worst of the fresh ones."""
    found = [water.readings[code].status for code in codes if code in water.readings]
    if parameters.CO2 in codes and water.calculated is not None and not water.calculated.unworked:
        found.append(water.calculated.status)                   # none is measured: the one worked out is what the limit judges
    fresh = [status for status in found if status not in (Status.STALE, Status.NOT_MEASURED)]
    if fresh:
        return evaluate.worst(fresh)
    return OLD if Status.STALE in found else Status.NOT_MEASURED


def asked(values, pk=None):
    """The Effect of the limit a form holds, `values` {field: value}, in the place of the stored one whose id is `pk`; None for one that
    is not whole or not possible (its own message is on the bound at the save)."""
    if not all(values.get(name) for name in ('species', 'parameter', 'water_type')) or all(values[bound] is None for bound in BOUNDS):
        return None
    limit = WaterLimit(**{**values, 'stage': values.get('stage') or ''})
    try:
        limit.clean()
    except ValidationError:
        return None
    return of(limit, None if pk is None else WaterLimit.objects.filter(pk=pk).first())


def of(limit, stored=None, now=None):
    """The Effect of saving `limit` (a WaterLimit not saved, its bounds checked) in the place of `stored`, the row as it is (None:
    a new one). As many statements for one unit as for a hundred."""
    codes = {each for row in (limit, stored) if row is not None
             for each in (row.parameter, parameters.SAME_QUANTITY.get(row.parameter)) if each}
    types = {row.water_type for row in (limit, stored) if row is not None}
    units = Tank.objects.select_related('production_department__site', 'system').order_by('code')
    if evaluate.ANY_WATER not in types:
        units = units.filter(water_type__in=types)
    units = list(units)
    book = read.SpeciesBook({unit.pk for unit in units}, now or timezone.now())
    concerned = set()
    for row in filter(None, (limit, stored)):
        alone = evaluate.Limits([row])
        concerned |= {unit.pk for unit in units
                      if alone.rows_for(row.parameter, book.exposures(unit, local_today(unit), alone))}
    units = stock_read.data_shown([unit for unit in units if unit.pk in concerned])
    if not units:
        return Effect()
    before = read.unit_water(units, now)
    with evaluate.trying(limit, None if stored is None else stored.pk):
        after = read.unit_water(units, now)
    effect = Effect()
    for unit in units:
        was, will = _status(before[unit.pk], codes), _status(after[unit.pk], codes)
        effect.changed += was != will
        effect.critical_before += was == Status.CRITICAL
        effect.warning_before += was == Status.WARNING
        if will != Status.NO_LIMIT or was != Status.NO_LIMIT:       # never judged for this unit, before or after: not this limit's
            effect.after.setdefault(will, []).append(unit)
    return effect
