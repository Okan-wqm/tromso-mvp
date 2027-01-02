"""Reading an experiment: the one definition of what belongs to the trial, and what the other pages and checks ask of
the placements. Pure reads; every figure of the farm is read through the farm's own reads (farm/stock/read.py,
farm/feeding/read.py) over the days a placement gives, never copied, and the queries do not grow with the tanks.

- `cells(experiment)`: the single definition of what belongs to the trial: each live placement with its replicate and
  group, in the order of the design. Everything that asks "which tank, which days, which replicate" (the overview, the
  checks, the dataset to come) asks here.
- `booked(unit_ids, first, last)`: the experiments that hold these tanks on some of those days, drafts included (a
  draft reserves its tanks);
- `placements(unit_ids, day)`: the cell each tank is in on a day, at most one (the exclusion constraint), for whoever
  asks which experiment a tank is in (a lock, a badge);
- `overview(experiment)`: per replicate its tanks, the batches of the species that were in them on its days, fish and
  biomass now, survival over the days and the feed conversion over the days: every figure through the farm's own reads,
  bounded by the placement's days, with no "since stocking" figure beside them;
- `data(experiment)`: per tank its days and the feeding records of them, for the Data tab;
- `daily(experiment)`: per tank and day the fish and their estimated biomass, for the raw data;
- `chips(units, user)`: the placement registry's provider (farm/placements.py): each unit's experiment, group and replicate
  on its site's today, for those who may read experiments;
- `shares_ending(user)`: the shares of the experiments a person leads that end soon, for that lead alone;
- `withdrawal_sign(experiment)`: what its team is told of the withdrawal sign at the site, which nobody else is told of;
- `deviations(experiment)`: what happened on the days of the placements that the design did not say (a batch that came in,
  fish moved between replicates or out of the trial, a feed on no band of the diet, a ration that does not follow the diet):
  derived from the farm's own records, never stored, never blocking."""
import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from django.db.models import DateTimeField, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _, ngettext

from core import platform, sealing
from core.people import person_name
from core.text import capfirst
from farm import placements as farm_placements
from farm.feeding import read as feeding_read
from farm.feeding.fold import LOST
from farm.health import sign
from farm.models import Batch, Feed, FeedingRecord, ProtocolBand, System, Tank
from farm.models.feeding import FeedTarget
from farm.models.stock import AdjustmentReason, MovementKind
from farm.stock import read as stock_read
from farm.stock.dates import start_of
from farm.stock.survival import as_sample
from farm.templatetags.feeding import amount

from . import sealing as experiments_sealing
from .models import (
    ExperimentGroup, ExperimentShare, FactorKind, GroupLevel, Member, Replicate, ReplicateSystem, ReplicateUnit, Status,
)

ONE_DAY = timedelta(days=1)
# How many tanks `daily` asks the feeding's walk for at once. Memory, not a rule of the farm: a tank's days are dropped before
# the next tanks are read (24 tanks over two years at once took a server's worker half a gigabyte).
TANKS_AT_ONCE = 4
NO_FISH = (0, Decimal(0))       # TankDay's figures of a day without fish of the experiment's species


@dataclass(frozen=True)
class Cell:
    """A tank in a replicate of a group, on the days it is booked to it (both included, on the site's clock)."""
    replicate: Replicate
    group: ExperimentGroup
    unit: object
    first: date
    last: date
    id: object = None                 # the placement's own id (a tank is released or replaced by it)
    left: str = ''                    # why it left before its last booked day, as typed (Release, Replace, End); '' otherwise


def cells(experiment):
    """The live placements of an experiment as cells, by group position, replicate number and first day."""
    placements = (ReplicateUnit.objects.filter(replicate__group__experiment=experiment,
                                               replicate__is_deleted=False, replicate__group__is_deleted=False)
                  .select_related('replicate__group', 'unit__production_department__site', 'unit__system')
                  .order_by('replicate__group__position', 'replicate__group__name', 'replicate__number', 'from_on',
                            'unit__code'))
    return [Cell(placement.replicate, placement.replicate.group, placement.unit, placement.from_on,
                 placement.until_on, placement.pk, placement.left_reason) for placement in placements]


def booked(unit_ids, first, last, exclude=None, model=None, key='unit_id'):
    """{unit id: (first day, last day)} of the booking that holds each tank on some day from `first` to `last` (both
    included) for an experiment other than `exclude`; one booking a tank (the exclusion constraint allows no more).
    Read as the system: a booking by an experiment the person may not read still holds the tank, and is said with its
    days only, never with the experiment (the same answer whoever holds it). `model`, `key`: the system bookings."""
    model = model or ReplicateUnit
    found = {}
    with sealing.system('the booking check'):
        rows = model.objects.filter(**{f'{key}__in': list(ids_of(unit_ids))}, from_on__lte=last, until_on__gte=first)
        if exclude is not None:
            rows = rows.exclude(replicate__group__experiment=exclude)
        for row_key, from_on, until_on in rows.order_by('from_on').values_list(key, 'from_on', 'until_on'):
            found.setdefault(row_key, (from_on, until_on))
    return found


def booked_systems(system_ids, first, last, exclude=None):
    """{system id: (first day, last day)}: `booked` for whole systems."""
    return booked(system_ids, first, last, exclude, model=ReplicateSystem, key='system_id')


def ids_of(items):
    return [getattr(item, 'pk', item) for item in items]


def system_booked_until(system_ids, below=False):
    """The last day of the bookings that hold any of these systems, or one above it (with `below`, one below it too), from its
    site's today on: when a tank may join or leave it, a system be put under another (the triggers of migration 0004,
    whose question this is). None when no booking does. Read as the system, as `booked`: the day, never which work."""
    with sealing.system('the bookings that hold a system'):
        parents = dict(System.objects.values_list('pk', 'parent_id'))
        wanted, ahead = set(), list(system_ids)
        while ahead:
            pk = ahead.pop()
            if pk is not None and pk not in wanted:
                wanted.add(pk)
                ahead.append(parents.get(pk))
        ahead = list(system_ids) if below else []
        while ahead:
            pk = ahead.pop()
            nested = [each for each, parent in parents.items() if parent == pk and each not in wanted]
            wanted.update(nested)
            ahead += nested
        return max((booking.until_on for booking in ReplicateSystem.objects.filter(
            system__in=wanted, replicate__is_deleted=False, replicate__group__is_deleted=False,
            replicate__group__experiment__is_deleted=False).select_related('system__site')
            if booking.until_on >= experiments_sealing.today(booking.system.site)), default=None)


def booked_text(code, days):
    """The one sentence a booking by another experiment is said with: the tank or system and the days, never which
    experiment (it may be one the person may not read)."""
    return _('%(code)s is booked by another experiment from %(first)s to %(last)s.') % {
        'code': code, 'first': date_format(days[0], 'DATE_FORMAT'), 'last': date_format(days[1], 'DATE_FORMAT')}


def error_df(experiment):
    """The error degrees of freedom the design leaves: its replicates less its groups (pooled over the groups)."""
    groups = ExperimentGroup.objects.filter(experiment=experiment)
    replicates = Replicate.objects.filter(group__in=groups).count()
    return replicates - groups.count()


def placements(unit_ids, day):
    """{unit id: Cell}: the placement each tank has on `day` (both ends included), if any: the exclusion constraint allows
    at most one live placement of a tank on a day."""
    rows = (ReplicateUnit.objects.filter(unit_id__in=list(unit_ids), from_on__lte=day, until_on__gte=day,
                                         replicate__is_deleted=False, replicate__group__is_deleted=False,
                                         replicate__group__experiment__is_deleted=False)
            .select_related('replicate__group__experiment', 'unit'))
    return {row.unit_id: Cell(row.replicate, row.replicate.group, row.unit, row.from_on, row.until_on, row.pk)
            for row in rows}


def progress(experiment, today):
    """Where the experiment is in its days, as (phase, day, total, days): 'before' with the days to go until day 0, 'during'
    with the day (0 is the baseline weighing; the total is the duration), 'after' with the days since the final weighing;
    None without a day 0."""
    if experiment.starts_on is None:
        return None
    end = experiment.starts_on + timedelta(days=experiment.duration_days)
    if today < experiment.starts_on:
        return ('before', None, experiment.duration_days, (experiment.starts_on - today).days)
    if today > end:
        return ('after', None, experiment.duration_days, (today - end).days)
    return ('during', (today - experiment.starts_on).days, experiment.duration_days, None)


@dataclass
class ReplicateFigures:
    """One replicate of the overview: where it stands, what was in it, and its figures over its days (None where a read
    has none: a draft has no figures, a tank without fish no biomass; a dash says why for the conversion)."""
    group: ExperimentGroup
    replicate: Replicate
    cells: list
    batches: list = field(default_factory=list)
    fish: int = None                  # in its tanks now (while it runs)
    biomass_kg: Decimal = None
    survival: Decimal = None          # % that lived through its days (`_survive`), and why there is none:
    no_survival: str = ''
    died: int = 0                     # what became of its fish since its first day: lost, by how they were lost
    culled: int = 0
    missing: int = 0
    came_in: int = 0                  # from outside the replicate, and alive out of it
    left_alive: int = 0
    sampled: int = 0                  # taken as samples: they left the trial too, and are no loss (farm.stock.survival)
    conversion: object = None         # feeding.read.Conversion over its windows
    gap: list = field(default_factory=list)    # tanks left out of the conversion: no measured point at a move
    unmeasured: str = ''                       # why there is no conversion when a tank's last day has no weighing

    @property
    def tanks(self):
        return [cell.unit for cell in self.cells]

    @property
    def losses(self):
        """How its fish were lost, said under the survival: "20 died, 5 culled"; '' when none was."""
        said = [(self.died, ngettext('%(count)s died', '%(count)s died', self.died)),
                (self.culled, ngettext('%(count)s culled', '%(count)s culled', self.culled)),
                (self.missing, ngettext('%(count)s missing', '%(count)s missing', self.missing))]
        return _counted(said)

    @property
    def moves(self):
        """The fish that came in, left alive and were taken as samples since its first day, said under the survival; '' when
        none did."""
        said = [(self.came_in, ngettext('%(count)s fish came in', '%(count)s fish came in', self.came_in)),
                (self.left_alive, ngettext('%(count)s fish left alive', '%(count)s fish left alive', self.left_alive)),
                (self.sampled, ngettext('%(count)s taken as a sample', '%(count)s taken as samples', self.sampled))]
        return _counted(said)

    @property
    def gain_kg(self):
        """The biomass gain its conversion is made of; None when there is no window to read one from, or fish were moved
        unweighed in it (Conversion.why_no_biological says which)."""
        known = self.conversion is not None and self.conversion.windows and not self.conversion.moved_unweighed
        return self.conversion.gain_kg if known else None


def _counted(said):
    return ', '.join(text % {'count': number_format(count, 0, force_grouping=True)} for count, text in said if count)


def overview(experiment, today=None):
    """[ReplicateFigures] of an experiment, in the order of its design, every one a slot (a replicate without a tank has
    none of the rest). The queries do not grow with the tanks: the placements, the batches that were in them (of the
    species: cleaner fish never count), the fish now, the losses over the days and one walk of the feeding per distinct
    window. The figures of a draft are not read (nothing has started); a closed experiment shows no "now". Over the days
    means the placement's: the conversion from its first day to the latest weighing, or, once its last day has come (or
    the experiment closed), to the weighing of that day; the survival from the end of its first day, of the fish that
    were there day by day (`_survive`)."""
    today = today or experiments_sealing.today(experiment.site)
    groups = list(ExperimentGroup.objects.filter(experiment=experiment).order_by('position', 'name'))
    replicates = list(Replicate.objects.filter(group__in=groups).order_by('number'))
    by_replicate = {}
    for cell in cells(experiment):
        by_replicate.setdefault(cell.replicate.pk, []).append(cell)
    rows = [ReplicateFigures(group, replicate, by_replicate.get(replicate.pk, []))
            for group in groups for replicate in replicates if replicate.group_id == group.pk]
    if experiment.status == Status.DRAFT or not by_replicate:
        for row in rows:
            row.conversion = feeding_read.Conversion([])
        return rows
    units = {cell.unit.pk: cell.unit for row in rows for cell in row.cells}
    # the days of its tanks alone: a tank had other fish for years before it, and after
    first, last = min(cell.first for row in rows for cell in row.cells), max(cell.last for row in rows for cell in row.cells)
    presence = stock_read.Presence.of_units(list(units), first, last, since=first)
    found = {batch_id for unit_id in units for batch_id in presence.batches.get(unit_id, ())}
    batches = Batch.all_objects.select_related('species').in_bulk(found)
    mine = {pk for pk, batch in batches.items() if batch.species_id == experiment.species_id}
    for row in rows:
        seen = {}
        for cell in row.cells:
            for batch_id in presence.batches.get(cell.unit.pk, ()):
                if batch_id in mine and presence.present_between(cell.unit.pk, batch_id, cell.first, cell.last):
                    seen[batch_id] = batches[batch_id]
        row.batches = sorted(seen.values(), key=lambda batch: batch.code)
    _stock_now(experiment, rows, units, today)
    _survival(rows, units, mine, presence, today)
    _conversion(rows, today, experiment.status == Status.CLOSED)
    return rows


def _stock_now(experiment, rows, units, today):
    """The fish and the biomass in each replicate's tanks now, of its own batches, for a running experiment."""
    if experiment.status != Status.RUNNING:
        return
    stock = stock_read.stock_of(list(units.values()))
    for row in rows:
        own = {batch.pk for batch in row.batches}
        fish, grams, live = 0, Decimal(0), False
        for cell in row.cells:
            if not cell.first <= today <= cell.last:
                continue
            live = True
            unit_stock = stock.get(cell.unit.pk)
            for share in unit_stock.shares if unit_stock else ():
                if share.batch.pk in own:
                    fish, grams = fish + share.count, grams + share.grams
        if live:
            row.fish, row.biomass_kg = fish, grams / 1000


@dataclass
class _DayOfFish:
    """What one day did to the fish of a replicate: those that had gone with a tank whose last day was the day before, those
    that came in from outside, those lost, and those that left alive or as samples."""
    gone: int = 0
    came: int = 0
    lost: int = 0
    left: int = 0


def _survival(rows, units, mine, presence, today):
    """Each replicate's survival over its days and what became of its fish (`_survive`), from one query of the stock lines
    of every tank."""
    first = min(cell.first for row in rows for cell in row.cells)
    last = min(max(cell.last for row in rows for cell in row.cells), today)
    stored = list(stock_read.live_lines().filter(
        unit_id__in=list(units), batch_id__in=mine, operation__date__gte=first,
        operation__date__lte=last).exclude(count_delta=0).order_by('operation__date', 'operation__created_at', 'pk')
        .values_list('unit_id', 'batch_id', 'operation_id', 'pair', 'operation__date', 'kind', 'reason', 'count_delta'))
    ends = {}                          # (transfer, pair) -> its two units, or the one that is a tank of the experiment
    for unit_id, _batch, operation_id, pair, *_rest in stored:
        if pair is not None:
            ends.setdefault((operation_id, pair), []).append(unit_id)
    lines = {}
    for unit_id, batch_id, operation_id, pair, day, kind, reason, count in stored:
        both = list(ends.get((operation_id, pair), ()))
        other = None
        if len(both) == 2:
            both.remove(unit_id)
            other = both[0]
        lines.setdefault(unit_id, []).append((day, batch_id, other, kind, reason, count))
    for row in rows:
        if row.cells:
            _survive(row, lines, mine, presence, today)


def _survive(row, lines, mine, presence, today):
    """The survival of a replicate's fish: the product-limit estimate (Kaplan and Meier 1958) with entry after the start
    (Pollock, Winterstein, Bunck and Curtis 1989). From the end of the first day, day by day, the share of the fish there
    that day that were not lost on it (dead, culled, missing), multiplied. The fish there on a day are those of the day
    before and those that came in on it; fish that leave alive (moved out, harvested, delivered, or gone with a tank that
    left the replicate) are there on the day they leave and not after it: they are not dead, and nobody saw them to the
    end. Fish taken as samples leave so too (`as_sample`, the stock's own rule). So a figure is never below 0 %, fish that
    come late are not counted as if they had been there from the start, and while no fish move it is the plain share of the
    first day's fish still alive.

    A move between two tanks of the replicate changes nothing. The count corrections of a batch in a tank are taken
    together (`_net`): only what they leave short is missing. Worked out in fractions, so 98 % is 98 and not 97.99…."""
    began, end = min(cell.first for cell in row.cells), min(max(cell.last for cell in row.cells), today)
    if began > today:
        row.no_survival = _('Its first day has not come yet.')
        return
    own = {}
    for cell in row.cells:
        own.setdefault(cell.unit.pk, []).append(cell)
    days, handed_over = {}, 0

    def held(cell, day):
        return sum(presence.count_at_end(cell.unit.pk, batch_id, day)
                   for batch_id in presence.batches.get(cell.unit.pk, ()) if batch_id in mine)

    def of(day):
        return days.setdefault(day, _DayOfFish())

    def lose(kind, day, count):
        name = {MovementKind.MORTALITY: 'died', MovementKind.CULL: 'culled'}.get(kind, 'missing')
        setattr(row, name, getattr(row, name) + count)
        of(day).lost += count

    there = ever = sum(held(cell, began) for cell in row.cells if cell.first == began)
    for cell in row.cells:
        if cell.first > today:
            continue
        if cell.first > began:                          # the fish already in a tank that comes in
            of(cell.first).came += held(cell, cell.first - ONE_DAY)
        if cell.last < end:                             # a tank that leaves takes its fish with it, alive
            of(cell.last + ONE_DAY).gone += held(cell, cell.last)
        corrections = {}
        for day, batch_id, other, kind, reason, count in lines.get(cell.unit.pk, ()):
            if not max(cell.first, began + ONE_DAY) <= day <= min(cell.last, today):
                continue
            if any(each.first <= day <= each.last for each in own.get(other, ())):
                continue                                # inside the replicate
            if kind == MovementKind.ADJUSTMENT and reason == AdjustmentReason.COUNT_CORRECTION:
                _net(corrections.setdefault(batch_id, []), day, count)
                continue
            if count > 0:
                # out of the tank it replaces: those fish went with that tank (`gone`), and come back here
                handed_over += count if any(each.last < day for each in own.get(other, ())) else 0
                of(day).came += count
            elif as_sample(kind, reason):
                row.sampled -= count
                of(day).left -= count
            elif kind in LOST:
                lose(kind, day, -count)
            else:
                handed_over -= count if any(day < each.first <= today for each in own.get(other, ())) else 0
                of(day).left -= count
        for day, count in itertools.chain.from_iterable(corrections.values()):
            if count > 0:
                of(day).came += count                   # fish nobody knew of are there from the day they are found
            else:
                lose(MovementKind.ADJUSTMENT, day, -count)
    share = Fraction(1)
    for day in sorted(days):
        change = days[day]
        there += change.came - change.gone
        ever += change.came
        if there > 0:
            share *= 1 - Fraction(min(change.lost, there), there)
        there = max(there - change.lost - change.left, 0)
    # What went from a tank to its replacement left and came in only in the sum, never on the farm.
    row.came_in = max(sum(change.came for change in days.values()) - handed_over, 0)
    row.left_alive = max(sum(change.gone + change.left for change in days.values()) - handed_over - row.sampled, 0)
    if ever:
        row.survival = Decimal(100 * share.numerator) / Decimal(share.denominator)
    else:
        row.no_survival = _('No fish of the species have been in its tanks on their days.')


def _net(corrections, day, count):
    """Adds a count correction to those of its batch and tank before it ([(day, change)]), against the latest of the other
    sign first: a recount that puts back the fish an earlier one took away leaves neither of them, and what is left are
    changes of one sign, each on its day."""
    while count and corrections and (corrections[-1][1] > 0) != (count > 0):
        earlier, change = corrections.pop()
        if abs(change) > abs(count):
            count, day = change + count, earlier
            break
        count += change
    if count:
        corrections.append((day, count))


def window_end(cell, today, closed):
    """The last day a placement's conversion is read to: its own last day once that has come (or the experiment is
    closed), else None, the latest weighing."""
    return cell.last if closed or cell.last <= today else None


def _conversion(rows, today, closed):
    """Each replicate's feed conversion over its windows: `feeding.read.windows_in`, once per distinct window (usually
    one: the span), the windows of the tanks and batches of the replicate summed, as the figures page sums its own
    (`Conversion`: a ratio of sums)."""
    asked = {}
    for row in rows:
        for cell in row.cells:
            asked.setdefault((cell.first, window_end(cell, today, closed)), set()).add(cell.unit.pk)
    windows = {key: feeding_read.windows_in(sorted(unit_ids), *key) for key, unit_ids in asked.items()}
    for row in rows:
        own = {batch.pk for batch in row.batches}
        taken, gap = [], []
        for cell in row.cells:
            found = [window for (unit_id, batch_id), window in windows[(cell.first, window_end(cell, today, closed))]
                     .items() if unit_id == cell.unit.pk and batch_id in own]
            taken.extend(found)
            if not found and own and len(row.cells) > 1:
                gap.append(cell.unit.code)
        row.conversion = feeding_read.Conversion(taken)
        row.gap = gap if taken else []
        ended = next((cell for cell in row.cells if window_end(cell, today, closed) is not None), None)
        if not taken and own and ended is not None:
            row.unmeasured = _('%(tank)s has no weighing on %(day)s, its last day: the feed conversion is read from the weighing '
                               'of the first day to the weighing of the last.') % {
                'tank': ended.unit.code, 'day': date_format(ended.last, 'DATE_FORMAT')}


@dataclass
class TankData:
    """A tank of the experiment for the Data tab: its days and the feeding records of them."""
    cell: Cell
    records: int
    kilos: Decimal


def feed_target(experiment):
    """Whom the experiment's feeding records are for: the farm splits a unit's feed between its production fish and the cleaner
    fish beside them (the record's `target`), and the experiment's species says which of the two its fish are: the other
    kind's feeding is never the trial's."""
    return FeedTarget.CLEANER_FISH if experiment.species.is_cleaner_fish else FeedTarget.PRODUCTION


def data(experiment):
    """[TankData] of the experiment's tanks, in the order of the design: per placement its days and the feeding records
    of the tank on them (one read of the units' feeding, `feeding.read.feedings`: the count and the feed given)."""
    found = cells(experiment)
    if not found:
        return []
    target = feed_target(experiment)
    records = feeding_read.feedings({cell.unit.pk for cell in found}, since=min(cell.first for cell in found))
    result = []
    for cell in found:
        mine = [record for record in records if record.unit_id == cell.unit.pk and cell.first <= record.date <= cell.last
                and record.target == target]
        result.append(TankData(cell, len(mine), sum((record.amount_kg for record in mine), Decimal(0))))
    return result


# ---- deviations: what happened that the design did not say ------------------------------------------------------------
FOREIGN_BATCH, TRANSFER, FEED_OFF_BAND, RATION_OFF_DIET = 'foreign_batch', 'transfer', 'feed_off_band', 'ration_off_diet'


@dataclass(frozen=True)
class Deviation:
    """A fact of a running or finished experiment that the design did not say, read from the farm's own records on the days
    of a placement: derived, never stored, never blocking (a fish is never refused for a design): the one list the
    Overview shows and the end-of-trial report will quote. `code` names the rule, `about` tells two of a rule on one
    placement apart (a batch, a feed, a transfer)."""
    code: str
    cell: Cell
    first: date
    last: date
    text: str
    about: str = ''


def _days(first, last):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def _runs(days):
    """[(first, last)] of the runs of consecutive days in a sorted list."""
    runs = []
    for day in days:
        if runs and day - runs[-1][1] == timedelta(days=1):
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day, day))
    return runs


def _diet_protocols(experiment):
    """{group id: the feeding protocol of the group's diet level}: a group without a diet is not in it."""
    rows = (GroupLevel.objects.filter(experiment=experiment, factor__kind=FactorKind.DIET, level__protocol__isnull=False)
            .select_related('level__protocol'))
    return {row.group_id: row.level.protocol for row in rows}


@dataclass(frozen=True)
class TankDay:
    """A tank of the experiment at the end of a day of its placement: its fish of the experiment's species, and their biomass
    at the weight the pages estimate (farm.feeding.read.project: the weight last measured, `measured_on`, and what the feed
    since then grew). `blind_days`: the feeding days since then that gave no growth to read, for want of an expected FCR
    (the estimate is incomplete); `outside_days`: those fed outside the feeding table; `biomass_kg` None: no estimate, the
    feed since the weighing grew nothing anyone can say (`blind_days`), or they are cleaner fish beside other fish, which
    are not modelled."""
    cell: Cell
    day: date
    fish: int
    biomass_kg: Decimal = None
    measured_on: date = None
    blind_days: int = 0
    outside_days: int = 0


def daily(experiment, today=None):
    """[TankDay] of an experiment: every tank on every day of its placements that is over, in the order of its design; none
    for a draft (nothing has begun). The estimate of a day is the one the unit's drawer and the meal board show on it, never a
    second calculation."""
    if experiment.status == Status.DRAFT:
        return []
    yesterday = (today or experiments_sealing.today(experiment.site)) - ONE_DAY
    asked = [(cell, day) for cell in cells(experiment) for day in _days(cell.first, _until(cell, yesterday))]
    if not asked:
        return []
    units = sorted({cell.unit.pk for cell, _day in asked})
    days = {}
    for some in (units[at:at + TANKS_AT_ONCE] for at in range(0, len(units), TANKS_AT_ONCE)):
        found = feeding_read.project(some, [(cell.unit.pk, day) for cell, day in asked if cell.unit.pk in some]).days
        batches = stock_read.batches_of({share.batch_id for unit_day in found.values() for share in unit_day.shares})
        mine = {pk for pk, batch in batches.items() if batch.species_id == experiment.species_id}
        days.update({key: _tank_day(unit_day, mine) for key, unit_day in found.items()})
    return [TankDay(cell, day, *days.get((cell.unit.pk, day), NO_FISH)) for cell, day in asked]


def _tank_day(unit_day, mine):
    """The figures of a TankDay, from its fish on."""
    shares = [share for share in unit_day.shares if share.batch_id in mine]
    if not shares:
        return NO_FISH
    grown = all(share.measured_on is not None and not share.end.cleaner_fish and (share.fed_since_kg or not share.blind_days)
                for share in shares)
    return (sum(share.fish for share in shares),
            sum((share.biomass_kg for share in shares), Decimal(0)) if grown else None,
            min((share.measured_on for share in shares if share.measured_on), default=None),
            max(share.blind_days for share in shares), max(share.outside_days for share in shares))


def led(user):
    """The team rows that make `user` the lead of an experiment now (their window open): one an experiment."""
    return Member._base_manager.filter(experiments_sealing.live(), user=user, role=Member.Role.LEAD)


def shares_ending(user, experiment=None):
    """[ExperimentShare] `user` is told of as the lead: the live shares of the experiments they lead (or of `experiment`) that
    end within the days the platform owner set (core.platform.share_ending_days), the first to end first. A share renewed
    is a new row and the old one revoked, so it is said no more; nobody but the lead is told."""
    shares = ExperimentShare.objects.filter(
        experiments_sealing.live(), experiments_sealing.ending(platform.share_ending_days()), revoked_at__isnull=True,
        experiment__in=led(user).values('experiment'), experiment__is_deleted=False)
    if experiment is not None:
        shares = shares.filter(experiment=experiment)
    return list(shares.select_related('user', 'group', 'experiment__site').order_by('valid_until', 'pk'))


def withdrawal_sign(experiment):
    """(what the withdrawal sign of its site asks, whether it stands) when it is up to the trial's team, else None: nobody else is
    told of fish held in its tanks (farm/health/sign.py)."""
    found = sign.of_sites([experiment.site]).get(experiment.site_id)
    if found is None or not found.confidential.intersection(cell.unit.pk for cell in cells(experiment)):
        return None
    return found.said(), found.down is None


def deviations(experiment, today=None):
    """[Deviation] of an experiment over the days its placements have had (to today at the latest), in the order of its
    design; a draft has none (nothing has begun). The queries do not grow with the tanks.
    - `foreign_batch`: a batch of the experiment's species that is in a tank on some day of its placement and was not there on
      the placement's first day (a stocking, or a transfer in, since the tank came in). Cleaner fish never count;
    - `transfer`: fish moved between tanks of two replicates, or between a tank of the experiment and one that is not in it
      (a move inside one replicate, as a replacement makes, is not one);
    - `feed_off_band`: feed given to a tank on a day of its placement that is on no band of its group's protocol;
    - `ration_off_diet`: the farm's own rule (`ration.Policy.resolve`) gives a batch in a tank another protocol than the
      diet of its group, or none, on some day: a protocol assigned to the batch in the unit beats the unit's, or the diet's
      own row is gone."""
    if experiment.status == Status.DRAFT:
        return []
    today = today or experiments_sealing.today(experiment.site)
    placed = [cell for cell in cells(experiment) if cell.first <= today]
    if not placed:
        return []
    order = {cell.id: index for index, cell in enumerate(placed)}
    units = {cell.unit.pk: cell.unit for cell in placed}
    first = min(cell.first for cell in placed)
    presence = stock_read.Presence.of_units(list(units), first, max(cell.last for cell in placed), since=first)
    batches = Batch.all_objects.in_bulk({batch_id for unit_id in units for batch_id in presence.batches.get(unit_id, ())})
    mine = {pk for pk, batch in batches.items() if batch.species_id == experiment.species_id}
    protocols = _diet_protocols(experiment)
    found = (_foreign_batches(placed, presence, batches, mine, today) + _transfers(placed, today)
             + _feed_off_band(placed, protocols, today, feed_target(experiment))
             + _ration_off_diet(placed, protocols, presence, mine, units, today))
    return sorted(found, key=lambda item: (order[item.cell.id], item.first, item.code, item.about))


def _until(cell, today):
    return min(cell.last, today)


def _foreign_batches(placed, presence, batches, mine, today):
    found = []
    for cell in placed:
        unit_id = cell.unit.pk
        for batch_id in sorted(presence.batches.get(unit_id, ()), key=lambda pk: batches[pk].code):
            if batch_id not in mine or presence.present(unit_id, batch_id, cell.first):
                continue
            days = [day for day in _days(cell.first, _until(cell, today)) if presence.present(unit_id, batch_id, day)]
            if days:
                found.append(Deviation(FOREIGN_BATCH, cell, days[0], days[-1], _(
                    'Batch %(batch)s was in %(tank)s, though it was not there on the first day of the tank in the '
                    'experiment.') % {'batch': batches[batch_id].code, 'tank': cell.unit.code}, batches[batch_id].code))
    return found


def _at_a_move(cell, day):
    """Whether `day` is one on which a tank's fish go to its replacement or come from the tank it replaces: a day of the
    placement, the day after its last (the new tank's first day) or the day before its first (the old tank's last)."""
    return cell.first - ONE_DAY <= day <= cell.last + ONE_DAY


def _transfers(placed, today):
    by_unit = {}
    for cell in placed:
        by_unit.setdefault(cell.unit.pk, []).append(cell)
    kinds = (MovementKind.TRANSFER_OUT, MovementKind.TRANSFER_IN)
    touching = (stock_read.live_lines().filter(kind__in=kinds, unit_id__in=list(by_unit),
                                               operation__date__gte=min(cell.first for cell in placed),
                                               operation__date__lte=today).values('operation_id'))
    lines = (stock_read.live_lines().filter(kind__in=kinds, operation_id__in=touching)
             .values_list('operation_id', 'pair', 'operation__date', 'unit_id', 'kind', 'count_delta'))
    moves = {}
    for operation_id, pair, day, unit_id, kind, delta in lines:
        move = moves.setdefault((operation_id, pair), {'day': day, 'fish': 0})
        if kind == MovementKind.TRANSFER_OUT:
            move['out'], move['fish'] = unit_id, move['fish'] + abs(delta)
        else:
            move['into'] = unit_id
    codes = dict(Tank.all_objects.filter(pk__in={unit_id for move in moves.values() for unit_id in
                                                 (move.get('out'), move.get('into'))}).values_list('pk', 'code'))
    found = []
    for (operation_id, pair), move in moves.items():
        if 'out' not in move or 'into' not in move:
            continue
        day, ends = move['day'], (move['out'], move['into'])
        cover = {unit_id: next((cell for cell in by_unit.get(unit_id, ()) if cell.first <= day <= cell.last), None)
                 for unit_id in ends}
        if not any(cover.values()):
            continue                                              # neither tank was in the experiment that day
        left, entered = ({cell.replicate.pk for cell in by_unit.get(unit_id, ()) if _at_a_move(cell, day)} for unit_id in ends)
        if left & entered:
            continue                                              # inside one replicate: a replacement's move
        values = {'fish': move['fish'], 'out': codes[ends[0]], 'into': codes[ends[1]],
                  'day': date_format(day, 'DATE_FORMAT')}
        outsider = next((unit_id for unit_id in ends if cover[unit_id] is None), None)
        if outsider is not None:
            values['tank'] = codes[outsider]
            text = (_('%(fish)s fish were moved from %(out)s to %(into)s on %(day)s, and %(tank)s was not in the experiment '
                      'that day.') if outsider in by_unit else
                    _('%(fish)s fish were moved from %(out)s to %(into)s on %(day)s, and %(tank)s is not a tank of the '
                      'experiment.')) % values
        else:
            text = _('%(fish)s fish were moved from %(out)s to %(into)s on %(day)s, between two replicates.') % values
        found.append(Deviation(TRANSFER, cover[ends[0]] or cover[ends[1]], day, day, text, f'{operation_id}/{pair}'))
    return found


def _feed_off_band(placed, protocols, today, target):
    diet = [cell for cell in placed if cell.group.pk in protocols]
    if not diet:
        return []
    bands = {}
    for protocol_id, feed_id in ProtocolBand.objects.filter(
            protocol_id__in={protocol.pk for protocol in protocols.values()}).values_list('protocol_id', 'feed_id'):
        bands.setdefault(protocol_id, set()).add(feed_id)
    given = {}
    for unit_id, day, feed_id, kilos in (
            FeedingRecord.objects.filter(unit_id__in={cell.unit.pk for cell in diet},
                                         date__gte=min(cell.first for cell in diet), date__lte=today, target=target)
            .order_by().values_list('unit_id', 'date', 'feed_id', 'amount_kg')):
        given.setdefault(unit_id, []).append((day, feed_id, kilos))
    feeds = Feed.all_objects.in_bulk({feed_id for rows in given.values() for _day, feed_id, _kilos in rows})
    found = []
    for cell in diet:
        protocol = protocols[cell.group.pk]
        off = {}
        for day, feed_id, kilos in given.get(cell.unit.pk, ()):
            if cell.first <= day <= _until(cell, today) and feed_id not in bands.get(protocol.pk, ()):
                off.setdefault(feed_id, []).append((day, kilos))
        for feed_id, rows in sorted(off.items(), key=lambda item: feeds[item[0]].name):
            days = sorted(day for day, _kilos in rows)
            found.append(Deviation(FEED_OFF_BAND, cell, days[0], days[-1], ngettext(
                '%(tank)s was fed %(feed)s (%(count)s feeding, %(kilos)s kg), which is on no band of %(protocol)s.',
                '%(tank)s was fed %(feed)s (%(count)s feedings, %(kilos)s kg), which is on no band of %(protocol)s.',
                len(rows)) % {
                'tank': cell.unit.code, 'feed': feeds[feed_id].name, 'count': len(rows),
                'kilos': amount(sum((kilos for _day, kilos in rows), Decimal(0))),          # 0.02, never 0.0 for a small tank
                'protocol': protocol.name}, feeds[feed_id].name))
    return found


def _ration_off_diet(placed, protocols, presence, mine, units, today):
    diet = [cell for cell in placed if cell.group.pk in protocols]
    if not diet:
        return []
    # As stored: the days asked are the experiment's own, and another's cell on the tank today must not hide from its team the
    # row that fed them then ("No feeding protocol reaches …", EXP-LATE-1). What is asked of it is what its own fish, those
    # the person reads (`presence`), were fed by.
    with sealing.system('an experiment’s ration check: the tables its own tanks were fed by on its own days'):
        policy = feeding_read.policy({cell.unit.pk: units[cell.unit.pk] for cell in diet}, mine,
                                     min(cell.first for cell in diet), timezone.now())
    found = []
    for cell in diet:
        wanted, unit_id, off = protocols[cell.group.pk], cell.unit.pk, {}
        for batch_id in presence.batches.get(unit_id, ()):
            if batch_id not in mine:
                continue
            for day in _days(cell.first, _until(cell, today)):
                if presence.present(unit_id, batch_id, day):
                    row = policy.resolve(unit_id, batch_id, day)[0]
                    if row is None or row.protocol_id != wanted.pk:
                        off.setdefault(row.protocol.name if row is not None else '', []).append(day)
        for actual, days in sorted(off.items()):
            for first, last in _runs(sorted(set(days))):
                values = {'tank': cell.unit.code, 'protocol': wanted.name, 'first': date_format(first, 'DATE_FORMAT'),
                          'last': date_format(last, 'DATE_FORMAT'), 'actual': actual}
                text = (_('The ration of %(tank)s follows %(actual)s, though %(protocol)s is the diet of its group, from '
                         '%(first)s to %(last)s.') if actual else
                        _('No feeding protocol reaches %(tank)s, though %(protocol)s is the diet of its group, from '
                          '%(first)s to %(last)s.'))
                found.append(Deviation(RATION_OFF_DIET, cell, first, last, text % values, actual))
    return found


# ---- a tank that leaves: what stays in it, and what opens ------------------------------------------------------------
@dataclass
class Leaving:
    """What the Release, Replace and End dialogs say before a tank leaves the experiment (D-5): the fish that stay in it
    ([(tank code, fish, batch code)]), and, of a confidential experiment, the records on it dated today or later
    ([(kind, how many, their titles)]): those after its last day are the farm's, and read by everyone who may read it."""
    fish: list
    records: list
    confidential: bool


def leaving(experiment, rows):
    """`Leaving` of the placements `rows`, read as the person who looks (one of the team). The records are found where the
    seal finds them (core.sealing.registry: every model that lies on a unit or a system on a day), so a record of a new kind
    is counted with no line here; the team reads its tanks' figures without the farm's rights (F-168), so every kind is said.
    A system booked whole counts when no other tank of it stays: its booking ends with this one
    (`services._end_bookings`)."""
    units = [row.unit for row in rows]
    if not units:
        return Leaving([], [], experiment.audience in experiments_sealing.barred_audiences(False))
    stock = stock_read.stock_of(units)
    fish = [(unit.code, share.count, share.batch.code) for unit in units if unit.pk in stock
            for share in stock[unit.pk].shares]
    confidential = experiment.audience in experiments_sealing.barred_audiences(False)
    if not confidential:
        return Leaving(fish, [], False)
    day = experiments_sealing.today(experiment.site)                      # a tank leaves yesterday at the earliest
    going = {row.pk for row in rows}
    staying = {booking for booking, pk in ReplicateUnit.objects.filter(
        replicate__in={row.replicate_id for row in rows}, booking__isnull=False, until_on__gte=day)
        .values_list('replicate', 'pk') if pk not in going}
    systems = set(ReplicateSystem.objects.filter(replicate__in={row.replicate_id for row in rows if row.booking_id}
                                                 - staying).values_list('system', flat=True))
    records = []
    for seal in sealing.registry():
        if not (seal.filters and seal.day and (seal.unit or seal.system)):
            continue
        first = seal.day[0] if isinstance(seal.day, tuple) else seal.day
        place = Q()
        for paths, ids in ((seal.unit, {unit.pk for unit in units}), (seal.system, systems)):
            for path in ((paths,) if isinstance(paths, str) else paths):
                if path and ids:
                    place |= Q(**{f'{path}__in': ids})
        if not place:
            continue
        moment = isinstance(_last_field(seal.model, first), DateTimeField)
        late = Q(**{f'{first}__gte': start_of(day, units[0]) if moment else day})
        found = list(seal.model.objects.filter(place, late).distinct())
        if found:
            records.append((capfirst(seal.model._meta.verbose_name_plural), len(found),
                            [title for title in (getattr(record, 'title', '') for record in found) if title]))
    return Leaving(fish, sorted(records), True)


def _last_field(model, path):
    for name in path.split('__'):
        field_ = model._meta.get_field(name)
        model = field_.related_model or model
    return field_


# ---- the chip beside a unit on the farm's pages ------------------------------------------------------------------------
def chips(units, user):
    """{unit id: [farm.placements.Placement]}: the experiment, group and replicate each unit is booked to on its site's today
    (drafts reserve their tanks, so they show too), for a person who may read experiments and the experiment's places
    (core.sealing: its team, a grantee of its systems, anyone for an open one); one read of `placements` for each
    distinct day, so the farm's pages do not grow with their units.

    A person who holds Oversee sees, on a tank of an experiment they may not read, the card instead (plan 3, owner
    decision C2.5): "Research trial", its lead, its approval and its days, and in full its care and biosecurity
    instructions (owner 2026-11-24: whoever works the tank reads them); never its number, name, group, replicate or
    team, and no link. Each such card read is in the read log (`oversee`)."""
    by_day, days = {}, {}
    for unit in units:
        site = unit.production_department.site if unit.production_department_id else None
        key = site.pk if site is not None else None
        if key not in days:
            days[key] = experiments_sealing.today(site)          # the seal's today on the unit's site's clock
        by_day.setdefault(days[key], []).append(unit.pk)
    found = {}
    if user.has_perm('experiments.view_experiment'):
        for day, unit_ids in by_day.items():
            for unit_id, cell in placements(unit_ids, day).items():
                experiment = cell.group.experiment
                # The group and the replicate are the design: a person who reads the experiment's places but not its
                # design (a grantee of its water) sees its number alone (review F9).
                design = 'design' in experiments_sealing.parts_of(experiment)
                label = experiment.code
                if design:
                    label = f'{experiment.code} · {cell.group.name} · R{cell.replicate.number}'
                found[unit_id] = [farm_placements.Placement(
                    label=label,
                    title=f'{experiment.name} ({experiment.get_status_display()})',
                    url=reverse('experiments:experiment_detail', args=[experiment.pk]),
                    notice=experiment.care_instructions)]
    if experiments_sealing.holds_oversee(user):
        for day, unit_ids in by_day.items():
            for unit_id, card in cards([pk for pk in unit_ids if pk not in found], day).items():
                found[unit_id] = [card]
    return found


def cards(unit_ids, day):
    """{unit id: Placement} the card of the experiment each tank is booked to on `day`, read as the system (the card says
    only what a person overseeing the tank must know), each card logged as an `oversee` read."""
    if not unit_ids:
        return {}
    found = {}
    with sealing.system('the oversee card'):
        rows = (ReplicateUnit.objects.filter(unit_id__in=list(unit_ids), from_on__lte=day, until_on__gte=day,
                                             replicate__is_deleted=False, replicate__group__is_deleted=False,
                                             replicate__group__experiment__is_deleted=False)
                .select_related('replicate__group__experiment'))
        rows = list(rows)
        # The leads of all the experiments at once (a wall of cards costs the same whatever its tanks).
        leads = {}
        for member in (Member.objects.filter(experiment__in={row.replicate.group.experiment_id for row in rows},
                                             role='lead').select_related('user').order_by('experiment_id', 'pk')):
            leads.setdefault(member.experiment_id, member.user)
        lines = {}
        for row in rows:
            experiment = row.replicate.group.experiment
            lines[row.unit_id] = (experiment, leads.get(experiment.pk), row.from_on, row.until_on)
    for unit_id, (experiment, lead, first, last) in lines.items():
        parts = [_('Lead: %(name)s') % {'name': person_name(lead)}] if lead else []
        if experiment.approval_ref:
            parts.append(_('Approval %(ref)s') % {'ref': experiment.approval_ref} + (
                ' ' + _('valid until %(day)s') % {'day': date_format(experiment.approval_valid_until)}
                if experiment.approval_valid_until else ''))
        if experiment.on_call_phone:
            parts.append(_('on call %(phone)s') % {'phone': experiment.on_call_phone})
        parts.append(_('%(first)s to %(last)s') % {'first': date_format(first), 'last': date_format(last)})
        found[unit_id] = farm_placements.Placement(label=_('Research trial'), title=' · '.join(parts), url='',
                                                   notice=experiment.care_instructions)
    # Logged against each experiment shown, once, so its lead reads it on Who looked (review F8): one statement.
    sealing.log_accesses('oversee', 'experiment', [experiment.pk for experiment, *_rest in lines.values()],
                         part='systems', route='experiments.read.cards')
    return found
