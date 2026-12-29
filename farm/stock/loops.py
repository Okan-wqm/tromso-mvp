"""The max biomass units share: that of a system (System › Details), of its units and of those of the systems nested in it
(XCK-2: it was typed and compared with nothing; in a recirculating loop the biofilter's limit is the loop's, however many
units share it), and what a site's permits allow it at any time (MTB, akvakulturdriftsforskriften § 47: Site › Reports; LAW-8,
permitted.py says it on the site's card and in the report). A warning, never a stop, as a unit's own max density:
- `over`: the question of a stock write that brings production fish into a unit of either, on the day of the write and on the
  later days the write puts it over (services `_validate`, step 5, the same tick);
- `loads`: what a system holds now, for the Systems list, a unit's drawer and the system's water page.
Both read the biomass a unit's density is read from: the production fish at the estimate a threshold reads. A system
without a max is asked and said nothing; the Systems list says that no limit is set."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.utils.translation import gettext as _

from core import sealing

from ..models import Site, System, Tank
from ..templatetags.stock import kilos, percent
from . import read
from .fold import fold

HUNDRED = Decimal(100)


def limited(unit_ids=None):
    """{System with a max biomass: the ids of the units in it and in the systems nested in it}; with `unit_ids`, only the
    systems those are in. Read as the system: a figure of a loop is the same whoever asks, and what of it is said to a
    person is theirs to read (`over`, `loads`)."""
    with sealing.system('the stock: the systems with a max biomass and the units in them'):
        systems = System.objects.in_bulk()
        if all(system.max_biomass_kg is None for system in systems.values()):
            return {}
        found = {}
        for unit_id, system_id in Tank.objects.filter(system__isnull=False).order_by('code').values_list('pk', 'system_id'):
            above = set()
            while system_id in systems and system_id not in above:
                above.add(system_id)
                if systems[system_id].max_biomass_kg is not None:
                    found.setdefault(system_id, []).append(unit_id)
                system_id = systems[system_id].parent_id
    wanted = None if unit_ids is None else set(unit_ids)
    return {systems[pk]: units for pk, units in sorted(found.items(), key=lambda item: systems[item[0]].code)
            if wanted is None or wanted & set(units)}


def permitted(production):
    """{Site with a permitted biomass: the ids of its units} of the sites a write brings production fish to (`production`: {unit
    id: how many more its units hold for it}): fish moved between two units of one site bring it none."""
    with sealing.system('the stock: the sites with a permitted biomass and their units'):
        brought = {}
        for unit_id, site_id in Tank.objects.filter(pk__in=production).values_list('pk', 'production_department__site'):
            brought[site_id] = brought.get(site_id, 0) + production[unit_id]
        sites = Site.objects.filter(max_biomass_kg__isnull=False).in_bulk(
            [pk for pk, fish in brought.items() if pk is not None and fish > 0])
        found = {}
        for unit_id, site_id in Tank.objects.filter(production_department__site__in=sites).order_by('code').values_list(
                'pk', 'production_department__site') if sites else ():
            found.setdefault(sites[site_id], []).append(unit_id)
    return found


# ---- the question of a write -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Over:
    """A system or a site the write leaves over its max biomass: when first, with how many kilos, whether they are estimated,
    and the units that hold them (whose data a person must be able to read to be told the figure)."""
    holder: System | Site
    day: object
    kilos: Decimal
    estimated: bool
    units: frozenset


def _states(lines, unit_ids, day, cleaner):
    """[(key, {(unit id, batch id): (production grams, fish)})] of the timeline: at the start of `day` and after each operation
    dated `day` or later, in the fold's order (a key as services `_states`: (date, 0 the start or 1 after, the order))."""
    found, started = [], []

    def held(shares):
        return {key: (share.grams, share.count) for key, share in shares.items()
                if key[0] in unit_ids and share.count and key[1] not in cleaner}

    def before(op, shares):
        if not started and op.date >= day:
            started.append(True)
            found.append(((day, 0, None), held(shares)))

    def observe(op, shares):
        if op.date >= day:
            found.append(((op.date, 1, op.seq), held(shares)))

    shares = fold(lines, observe, before=before)
    return found or [((day, 0, None), held(shares))]


def _fish(held):
    return sum(count for _grams, count in held.values())


def _order(key):
    return key[0], key[1], key[2] or ()          # START has no order


def _at(states, key):
    """The last state at or before `key`: the first is the start of the day checked from."""
    return next(held for at, held in reversed(states) if _order(at) <= _order(key))


def over(batch_ids, day, change, written=None, voided=None):
    """[Over] of the systems and the sites a write leaves over their max biomass: at the write's own moment (`change`, services
    `Entering`) whenever it brings one production fish, however over it was before (fish moved between two of its units bring it
    none), at any later moment when it was not over without the write: the new operation (`written`, in the ledger already) or
    the void of `voided` (no longer in it). `batch_ids`: the write's own batches. Every batch with fish in its units from `day`
    on is read as the system: a sum without some of its fish is a wrong figure."""
    from ..feeding import read as feeding_read          # the feeding's walk reads the stock's fold
    asked = []
    for holder, units in (*limited(change.production).items(), *permitted(change.brought).items()):
        with sealing.system('the stock: every batch in the units of a system or a site with a max biomass'):
            # those gone before the day weigh nothing from it on: a site's years of emptied batches are not folded
            batches = read.between(read.spans(), units, day, date.max) | set(batch_ids)
        lines = read.ledger(batches)
        cleaner = {line.batch_id for line in lines if line.cleaner}
        now, then = _states(lines, set(units), day, cleaner), None
        moments = sorted({change.moment, *(key for key, _held in now if _order(key) > _order(change.moment))}, key=_order)
        pairs = sorted({(unit_id, key[0]) for key in moments for unit_id, _batch in _at(now, key)}, key=str)
        days = feeding_read.estimated(sorted({unit_id for unit_id, _day in pairs}, key=str), pairs).days if pairs else {}

        def total(held, when):
            grams, book = Decimal(0), Decimal(0)
            for (unit_id, batch_id), (stored, _count) in held.items():
                shares = days[(unit_id, when)].shares if (unit_id, when) in days else ()
                factor = next((share.capped_factor for share in shares if share.batch_id == batch_id), None)
                grams, book = grams + stored * (factor if factor is not None else 1), book + stored
            return grams / 1000, grams != book
        for key in moments:
            held = _at(now, key)
            kilos_with, estimated = total(held, key[0])
            if kilos_with <= holder.max_biomass_kg:
                continue
            if then is None:                    # the timeline without the write: worked out for one that is over only
                base = (read.ledger(batches, include_op=voided) if voided is not None else
                        [line for line in lines if line.op.id != written])
                then = _states(base, set(units), day, cleaner | {line.batch_id for line in base if line.cleaner})
            if (key == change.moment and _fish(held) > _fish(_at(then, key))
                    or total(_at(then, key), key[0])[0] <= holder.max_biomass_kg):
                asked.append(Over(holder, key[0], kilos_with, estimated, frozenset(unit_id for unit_id, _batch in held)))
                break
    return asked


# ---- what a page says now ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Load:
    """What a system with a max biomass holds now; `kg` None: a unit of it is in work not shared with the person."""
    system: System
    kg: Decimal | None
    estimated: bool

    @property
    def share(self):
        """Its part of the max in %; None without a figure, or of a max of 0."""
        return HUNDRED * self.kg / self.system.max_biomass_kg if self.kg is not None and self.system.max_biomass_kg else None

    @property
    def is_over(self):
        return self.kg is not None and self.kg > self.system.max_biomass_kg

    @property
    def said(self):
        """"40 of 1 kg", as every page says it."""
        if self.kg is None:
            return _('Not shown: a unit of it is in confidential work')
        text = (_('An estimated %(kilos)s of max %(max)s') if self.estimated else _('%(kilos)s of max %(max)s')) % {
            'kilos': kilos(self.kg), 'max': kilos(self.system.max_biomass_kg)}
        return f'{text} · {percent(self.share)}' if self.share is not None else text


def loads(unit_ids=None):
    """{system id: Load} of the systems with a max biomass (of `unit_ids`' only), as the person looking may read them: one
    hidden from them is not there, one with a unit whose fish are not shared with them has no figure."""
    from ..feeding import read as feeding_read
    found = limited(unit_ids)
    seen = set(System.objects.filter(pk__in=[system.pk for system in found]).values_list('pk', flat=True)) if found else set()
    found = {system: units for system, units in found.items() if system.pk in seen}
    if not found:
        return {}
    units = Tank.objects.select_related('production_department__site').in_bulk({pk for pks in found.values() for pk in pks})
    withheld = read.withheld(units.values())
    stock = feeding_read.with_estimates(read.stock_of(list(units.values())))
    shown = {}
    for system, pks in found.items():
        if withheld & set(pks) or not units.keys() >= set(pks):
            shown[system.pk] = Load(system, None, False)
        else:
            shown[system.pk] = Load(system, *read.held_together(stock[pk] for pk in pks if pk in stock))
    return shown
