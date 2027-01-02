"""Three rules of the law for a site at sea (Site type sea cage), asked about where the stock is written and never refused, as a
unit's max density is; each number is the platform owner's, seeded with the law's (core.platform):

- **Fish in one unit** (LAW-9; akvakulturdriftsforskriften § 47a: "Antall fisk per produksjonsenhet i sjø skal ikke overstige
  200 000"): `most_fish`, asked by services `_questions` of a write that brings production fish into the unit (a stocking,
  an opening balance, a transfer, a grading, a recount up, the void of a loss) on the tick of its capacity. `room` is what
  the unit's drawer says. Cleaner fish are not counted, as they are not in the biomass (D-2): the law's text does not say.
- **Density in an open cage** (LAW-7; § 25 second paragraph: food fish and broodstock of salmon and rainbow trout, "unntatt i
  slaktemerder og lukkede produksjonsenheter, skal uansett ikke overstige 25 kg/m3"): `cage_kilos`, asked beside the unit's
  own max density, which can be set higher, on the same tick and at the same estimate. An open cage is a unit of the kind
  cage, wherever it lies (a closed unit has an inlet and an outlet, § 4: a tank, a pond), of a site that does not say it grows
  juveniles or does research; the species are told by
  their scientific name. A slaughter cage is not kept as
  such: the question says that it is not bound.
- **Fallow** (LAW-10; § 40 fifth paragraph: a site at sea is emptied and stands fallow for at least two months after every
  production cycle, cleaner fish may stay): worked out from the ledger. The site's last production fish left on a day; the
  first production fish to come to the empty site after it (`too_early`) are asked about while the months are not over.
  Rounds of one cycle put out beside fish that are there are never asked about, nor cleaner fish, nor a move inside the site,
  nor a recount or a void. `standing` is what the site's card and an empty unit's drawer say, "not known" where the ledger has
  no production fish of the site that left.

Fish taken over with an opening balance were at the site from the day they were stocked, not from the day they were typed: the
farm had them all along, and the ledger was the one that did not. So a takeover is asked about only when that day falls in the
fallow, and one stocked before the last fish left says that the site was never empty. That they stood on another site
meanwhile the ledger cannot know: such fish are a transfer.
A voided operation counts for nothing. The ledger does not know when the nets were up and the site was cleaned, which
Mattilsynet can count a coordinated fallow from: the day said is the earliest."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.template.defaultfilters import floatformat
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import platform, sealing

from ..models import Site, StockMovement, Tank
from ..models.species import CAGE_DENSITY_SPECIES
from ..templatetags.stock import number, percent
from . import read
from .dates import shown_date, site_today

# Said in place of a site's days to a person who may not read the fish of all its units.
WITHHELD = gettext_lazy('Not shown: you may not see the fish of all its units.')


def most_fish(units):
    """{unit id: the most production fish it holds without a question} of those of `units` ({id: unit}) at sea."""
    sea = read.sea_units(units)
    return dict.fromkeys(sea, platform.sea_unit_max_fish()) if sea else {}


def cage_kilos(units):
    """{unit id: the kilos of salmon or rainbow trout it holds at § 25's density} of the open cages among `units` ({id:
    unit}), in the volume the fish live in, as their density is read."""
    cages = read.open_cages(pk for pk, unit in units.items() if unit.kind == Tank.Kind.CAGE)
    most = platform.cage_max_density() if cages else None
    volumes = {pk: units[pk].water_volume_m3 or units[pk].volume_m3 for pk in cages}
    return {pk: volume * most for pk, volume in volumes.items() if volume}


def held_to_it(species):
    """Whether § 25's density is this species' rule."""
    return species.scientific_name.startswith(CAGE_DENSITY_SPECIES)


@dataclass(frozen=True)
class Density:
    """What an open cage holds now, in kg/m³, of what § 25 lets it."""
    density: Decimal
    most: Decimal

    @property
    def is_over(self):
        return self.density > self.most

    @property
    def said(self):
        return _('%(density)s of at most %(most)s kg/m³ (akvakulturdriftsforskriften § 25)') % {
            'density': number(self.density, 1), 'most': floatformat(self.most, '-2g')}


def density(unit, stock):
    """The `Density` of an open cage with salmon or rainbow trout the person may read (`stock`: its read.UnitStock at the
    estimate now); None of another unit."""
    if stock is None or not stock.density or not any(held_to_it(batch.species) for batch in stock.batches):
        return None
    return Density(stock.density, platform.cage_max_density()) if cage_kilos({unit.pk: unit}) else None


@dataclass(frozen=True)
class Room:
    """What a unit at sea holds now of the fish it may."""
    fish: int
    most: int

    @property
    def is_over(self):
        return self.fish > self.most

    @property
    def said(self):
        return _('%(fish)s of at most %(most)s fish (%(percent)s)') % {
            'fish': number(self.fish), 'most': number(self.most), 'percent': percent(100 * self.fish / self.most)}


def room(unit, stock):
    """The `Room` of a unit with fish the person may read (`stock`: its read.UnitStock); None on land and without fish."""
    most = most_fish({unit.pk: unit}).get(unit.pk) if stock is not None else None
    return None if most is None else Room(stock.count, most)


# ---- fallow --------------------------------------------------------------------------------------------------------------
def months_after(day, months):
    """The day `months` months after `day`: the same day of the month, or the month's last where it has none."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


@dataclass(frozen=True)
class Fallow:
    """What the ledger says of a site at sea: the day its last production fish `left` (None: none that it knows of), and the
    day the ones there now `came` (None: it holds none)."""
    left: date | None
    came: date | None
    months: int

    @property
    def free_from(self):
        return months_after(self.left, self.months) if self.left is not None else None

    @property
    def too_early(self):
        """Whether the fish there now came before the fallow after the last ones was over."""
        return self.left is not None and self.came is not None and self.came < self.free_from

    def said(self, today):
        """The site's card and an empty unit's drawer: until when it stands fallow, and why."""
        if self.came is not None:
            text = _('Production fish since %(came)s') % {'came': shown_date(self.came)}
            return text if not self.too_early else _(
                '%(text)s, before its fallow was over: the last ones left on %(left)s, free from %(free)s') % {
                'text': text, 'left': shown_date(self.left), 'free': shown_date(self.free_from)}
        if self.left is None:
            return _('Not known: no production fish that left the site are in the stock records')
        return (_('Until %(free)s at the earliest: the last production fish left on %(left)s') if today < self.free_from else
                _('Over since %(free)s: the last production fish left on %(left)s')) % {
            'free': shown_date(self.free_from), 'left': shown_date(self.left)}


def _until(events, months, operation=None):
    """(the `Fallow` of a site after `events`, the day of `operation`); with `operation`, as it stands before it."""
    held, left, came = 0, None, None
    for day, _order, pk, fish in events:
        if operation is not None and pk == operation:
            return Fallow(left, came, months), day
        if not held:
            came = day
        held += fish
        if not held:
            left, came = day, None
    return Fallow(left, came, months), None


LOOKED_BACK = timedelta(days=3 * 365)      # a cycle at sea and its fallow take under three years


def _fallows(site_ids, months, since, operation=None):
    """{site id: (`Fallow`, the day of `operation`)} of `_until`: a site's standing is its last cycle's, so it is read from
    LOOKED_BACK before `since` on, and from its first day only when it was never empty in that time."""
    first, start = read.first_production_days(site_ids), since - LOOKED_BACK
    found = dict.fromkeys(site_ids, (Fallow(None, None, months), None))
    for asked, from_day in ((set(first), start), ({site_id for site_id, day in first.items() if day < start}, None)):
        asked = {site_id for site_id in asked if found[site_id][0].left is None}
        events = read.production_changes(asked, since=from_day) if asked else {}
        found |= {site_id: _until(events.get(site_id, []), months, operation) for site_id in asked}
    return found


@dataclass(frozen=True)
class TooEarly:
    """Production fish put on a site at sea that has not stood fallow: the site as it stood before them, and the day they
    came."""
    site: Site
    fallow: Fallow
    day: date


def too_early(operation, units):
    """[TooEarly] of the sea sites the written `operation` puts the first production fish on before their fallow is over;
    `units`: the units fish come into."""
    with sealing.system('the stock: the sites of the units fish come into'):
        sites = {unit.production_department.site_id: unit.production_department.site for unit in units
                 if unit.production_department.site_id is not None
                 and unit.production_department.site.type == Site.Type.SEA_CAGE}
    if not sites:
        return []
    day, found = read.day_counted(operation), []
    for site_id, (before, written) in _fallows(sites, platform.fallow_months(), day, operation.pk).items():
        # `written` None: no production fish more at the site, moved inside it or cleaner fish
        if written is not None and before.came is None and before.left is not None and written < before.free_from:
            found.append(TooEarly(sites[site_id], before, written))
    return found


def question(found):
    """The question of a TooEarly, its days said."""
    return ngettext(
        '%(site)s stands fallow until %(free)s: its last production fish left on %(left)s, and a site at sea stands without '
        'them for at least %(months)s month after each production cycle (akvakulturdriftsforskriften § 40). Tick the box '
        'below to put fish there anyway.',
        '%(site)s stands fallow until %(free)s: its last production fish left on %(left)s, and a site at sea stands without '
        'them for at least %(months)s months after each production cycle (akvakulturdriftsforskriften § 40). Tick the box '
        'below to put fish there anyway.', found.fallow.months) % {
        'site': found.site.name, 'free': shown_date(found.fallow.free_from), 'left': shown_date(found.fallow.left),
        'months': found.fallow.months}


def standing(sites):
    """{site id: Fallow, or None: not shown} of the sea sites among `sites`, as the person looking may read them: a day the
    whole site was empty tells of every unit of it, so with one whose fish they may not read (now, on the day the last
    fish left or on the day the present ones came) no day is said."""
    asked = [site.pk for site in sites if site.type == Site.Type.SEA_CAGE]
    if not asked:
        return {}
    found = {site_id: fallow for site_id, (fallow, _day) in
             _fallows(asked, platform.fallow_months(), min(site_today(site) for site in sites if site.pk in asked)).items()}
    shut = closed({site_id: (fallow.left, fallow.came) for site_id, fallow in found.items()})
    return {site_id: None if site_id in shut else fallow for site_id, fallow in found.items()}


def closed(days):
    """The ids of the sites among `days` ({site id: the days said of it}) whose days would tell the person looking of fish
    they may not read: in a unit withheld from them today, or in one that was on one of the days."""
    if not any(sealing.reach().hidden.values()):
        return set()
    with sealing.system('the stock: every unit of a site at sea, before a day of the site is said'):
        units = list(Tank.all_objects.filter(production_department__site__in=days).select_related('production_department'))
    site_of = {unit.pk: unit.production_department.site_id for unit in units}
    hidden = read.withheld(units) | {unit_id for unit_id, _day in sealing.hidden_places(StockMovement, [
        (unit_id, day) for unit_id, site_id in site_of.items() for day in days[site_id] if day is not None])}
    return {site_of[unit_id] for unit_id in hidden}
