"""Which cages of a site at sea are due a sea-lice count, and by which day (lakselusforskriften § 6): THE one rule. The weekly report
says from it which cages kept it from being ready (reports/compute/lice.py), the Sea-lice counts page which cages wait for their
count this week (`waiting`; the owner's suggestions, C8).

A cage that held salmonids is due a count 7 days after the last count of the fish in it, or after they came when they were never
counted; 14 days when the week's sea temperature at 3 m depth is below 4 °C, and 7 when that temperature is not known. A cage
emptied and restocked starts again. Fish that had left by the day their count fell due (harvested, culled or moved out before it)
owe none. Not counted either: broodstock below 4 °C, and a site whose every fish is planned for slaughter within 14 days of that
day. Whether a count fell due of fish that were taken over with an opening balance and not counted since is not known here.

Everything is read as whoever is looking may read it: the report reads as the system, the page leaves out a cage it cannot know
(farm.stock.read.partly_hidden)."""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count
from django.utils.translation import gettext as _

from core import sealing
from core.dates import week_start
from farm.models import HandlingPlanItem, LiceCount, Site, Species, Tank
from farm.models.harvest import PlanKind
from farm.models.site import zone_of
from farm.models.species import SALMONID_CODES
from farm.models.water_point import PointKind
from farm.stock import read as stock_read
from farm.stock.dates import shown_date, site_today
from farm.templatetags.stock import number
from farm.water import read as water

from . import lice

TEMPERATURE_DEPTH_M = Decimal(3)         # § 6: the sea temperature is measured at 3 m depth
WARM_DAYS, COLD_DAYS, COLD = 7, 14, Decimal(4)
SLAUGHTER_DAYS = 14
BROODSTOCK, SLAUGHTER = 'broodstock', 'slaughter'           # why a site whose cages are due owes no count
GAP, TAKEN_OVER = 'gap', 'taken over'                       # what is remarked of a cage


# ---- the sea temperature ------------------------------------------------------------------------------------
def depth_samples(site, first, last):
    """The live samples taken at 3 m depth on the site from the day `first` to `last`, on the site's clock: those of a depth point of
    a unit whose depth is 3 m (farm/water/read.py, the one reader of the water samples). A queryset of voided samples too; the sea
    temperature leaves them out."""
    zone = zone_of(site)
    since = datetime.combine(first, time.min, tzinfo=zone)
    before = datetime.combine(last + timedelta(days=1), time.min, tzinfo=zone)
    return water.samples_of(site=site, since=since, before=before).filter(
        point__kind=PointKind.DEPTH, point__depth_m=TEMPERATURE_DEPTH_M)


def sea_temperature(site, first, last):
    """(°C or None, the ids of the samples it is the mean of) of the live samples of these days that have a temperature."""
    found = [sample for sample in depth_samples(site, first, last) if not sample.is_deleted
             and sample.temperature_c is not None]
    if not found:
        return None, []
    return sum((sample.temperature_c for sample in found), Decimal(0)) / len(found), sorted(str(sample.pk) for sample in found)


# ---- which cages held salmonids ---------------------------------------------------------------------------
def salmonid_ids():
    return set(Species.all_objects.filter(official_code__in=SALMONID_CODES).values_list('pk', flat=True))


def of_species(batch_ids, species_ids):
    """The ids of those of the batches that are of one of the species, deleted batches too."""
    return {batch_id for batch_id, batch in stock_read.batches_of(batch_ids).items() if batch.species_id in species_ids}


def held(units, first, last, salmonids):
    """The ids of the cages that held salmonids on any day from `first` to `last`."""
    opening, closing, lines = stock_read.in_period(units, first, last)
    batches = of_species({line.batch_id for line in lines}, salmonids)
    found = {unit_id for stock in (opening, closing) for unit_id, unit_stock in stock.items()
             if any(share.batch.species_id in salmonids for share in unit_stock.shares)}
    return found | {line.unit_id for line in lines if line.count > 0 and line.batch_id in batches}


@dataclass(frozen=True)
class Stay:
    """Salmonids in a cage without a break (farm.stock.read.Presence.stays): what a lice count is of, and the next one is
    reckoned from. `counted`: the days they were counted up to the week's end, oldest first."""
    unit_id: object
    first: date             # the first day they were in the cage
    last: date              # the last; None while they are
    taken_over: bool        # they came with an opening balance: the farm had them before its records began here
    counted: tuple


def stays(cages, first, last, salmonids):
    """The stays of salmonids in the `cages` (unit ids) that touch the days from `first` to `last`. Their first day is the ledger's
    (an opening balance: the day it was taken over, never its batch's stocking date, which is before the book had any fish). A cage
    can have two in a week: its fish left and others came. A count on the day fish left is of them, although others came that day."""
    presence = stock_read.Presence.of_units(cages)
    batches = of_species({batch_id for _unit_id, batch_id in presence.timelines}, salmonids)
    openings = set(stock_read.live_lines().filter(unit_id__in=cages, operation__opening_balance__isnull=False)
                   .values_list('unit_id', 'operation__date'))
    counted = {}
    for unit_id, day in LiceCount.objects.filter(unit__in=cages, date__lte=last).order_by('date').values_list('unit_id', 'date'):
        counted.setdefault(unit_id, []).append(day)
    found = []
    for unit_id in cages:
        for came, stayed in presence.stays(unit_id, batches):
            left = stayed + timedelta(days=1) if stayed is not None else None       # the day they left
            if came <= last and (left is None or left >= first):
                found.append(Stay(unit_id, came, stayed, (unit_id, came) in openings, tuple(
                    day for day in counted.get(unit_id, ()) if came <= day and (left is None or day <= left))))
    return found


# ---- due ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Due:
    """What § 6 asks of a site's cages in a week."""
    interval: timedelta
    on: dict = field(default_factory=dict)          # {unit id: the day its count falls due}: the cages not counted in the week
    counted: dict = field(default_factory=dict)     # {unit id: the last count of the fish in it before the week}, of the same
    remarks: tuple = ()     # (GAP, unit id, the week's first count, the one before) or (TAKEN_OVER, unit id, the day they came, None)
    exception: str = ''     # why no count is owed although cages are due

    @property
    def unknown(self):
        return any(kind == TAKEN_OVER for kind, *_rest in self.remarks)

    def excepted(self):
        """The exception in words; '' for broodstock, which the report files without a word."""
        return _('Every fish of the site is planned for slaughter within %(days)d days of the day the count fell due: no count is '
                 'needed (lakselusforskriften § 6).') % {'days': SLAUGHTER_DAYS} if self.exception == SLAUGHTER else ''


def of_site(site, units, cages, first, last, temperature, salmonids):
    """The Due of `site` in the week from `first` to `last`: of its `units` those in `cages` (ids) held salmonids (`held`)."""
    interval = timedelta(days=COLD_DAYS if temperature is not None and temperature < COLD else WARM_DAYS)
    codes = {unit.pk: unit.code for unit in units}
    due, counted, remarks = {}, {}, []
    for stay in sorted(stays(cages, first, last, salmonids), key=lambda stay: (codes[stay.unit_id], stay.first)):
        before = [day for day in stay.counted if day < first]
        in_week = [day for day in stay.counted if day >= first]
        if in_week:
            if before and in_week[0] - before[-1] > interval:
                remarks.append((GAP, stay.unit_id, in_week[0], before[-1]))
            continue
        day = (before[-1] if before else stay.first) + interval
        if day <= last:
            if stay.last is None or day <= stay.last:
                due[stay.unit_id] = day         # one a cage: a second stay's falls due 7 days after it began, past the week
                counted[stay.unit_id] = before[-1] if before else None
        elif stay.taken_over and not before:
            remarks.append((TAKEN_OVER, stay.unit_id, stay.first, None))
    exception = ''
    if due and site.production_form == Site.ProductionForm.STAMFISK and temperature is not None and temperature < COLD:
        exception = BROODSTOCK
    elif due and _all_to_be_slaughtered(units, cages, due, last):
        exception = SLAUGHTER
    return Due(interval, due, counted, tuple(remarks), exception)


def _all_to_be_slaughtered(units, cages, due, last):
    """Whether every cage with salmonids has a harvest planned that covers its production fish (cleaner fish are not
    harvested) within 14 days of the day its count fell due (of the week's end for a cage that was not due), the fish
    being those it held that day. A plan counts when it is not cancelled, whether still open or already recorded as a
    harvest: the exception does not lapse when the fish are slaughtered, and a plan whose harvest was voided is open
    again (HandlingPlanItem.done)."""
    fish_on = {day: {unit_id: unit_stock.count for unit_id, unit_stock in stock_read.stock_on(units, day).items()}
               for day in {*due.values(), last}}
    fish = {unit_id: fish_on[due.get(unit_id, last)].get(unit_id, 0) for unit_id in cages}
    planned = {}
    items = HandlingPlanItem.objects.filter(kind=PlanKind.HARVEST, unit__in=cages, cancelled_reason='')
    for item in items.select_related('operation'):
        reference = due.get(item.unit_id, last)
        if item.done and item.date <= reference:
            continue                    # taken out before: its fish are not among those counted that day
        if item.date <= reference + timedelta(days=SLAUGHTER_DAYS):
            planned[item.unit_id] = planned.get(item.unit_id, 0) + (item.planned_count or 0)
    return any(fish.values()) and all(planned.get(unit_id, 0) >= fish[unit_id] for unit_id in cages)


# ---- this week, for the page ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Waiting:
    """A cage that waits for its count this week."""
    unit: Tank
    counted: date           # the last count of the fish in it; None: they were never counted here
    by: date                # the day the count falls due; None: not known, its fish were taken over (`why`)
    overdue: bool = False
    why: str = ''


@dataclass(frozen=True)
class SiteWeek:
    """The counts a site at sea owes this week, as things stand today."""
    site: Site
    rows: tuple             # Waiting, the longest due first
    lines: tuple            # that none waits, what its days were reckoned by, why no count is owed, what is not known


def _hidden_counts(sites):
    """The ids of the units of these sites with a live count the person looking may not read: that nothing is recorded in them would
    be said of a cage its own trial's team counted. Empty, with no statement, when no confidential work is hidden from them."""
    if not any(sealing.reach().hidden.values()):
        return set()

    def by_unit():
        return dict(LiceCount.objects.filter(unit__production_department__site__in=sites).order_by().values('unit_id')
                    .annotate(found=Count('id')).values_list('unit_id', 'found'))
    seen = by_unit()
    with sealing.system('the lice counts due: which units have a count the person looking may not read'):
        return {unit_id for unit_id, found in by_unit().items() if seen.get(unit_id) != found}


def this_week(sites):
    """[SiteWeek] of those of the sites that are at sea and hold salmonids this week, on each site's own clock. A cage of which the
    person looking may not read everything is left out, as a day worked out from some of it is a wrong day; and then it is not said
    that every fish is planned for slaughter."""
    sites = [site for site in sites if lice.at_sea(site)]
    if not sites:
        return []
    salmonids = salmonid_ids()
    uncoded = {species.pk for species in Species.all_objects.filter(official_code='') if not species.is_cleaner_fish}
    hidden = stock_read.partly_hidden([site.pk for site in sites]) | _hidden_counts(sites)
    units = {site.pk: [] for site in sites}
    for unit in Tank.objects.filter(production_department__site__in=sites).select_related('production_department__site').order_by(
            'code'):
        units[unit.production_department.site_id].append(unit)
    found = []
    for site in sites:
        shown = {unit.pk: unit for unit in units[site.pk] if unit.pk not in hidden}
        today = site_today(site)
        first = week_start(*today.isocalendar()[:2])
        last = first + timedelta(days=6)
        rows, lines = (), []
        cages = held(shown.values(), first, last, salmonids) if shown else set()
        if cages:
            temperature, _samples = sea_temperature(site, first, last)
            due = of_site(site, shown.values(), cages, first, last, temperature, salmonids)
            if due.exception == BROODSTOCK:
                said = _('Broodstock is not counted below 4 °C (lakselusforskriften § 6).')
            elif due.exception == SLAUGHTER and len(shown) == len(units[site.pk]):
                said = due.excepted()
            else:
                rows, said = _waiting(due, shown, today), _reckoned(due, temperature)
            lines.append(f'{site.name}: {said}' if rows else
                         _('%(site)s: no unit waits for a count this week. %(said)s') % {'site': site.name, 'said': said})
        unknown = held(shown.values(), first, last, uncoded) if shown and uncoded else set()
        if unknown:
            lines.append(_('%(site)s: whether %(units)s wait for a count is not known, as the species of their fish has no official '
                           'code (Reference data › Species).') % {
                'site': site.name, 'units': ', '.join(sorted(shown[unit_id].code for unit_id in unknown))})
        if lines:
            found.append(SiteWeek(site, rows, tuple(lines)))
    return found


def _waiting(due, units, today):
    rows = [Waiting(units[unit_id], due.counted[unit_id], by, overdue=by < today) for unit_id, by in due.on.items()]
    rows += [Waiting(units[unit_id], None, None, why=taken_over(units[unit_id], came))
             for kind, unit_id, came, _before in due.remarks if kind == TAKEN_OVER]
    return tuple(sorted(rows, key=lambda row: (row.by or date.max, row.unit.code)))


def _reckoned(due, temperature):
    if temperature is None:
        return _('Counted at least every %(days)d days (lakselusforskriften § 6); no sea temperature at 3 m depth is recorded this week, and '
                 'only below 4 °C is it every %(cold)d.') % {'days': due.interval.days, 'cold': COLD_DAYS}
    return _('Counted at least every %(days)d days (lakselusforskriften § 6), at this week’s %(temperature)s °C at 3 m depth.') % {
        'days': due.interval.days, 'temperature': number(temperature, 1)}


def taken_over(unit, came):
    """What is said of a cage whose fish were taken over and not counted since."""
    return _('The fish in %(unit)s were taken over on %(date)s (an opening balance) and have not been counted since. Counts taken '
             'before that day are not in the system, so whether one fell due in this week is not known here: check it.') % {
        'unit': unit.code, 'date': shown_date(came)}
