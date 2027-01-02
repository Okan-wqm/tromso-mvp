"""Reading the feeding records against the stock ledger: the batches each record fed, the last feeding,
FCR and the feed rate, all computed on read from the live records and the fold (farm/feeding/fold.py);
nothing is stored, so nothing drifts (the source kept a feed total per batch that drifted from its records,
and three FCR formulas that disagreed, FDR-17, FDR-22, FDR-32).

Definitions (feeding-records §4.7), for a unit u, a batch b, their share (u, b) and a day d; B is the
fold's book biomass (measured weights only), in kg:
- the feed of a record goes to the batches in u at the start of d, split by B then; to those at the end
  of d when u was empty at its start;
- last fed = the latest day of a live record of u in the current stay of its fish;
- a window runs from the first measured point i of a stay (its stocking, fish graded in) to its last
  weighing j (or the harvest that emptied it): F = the share's feed of the days i ≤ d < j (j included for
  a harvest: the fish are weighed before the day's feeding, a harvest after it);
  biological gain G = B_j − B_i + removed − added between them; economic gain = G − lost fish (dead, culled, escaped,
  unaccounted, and those of a harvest that was destroyed or sent to ensilage: `wasted_of`);
- bFCR = ΣF / ΣG and eFCR = ΣF / Σ economic gain over the windows (of a unit: of its shares that have
  one), shown only when F > 0 and the gain > 0; eFCR ≥ bFCR, deaths are credited only in bFCR;
- SFR (specific feeding rate, % of the body weight a day) = 100 × the feed of the days / the sum of B on
  those days (B at the start of a day, at its end when the unit was empty at the start), over the
  last 7 days on which the unit held fish. B does not grow between weighings, so SFR reads high as the
  last weighing ages.

Known bias, said on the page: dead fish between weighings leave at the last measured average, so their
growth since is not credited (bFCR slightly high when mortality is heavy).

The rations (`project`): the same walk with a projector (farm/feeding/projection.py), over the units' lineage (every
unit their fish were in since the walk begins, `lineage`), keeps the estimated weight and the day's ration of the days
asked, from the protocols, assignments and temperatures loaded once into a ration.Policy (`policy`). Nothing of it is
stored. The weight is the stock's, as stored; the ration said is the person's reading at that weight (README, Research ›
Experiments).

What a walk reads is bounded by the fish of the days it is asked for, never by the farm's history: a batch that left the
units before them is not folded, and neither is what was fed there before."""
import contextlib
import copy
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import partial

from django.db.models import Case, DateField, OuterRef, Prefetch, Q, Subquery, Sum, Value, When
from django.utils import timezone
from django.utils.translation import gettext_lazy as _, ngettext

from core import platform, sealing, versions
from core.dates import on_clock_or_later
from farm.handling import fasting
from farm.harvest.read import not_for_food
from farm.models import (
    Batch, Feed, FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate, StockMovement, Tank,
    TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint,
)
from farm.models.feeding import FeedTarget
from farm.models.site import zone_of
from farm.models.stock import MovementKind
from farm.stock import sampled
from farm.stock.dates import end_of, local_today, shown_date, start_of
from farm.stock.fold import operations
from farm.stock.read import (
    Measured as stock_measured, batches_ever_in, batches_of, batches_since, batches_since_each, day_unread,
    how_measured, ledger, live_lines,
)

from .fold import ZERO, Feeding, PointKind, Window, ratio, walk
from .order import LEAVES
from .projection import Projector, blind_said, capped_said, outside_said
from .ration import DEFAULT_SETTING, SPECIES_OPTIMUM, Band, Cell, Policy, Profile, StandIn, Table
from .temperature import TemperatureBook

WEEK = 7          # the days the drawer's feed rate and feed total cover
HUNDRED = Decimal(100)

# Why a unit or a batch shows no FCR, the dash's title.
UNWEIGHED = _('Not weighed since the fish came in.')
WEIGHED_ONCE = _('Weighed once since the fish came in: the FCR starts at the next weighing.')
MOVED_UNWEIGHED = _('Fish were moved out or in between the weighings without being weighed: what they had grown is not known. The FCR '
                    'starts again at the next two weighings. Weigh the fish when a unit is split.')
UNFED = _('No feed recorded up to the last weighing.')
NO_GAIN = _('No growth up to the last weighing.')
# Why a figure of the feed is not said to a person outside a confidential trial the tank was in (FED-LATE-2): the trial's
# feed, or its fish, are among what the figure is made of. Without them it is wrong, and with them it gives them away.
STAY_HIDDEN = _('part of this stay is in confidential work')
FED_HIDDEN = _('in confidential work')


def given(only=None):
    """THE kilos of feed given (the data-layering audit, L-8): the sum of `amount_kg` over the live feeding records (a
    voided one never counts), `only` a Q narrowing which (a site's own day, ...). An aggregate expression for
    `.aggregate()` / `.annotate()` on FeedingRecord rows; every figure of feed given (a day's ration check, the records'
    total, the meal board, the overview's cards, the store's draw on the feed) is this sum."""
    live = Q(is_deleted=False)
    return Sum('amount_kg', filter=live if only is None else live & only)


def given_each(feed_ids, only=None):
    """THE read of each feeding record the store draws, as `given` sums it (the data-layering audit, L-8): rows {'feed_id',
    the site of its unit's department, 'date', 'time', 'created_at', 'placed_by', 'legacy', 'kg'} of the live records of
    these feeds on a site, `only` a Q narrowing which (inventory.read._feeding: each drawn at its time, REVIEW-3 of
    core-fixes-3)."""
    site = 'unit__production_department__site_id'
    rows = FeedingRecord.objects.filter(unit__production_department__site__isnull=False, feed_id__in=feed_ids)
    if only is not None:
        rows = rows.filter(only)
    return list(rows.order_by().values('feed_id', site, 'date', 'time', 'created_at', 'placed_by', 'legacy')
                .annotate(kg=given()))


def voided():
    """The voided feeding records: what Enter again may name (farm/forms/feeding.py); the service refuses one of a unit
    whose data the person may not read (refuse_withheld)."""
    return FeedingRecord.all_objects.filter(is_deleted=True)


def feedings(unit_ids=None, since=None):
    """The live feedings (fold.Feeding) of these units (None: every unit) dated `since` or later, each with its
    meals and its place among the day's records (its time, a record without one last, then the order of entry)."""
    rows = FeedingRecord.objects.order_by()
    if unit_ids is not None:
        rows = rows.filter(unit_id__in=unit_ids)
    if since is not None:
        rows = rows.filter(date__gte=since)
    return [Feeding(pk, unit_id, day, kilos, meals, (clock is None, clock or time.min, created), target)
            for pk, unit_id, day, kilos, meals, clock, created, target
            in rows.values_list('pk', 'unit_id', 'date', 'amount_kg', 'meals', 'time', 'created_at', 'target')]


def last_feeds(unit_ids):
    """{(unit id, FeedTarget): the id of the feed those fish had last}, of the feedings the person may read: one read of the units,
    each answered by its newest record (the index on unit and date), however long its history."""
    had = {target: Subquery(FeedingRecord.objects.filter(unit=OuterRef('pk'), target=target).order_by('-date', '-created_at')
                            .values('feed_id')[:1]) for target in FeedTarget.values}
    return {(row['pk'], target): row[target] for row in Tank.objects.filter(pk__in=unit_ids).values('pk', **had)
            for target in had if row[target] is not None}


def _fed_by_day(since):
    """The live feedings of these units, each from a day of its own on (`since`: {unit id: day}), summed by the database, one
    fold.Feeding a unit, day and target. The parts of a sum are the sums of the parts but for the last digits of 28, so this is for a figure that is
    shown rounded and goes nowhere else (the FCR of the units list and the drawer, `figures`): whatever is stored, filed or
    held against a limit splits each feeding by itself (`feedings`)."""
    each = Q(pk__in=[])
    for unit_id, day in since.items():
        each |= Q(unit_id=unit_id, date__gte=day)
    rows = (FeedingRecord.objects.filter(each).order_by()
            .values('unit_id', 'date', 'target').annotate(kilos=given()))
    return [Feeding((row['unit_id'], row['date'], row['target']), row['unit_id'], row['date'], row['kilos'],
                    target=row['target']) for row in rows]


def _walk(unit_ids, records, days=(), since=None):
    """The walk of these units with `records` (fold.Feeding): the ledger of the batches with fish in them from the day
    `since` on (or {unit id: a day of its own}), which the records and the `days` asked are not before; without it, of
    every batch ever in them."""
    lines = ledger(batches_ever_in(unit_ids) if since is None else batches_since_each(since) if isinstance(since, dict)
                   else batches_since(unit_ids, since))
    fed_from = since if isinstance(since, dict) else dict.fromkeys(unit_ids, since or date.min)
    return walk(lines, records, days, wasted=wasted_of(lines), fed_from=fed_from)


def wasted_of(lines):
    """The ids of the harvests among these ledger lines whose fish were destroyed or sent to ensilage: lost fish, as the
    culled are, in the economic gain (the reports to the authorities say the same of them: farm.harvest.read.not_for_food).
    One query, and none without a harvest."""
    harvests = {line.op.id for line in lines if line.kind == MovementKind.HARVEST}
    if not harvests:
        return frozenset()
    with sealing.system('the stock fold: whether a harvest among its lines was sold, a line the fold reads for everyone'):
        return frozenset(not_for_food(harvests))


# ---- the projected weight and the rations ------------------------------------------------------------------
def lineage(unit_ids, days, measured_from=False, since=None):
    """(unit ids, the batches asked about, those beside them, ledger lines, first day): what a projection of `days` ((unit
    id, day) pairs) in these units reads, and nothing before it.

    - The fish asked about are the batches in the units from the earliest day asked on (`since`: from that day on, for the
      corrections of the weighings since).
    - What they are estimated to weigh runs from a measured point: the walk begins at the oldest one those of the days
      asked run from (`measured_from`), or else on the first day of their lives.
    - Fish moved in carry their estimate from where they were, so every unit they were in since the walk begins is read,
      and the feed of a unit is split among the batches in it by their book weight, so those beside them there are read
      too. A batch's book is the fold of its own lines: where else the fish beside them were changes nothing here, but what
      the walk says of them is not whole and is never said (`Projection.corrections`)."""
    unit_ids = set(unit_ids)
    earliest = min([day for _unit_id, day in days] + ([since] if since is not None else []))
    own = batches_since(unit_ids, earliest)
    lines = ledger(own)
    first = _measured_from(lines, days) if measured_from else None
    if first is None:
        first = min((line.op.date for line in lines), default=earliest)
    first = min(first, earliest)
    units = unit_ids | _units_since(lines, first)
    beside = batches_since(units, first) - own
    return units, own, beside, [*lines, *(ledger(beside) if beside else ())], first


def _units_since(lines, day):
    """The units the batches of these ledger lines had fish in at any moment of a day from `day` on (as
    stock.read.there_since, from lines already read)."""
    fish, last = defaultdict(int), {}
    for line in lines:
        key = (line.unit_id, line.batch_id)
        fish[key] += line.count_delta
        last[key] = max(last.get(key, line.op.date), line.op.date)
    return {key[0] for key, count in fish.items() if count > 0 or last[key] >= day}


def _table(protocol, bands, cells):
    """The ration.Table of a protocol: its bands (ProtocolBand rows) in weight order, each with its feed and its cells
    (`cells`: band id -> its ProtocolRate rows) in temperature order."""
    return Table(protocol, tuple(
        Band(band.pk, band.min_weight_g, band.max_weight_g, band.feed, band.meals_per_day, band.expected_fcr,
             tuple(Cell(rate.temperature_c, rate.sfr_pct)
                   for rate in sorted(cells.get(band.pk, ()), key=lambda rate: rate.temperature_c)),
             band.uneaten_pct, band.mortality_pct_month)
        for band in sorted(bands, key=lambda band: band.min_weight_g)))


def tables(protocol_ids, moment=None):
    """{protocol id: ration.Table} of these protocols, their bands in weight order with their feed and cells. With
    `moment`: the protocols, their bands and their cells as they were then, each found by its id (core.versions; a
    band's feed is the feed as it is now)."""
    if moment is None:
        bands = ProtocolBand.objects.select_related('feed').prefetch_related('rates')
        return {protocol.pk: _table(protocol, protocol.bands.all(),
                                    {band.pk: band.rates.all() for band in protocol.bands.all()})
                for protocol in (FeedingProtocol.all_objects.filter(pk__in=protocol_ids).select_related('species')
                                 .prefetch_related(Prefetch('bands', bands)))}
    protocols = versions.as_of(FeedingProtocol, moment, deleted=True, id=list(protocol_ids))
    bands = versions.as_of(ProtocolBand, moment, protocol=[protocol.pk for protocol in protocols])
    cells = defaultdict(list)
    for rate in versions.as_of(ProtocolRate, moment, band=[band.pk for band in bands]):
        cells[rate.band_id].append(rate)
    feeds = Feed.all_objects.in_bulk({band.feed_id for band in bands})
    of_protocol = defaultdict(list)
    for band in bands:
        band.feed = feeds[band.feed_id]
        of_protocol[band.protocol_id].append(band)
    return {protocol.pk: _table(protocol, of_protocol[protocol.pk], cells) for protocol in protocols}


def profile_assignments(units, batch_ids, first):
    """The temperature profiles' rows of these units and batches in force on `first` or later."""
    return list(TemperatureProfileAssignment.objects.filter(Q(unit_id__in=list(units)) | Q(batch_id__in=batch_ids))
                .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=first)).select_related('profile'))


def profiles(found_profiles, moment=None):
    """{profile id: ration.Profile} of these temperature profiles (TemperatureProfile rows), their points in weight
    order (one query; with `moment`, the points as they were then, core.versions). Every profile asked has an entry,
    one without points too (it reads as a ProfileGap, never a crash)."""
    found_profiles = {profile.pk: profile for profile in found_profiles}
    points = {pk: [] for pk in found_profiles}
    if found_profiles:
        found = (TemperatureProfilePoint.objects.filter(profile_id__in=list(found_profiles)) if moment is None else
                 versions.as_of(TemperatureProfilePoint, moment, profile=list(found_profiles)))
        for point in sorted(found, key=lambda point: point.weight_g):
            points[point.profile_id].append((point.weight_g, point.temperature_c))
    return {pk: Profile(profile, tuple(points[pk]), profile.temperature_between)
            for pk, profile in found_profiles.items()}


def as_recorded(units, batch_ids, first, last, moment):
    """What the plan from a past start reads (owner decision 12, as decided after review 1: the plan as it stood then),
    as the keyword arguments of ration.Policy.recorded: the protocols' and the temperature profiles' assignment rows of
    these units (Tank, by id) and batches, the tables and the profiles they named, and the fasts from `first` to `last`
    of the harvests and transports planned for these units, every row as it was at `moment`, found by its id
    (core.versions), never by a name or a label: a row made since is not read, one changed or deleted since is read as
    it was."""
    unit_ids, batch_ids = list(units), list(batch_ids)
    rows = versions.as_of(ProtocolAssignment, moment, unit=unit_ids, batch=batch_ids)
    profile_rows = versions.as_of(TemperatureProfileAssignment, moment, unit=unit_ids, batch=batch_ids)
    named = versions.as_of(TemperatureProfile, moment, deleted=True, id=sorted({row.profile_id for row in profile_rows}))
    fasts = fasting.fasts(list(units.values()), first, last, as_of=moment)
    return {'assignments': rows, 'tables': tables({row.protocol_id for row in rows}, moment),
            'profile_rows': profile_rows, 'profiles': profiles(named, moment),
            'fasting': lambda unit_id, day: fasts.get((unit_id, day))}


def table_withheld(policy, unit_id, batch_id, first, last):
    """Whether a plan of the batch in the unit from `first` to `last` comes to a day whose table is withheld from the person
    looking, so that nothing calculated over those days can be shown: a day that has come inside a cell hidden from them, on
    which no table they may read feeds the fish, or a table or a temperature profile begins or ends (core.sealing.
    withheld_days). The farm's own table that stood over the cell is read over it as without the cell (EXP-LATE-1)."""
    cells = [(begins, min(ends, today)) for begins, ends, today, _zone in
             sealing.hidden_cells(ProtocolAssignment).get(str(unit_id), ()) if begins <= min(last, today) and ends >= first]
    if not cells:
        return False
    changes = {getattr(row, name) for row in policy.assigned() if row.unit_id in (unit_id, None)
               and row.batch_id in (batch_id, None) for name in row.withheld}
    until = min(last, max(ends for _begins, ends in cells))
    for day in (first + timedelta(days=each) for each in range((until - first).days + 1)):
        fed = policy.resolve(unit_id, batch_id, day)[0] is not None
        if any(begins <= day <= ends for begins, ends in cells):
            if day in changes or not fed:
                return True
        elif not fed:
            return False                                # the plan stops here, on a day they read
    return False


def ration_moment(unit, day, now):
    """The moment a unit's ration of `day` reads its temperature at: `now` for its today (and a day after it), the end of
    the day for a day before it."""
    return now if day >= local_today(unit) else end_of(day, unit)


def temperatures_at(units, pairs, now=None):
    """{(unit id, day): Temperature or None} of each (unit id, day) of `pairs`, as the ration of that day reads it
    (`ration_moment`), all in one read of a TemperatureBook whatever their number (the growth plan's starts at every
    measured point, harvest.forecast). `units`: Tank by id."""
    now = now or timezone.now()
    moments = {(unit_id, day): ration_moment(units[unit_id], day, now) for unit_id, day in pairs}
    if not moments:
        return {}
    first = min(day for _unit_id, day in moments)
    book = TemperatureBook(units.values(), datetime.combine(first, time.min, tzinfo=UTC) - timedelta(days=1), now)
    book.prefetch(sorted(set(moments.values())))
    return {(unit_id, day): book.at(units[unit_id], at) for (unit_id, day), at in moments.items()}


def policy(units, batch_ids, first, now, read=(), ahead_days=0, whole=None):
    """The ration.Policy of these units (Tank, by id) and batches from the day `first` to now: the assignment rows
    in force over those days, their tables, the batches' species and the units' temperatures, read once. `read`: the
    (unit id, day) pairs whose temperature the walk may ask (its feeding days and the days asked): the sensors' values
    at all their moments are read in one ask, not one per day. `whole`: the policy of every row of the same units, when this
    one is of those a person may read (`project`): a protocol's table is hidden from nobody, so its tables are taken from
    there."""
    rows = list(ProtocolAssignment.objects.filter(Q(unit_id__in=list(units)) | Q(batch_id__in=batch_ids))
                .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=first))
                .select_related('unit', 'protocol__species'))
    found_batches = list(Batch.all_objects.filter(pk__in=batch_ids)
                         .values_list('pk', 'species_id', 'species__cleaner_fish_type', 'species__optimum_temperature_c'))
    species = {pk: species_id for pk, species_id, _cleaner, _optimum in found_batches}
    cleaner = frozenset(pk for pk, _species_id, cleaner_type, _optimum in found_batches if cleaner_type)
    optimum = {pk: value for pk, _species_id, _cleaner, value in found_batches if value is not None}
    default = []

    def stand_in(batch_id):
        """The temperature without a measured one or a profile's (the owner, 2026-12-01): the species' optimum, else
        the platform's default temperature for rations, read once and only when a batch has no optimum."""
        if batch_id in optimum:
            return StandIn(optimum[batch_id], SPECIES_OPTIMUM)
        if not default:
            default.append(platform.ration_default_temperature_c())
        return StandIn(default[0], DEFAULT_SETTING)
    book = TemperatureBook(units.values(), datetime.combine(first, time.min, tzinfo=UTC) - timedelta(days=1), now)
    today = {unit_id: local_today(unit) for unit_id, unit in units.items()}
    found = {}

    def moment(unit_id, day):
        """Now for the unit's today, the end of the day for a day before it (`ration_moment`)."""
        return ration_moment(units[unit_id], day, now)

    def temperature(unit_id, day):
        if (unit_id, day) not in found:
            found[(unit_id, day)] = book.at(units[unit_id], moment(unit_id, day))
        return found[(unit_id, day)]

    def may_ask(unit_id, day):
        """Whether the walk can ask that day's temperature at all: `Policy.basis` reads it only for a share with a
        protocol in force that day, and a row reaches a unit's day only as the unit's own or as a whole batch's (a batch
        in this unit that day: not known before the walk, so every row of a batch counts). A day no row covers is never
        asked, whatever the fish weigh; the days left may still not be (the band is the weight's), and an unread day is
        simply asked on its own (`Series._live`), with the same answer."""
        return any(row.unit_id in (unit_id, None) and row.covers(day) for row in rows)

    book.prefetch(sorted({moment(unit_id, day) for unit_id, day in read if unit_id in units and may_ask(unit_id, day)}))

    # The fasts planned harvests and transports ask for, from `first` to the units' today and `ahead_days` past it (a
    # production plan's days ahead), in one query.
    fasts = fasting.fasts(list(units.values()), first, max(today.values(), default=first) + timedelta(days=ahead_days))
    # The temperature profiles: the days ahead read them (decision 17), and so does a day of the past without a measured
    # temperature (the owner, 2026-12-01): read once, the first time a day asks.
    def load_profiles():
        found = profile_assignments(units, batch_ids, first)
        return found, profiles(row.profile for row in found)

    named, held = {row.protocol_id for row in rows}, whole.tables if whole is not None else {}
    return Policy(rows, {**{pk: held[pk] for pk in named & held.keys()}, **tables(named - held.keys())}, species, temperature,
                  fasting=lambda unit_id, day: fasts.get((unit_id, day)), cleaner=cleaner, load_profiles=load_profiles,
                  stand_in=stand_in, too_old=platform.ration_temperature_max_age_hours)


@dataclass
class Projection:
    """A walk with the projected weight (projection.Projector): the stays, the days asked (`days`: (unit id, day)
    -> projection.UnitDay), the weighings' corrections of the batches asked about (`corrected`: (unit id, batch id) ->
    [projection.Correction]; `lineage`), and the `policy` a plan ahead of those days reads: all of it as the person looking
    may read it (`project`), but the walk itself (`walked`, its `lines` and its stays), which is as stored: a figure of the
    feed in it is said by `figures`, which knows what of it is hidden."""
    walked: object
    projector: Projector
    corrected: dict

    @property
    def lines(self):
        """The ledger lines walked."""
        return self.walked.lines or []

    @property
    def days(self):
        return self.projector.days

    @property
    def policy(self):
        return self.projector.shown or self.projector.policy

    def corrections(self, unit_id, batch_id=None):
        """The corrections of the batches of a unit (or of one batch in it), oldest first."""
        return [correction for (unit, batch), found in self.corrected.items()
                if unit == unit_id and (batch_id is None or batch == batch_id) for correction in found]


def _lineage_units(unit_ids):
    """({unit id: Tank, with its department and site} of every unit of a lineage, {the ids of those the person sees}):
    a unit hidden from them today is read as the system, for the clock and the site its ration's days are read on,
    and never shown (`project`). One query, and a second only when a unit of the lineage is hidden."""
    units = Tank.all_objects.select_related('production_department__site').in_bulk(unit_ids)
    seen = set(units)
    hidden = set(unit_ids) - seen
    if hidden:
        with sealing.system('the feeding walk: the clock and site of a lineage unit hidden today'):
            units = {**units, **Tank.all_objects.select_related('production_department__site').in_bulk(hidden)}
    return units, seen


def _restricted(unit):
    """A unit hidden from the person, as a page names it beside a feeding they may read: its clock and site kept (the
    feeding's moment is read on them), its code and name "a restricted unit" (farm.health.withdrawal's word), never its
    own. A copy, read-only: nothing saves it."""
    shown = copy.copy(unit)
    shown.code = shown.name = str(_('a restricted unit'))
    return shown


def project(unit_ids, days=(), now=None, ahead_days=0, measured_from=False, since=None):
    """One walk of the units' lineage with the projected weight, keeping the UnitDay of each (unit id, day) of
    `days`; without a day, nothing is walked. The fish in the units from the earliest of those days on are walked from the
    first day of their lives, wherever they were (`lineage`), so their stays and the corrections of their weighings are
    whole; `since`: also those of the fish in the units from that day on (a page that lists the weighings since).
    `ahead_days`: the policy reads the fasts that far past today too (a production plan's days ahead).
    `measured_from`: only the feedings from the oldest measured point the fish of `days` run from are read (`estimated`),
    which gives those days the very figures every feeding gives, but no weighing's correction before it.

    The weight is the stock's, the same whoever looks (`estimated`, REVIEW-1 of core-fixes-5 H1): the walk credits every
    feeding of the lineage by the table in force where it was given, as stored. Read as a person, fish fed in a tank by a
    trial's table, or in its cell, and moved out since, weighed less than the system's for whoever may not read the trial,
    and the page said that no table was theirs (FED-LATE-1). What lies behind the weight is the person's
    (`_as_the_person_reads`): the ration of a day asked is read at that weight by the rows they may read."""
    now, days = now or timezone.now(), list(days)
    if not days:
        nothing = Projector(None)
        return Projection(walk((), projector=nothing), nothing, {})
    hiding = _something_hidden()
    with _as_stored(hiding):
        unit_ids, own, beside, lines, begins = lineage(unit_ids, days, measured_from, since)
    # the units the fish beside them moved on to as well: a day's feed follows them there (farm/feeding/order.py)
    units, seen = _lineage_units(unit_ids | _units_since(lines, begins))
    days = [(unit_id, day) for unit_id, day in days if unit_id in seen]
    with _as_stored(hiding):
        records = feedings(unit_ids, begins)
        first = min([record.date for record in records] + [day for _unit, day in days],
                    default=timezone.localdate(now, zone_of(None)))
        read = {(record.unit_id, record.date) for record in records} | set(days)
        credited = policy(units, own | beside, first, now, read, ahead_days)
    kept, shown, hidden = set(days), None, set()
    if hiding:
        shut = sealing.hidden_places(FeedingRecord, read)
        hidden = {record.id for record in records if (record.unit_id, record.date) in shut}
        kept -= shut              # nothing is kept of a day in a cell they may not read: its weight would tell what was fed there
        shown = policy(units, own | beside, first, now, kept, ahead_days, whole=credited)
        stored = sealing.reads_as_system(WEIGHT)              # what it reads only once a day asks it, too
        credited = replace(credited, temperature=stored(credited.temperature), load_profiles=stored(credited.load_profiles))
    names = {pk: (unit if pk in seen else _restricted(unit)).code for pk, unit in units.items()}
    projector = Projector(credited, kept, now, names, shown)
    wasted = () if measured_from else wasted_of(lines)
    walked = walk(lines, records, days, projector=projector, wasted=wasted)
    # of the fish beside them the walk's word is not whole (`lineage`): never said
    corrected = {key: found for key, found in projector.corrections.items() if key[1] in own}
    if hiding:
        corrected = _as_the_person_reads(projector, walked, records, hidden, corrected)
    return Projection(walked, projector, corrected)


WEIGHT = 'the feeding of the fish: a weight of the stock, and the fast of its fish, the same whoever asks'


def _as_stored(hiding):
    """Reads as the system inside (`project`, `figures`, `last_fed_of`), where something is hidden from the person looking;
    else nothing differs."""
    return sealing.system(WEIGHT) if hiding else contextlib.nullcontext()


def _something_hidden():
    """Whether some farm fact is hidden from the person looking (the system, and a holder of Oversee: none)."""
    reach = sealing.reach()
    return any(reach.hidden.values()) and not reach.oversee


def _as_the_person_reads(projector, walked, records, hidden, corrections):
    """Takes out of the days kept what the person looking may not read, and returns the corrections they may ({(unit id, batch id):
    [projection.Correction]}) of `corrections`. `hidden`: the ids of the feedings among `records` hidden from them. The weights stay: they are the
    stock's. A batch they may not see has no line; the counts of an estimate's sentence are said by THE rule (`counts_shown`:
    none of the feedings counted is hidden), and feed eaten in another unit, by a hidden feeding, without its kilos. A
    correction made in a cell is not said, and one whose fish ate since the point before by a hidden feeding, or by a table
    assigned where they may not read it, is said without the two FCRs."""
    batches = {share.batch_id for day in projector.days.values() for share in day.shares}
    unread = sealing.hidden_among(Batch, batches | {batch_id for _unit_id, batch_id in corrections})
    fed_hidden = {(record.unit_id, record.date) for record in records if record.id in hidden}
    for day in projector.days.values():
        day.shares = [share for share in day.shares if share.batch_id not in unread]
        day.gone = {batch_id: kilos for batch_id, kilos in day.gone.items() if batch_id not in unread}
        for share in day.shares:
            share.counted = not share.counted_feedings & hidden
            share.unsaid = frozenset(unit_id for unit_id, _kilos in share.elsewhere if (unit_id, day.day) in fed_hidden)
    made = [(key, each) for key, found in corrections.items() if key[1] not in unread for each in found]
    shut = sealing.hidden_places(FeedingRecord, [(unit_id, each.day) for (unit_id, _batch_id), each in made])
    rows = sealing.hidden_among(ProtocolAssignment, {row.pk for row in projector.policy.assignments}) if made else ()
    where = defaultdict(set)
    for unit_id, batch_id in walked.stays:
        where[batch_id].add(unit_id)
    of_unit = defaultdict(list)
    for record in records if made else ():
        of_unit[record.unit_id].append(record)
    found = defaultdict(list)
    for (unit_id, batch_id), each in made:
        if (unit_id, each.day) in shut:
            continue
        ate = [record for unit in where[batch_id] for record in of_unit[unit]
               if (each.since is None or each.since <= record.date) and record.date <= each.day]
        tables = {projector.policy.resolve(record.unit_id, batch_id, record.date)[0] for record in ate} - {None}
        if any(record.id in hidden for record in ate) or any(row.pk in rows for row in tables):
            each = replace(each, expected_fcr=None, window=None)
        found[(unit_id, batch_id)].append(each)
    return found


class _MeasuredPoints(Projector):
    """The walk's own estimates without their feeding, nor a policy: the measured point (Track.measured_on: a stocking,
    a weighing, fish graded in, the older of two lots that met, carried by fish moved) each estimate of the days asked
    runs from."""

    def __init__(self, asked):
        super().__init__(None, asked)
        self.points = []
        self.reach = {}          # batch id -> the oldest point its fish that changed unit on the day being folded run from

    def day(self, unit_id, day, shares, feedings, split, fed_fish=None):
        for (unit, batch_id), share in shares.items():
            if unit == unit_id and share.count:
                track = self.tracks.get((unit_id, batch_id))
                self.points.append(track.measured_on if track is not None else None)

    def end_day(self, day, shares):
        """Nothing is fed in this walk."""

    def line(self, line, share, grams):
        if line.op.date != self.moves.on:
            self.reach = {}
        # the fish that leave by a line without a weight of its own weigh what the estimate says there
        left = (self.tracks.get((line.unit_id, line.batch_id))
                if line.kind in LEAVES and line.avg_weight_g is None and not line.uncounted else None)
        super().line(line, share, grams)
        if left is not None:
            self._reach(line.batch_id, left)

    def end_op(self, op):
        """Whose a day's feed was, where fish changed unit that day, is read at the estimates of the batch in all the units
        it moved between (farm/feeding/order.py), a unit weighed later that day too: their points reach back to the oldest
        point those estimates run from."""
        super().end_op(op)
        moved = [key for key, groups in self.moves.paths.items() if groups] if self.moves.on == op.date else []
        for key in moved:
            self._reach(key[1], self.tracks[key])
        for key in moved:
            self.tracks[key].measured_on = self.reach[key[1]]

    def _reach(self, batch_id, track):
        days = [day for day in (self.reach.get(batch_id), track.measured_on) if day is not None]
        self.reach[batch_id] = min(days, default=None)


def _measured_from(lines, days):
    """The day the feedings an estimate of `days` reads start from: the oldest measured point their fish run from; the
    earliest day asked when no fish are there; None (every feeding) when one of them has none."""
    if not days:
        return None
    found = _MeasuredPoints(days)
    walk(lines, (), days, projector=found)
    if any(point is None for point in found.points):
        return None
    return min(found.points, default=min(day for _unit, day in days))


def estimated(unit_ids, days, now=None):
    """THE walk of the estimate a threshold reads (REVIEW-1 of core-fixes-5, H1 and M1): `project` of the (unit id, day)
    pairs `days`, read as the system, from the oldest measured point their fish run from. A figure of the stock (density,
    capacity, a unit's room, the capacity and size questions of fish arriving, the 10 % acknowledgement of a feeding) is
    the same whoever asks, as the feed plan's totals are (the coordinator's call of 2026-12-12): what a page prints of the
    feed behind it is read as its person. Feed given before the measured point changes nothing the days asked hold, so it
    is never read: a stock dialog, a feeding's save and a stock write's questions cost the same a year into production
    as on the first day (farm/tests/test_estimate_walk.py)."""
    with sealing.system('the stock estimate: a figure of the stock, the same whoever asks'):
        return project(unit_ids, days, now=now, measured_from=True)


@dataclass(frozen=True)
class Estimate:
    """A unit's fish now at the growth model's estimate (REVIEW-06-08 M2): what its density, capacity and the room it
    has left are read from (farm.stock.read.UnitStock.held_kg), the same for everyone who may see the unit's stock (H1 of
    REVIEW-1 of core-fixes-5: computed as the system, `with_estimates`). Each batch's book biomass at the estimate a
    threshold reads (projection.ShareDay.capped_factor: growth never above the day's ration at any temperature, REVIEW-06-08
    M5), where feed was credited since its measured point; at the book otherwise. `measured_on`: the oldest measured
    point among them, the estimate's age, `as_stocked` when that point is a stocking's mean weight (7-G3); `blind_days`:
    the most feeding days without an expected FCR a batch has since (the estimate is then incomplete); `outside_days`: the
    most feeding days fed outside the table, credited at its nearest column (8-G1); `capped_days`: the most feeding days
    this estimate credited less than the pages', which at a stand-in credit all feed (L8; REVIEW-1 of core-fixes-4, F2);
    `factors`: {batch id: projection.ShareDay.capped_factor} of the batches credited (the size chip reads them, L11);
    `feedings`: the ids of the feedings on the days those counts count; `counted`: whether its sentence says the counts
    to the person it is printed for (`counts_shown`: the feeding right, and none of those feedings hidden from them)."""
    biomass_kg: Decimal
    book_kg: Decimal
    measured_on: date
    today: date
    blind_days: int = 0
    outside_days: int = 0
    as_stocked: bool = False
    capped_days: int = 0
    counted: bool = True
    factors: dict = field(default_factory=dict)
    feedings: frozenset = frozenset()
    blind_on: tuple = ()          # the days `blind_days` counts
    measured_of: frozenset = frozenset()    # the batches measured on `measured_on`
    unread: bool = False          # that day is not for the person it is printed for (farm.stock.read.day_unread)
    sample: tuple = None          # the sample weighed that day, of several batches the smallest (farm.stock.sampled)

    @property
    def estimated(self):
        """Whether the figure is not the book's: feed was credited since the measured point."""
        return self.biomass_kg != self.book_kg

    @property
    def days(self):
        return (self.today - self.measured_on).days if self.measured_on else None

    @property
    def said(self):
        """The estimate as every page that shows a density or a capacity from it says it: Estimated from the weight
        measured 21.11.2026, 20 days ago, and the feed since ("as stocked" for a stocking's mean weight); where the feed
        given was not credited because it has no expected FCR, or was credited at the table's nearest temperature or
        capped at a stand-in, the book or the estimate with its age and what is incomplete or partly so, never in
        silence; with the count of feeding days only where `counted` (`counts_shown`: the feed behind the figure is the
        feeding right's, H1, and no count tells the days of a cell the person may not read apart, REVIEW-2 M1); and why
        the batch's line shows another estimate at a stand-in (L8). '' when nothing of that kind happened since the
        measured weight, a feed that grew nothing at a measured or a profile's temperature (a 0 % cell of the table)
        included: the book is the figure, and the meal board says the feed and the ration."""
        if self.measured_on is None or not (self.estimated or self.blind_days or self.outside_days or self.capped_days):
            return ''
        params = {'date': shown_date(self.measured_on), 'days': self.days}
        if self.unread and self.estimated:
            said = _('Estimated from the weight as stocked, the day not shown, and the feed since') if self.as_stocked else \
                _('Estimated from the weight as weighed, the day not shown, and the feed since')
        elif self.unread:
            said = _('The weight as stocked, the day not shown, with no estimate since') if self.as_stocked else \
                _('The weight as weighed, the day not shown, with no estimate since')
        elif self.estimated and self.as_stocked:
            said = ngettext('Estimated from the weight as stocked %(date)s, %(days)s day ago, and the feed since',
                            'Estimated from the weight as stocked %(date)s, %(days)s days ago, and the feed since',
                            self.days)
        elif self.estimated:
            said = ngettext('Estimated from the weight measured %(date)s, %(days)s day ago, and the feed since',
                            'Estimated from the weight measured %(date)s, %(days)s days ago, and the feed since',
                            self.days)
        elif self.as_stocked:
            said = ngettext('The weight as stocked %(date)s, %(days)s day ago, with no estimate since',
                            'The weight as stocked %(date)s, %(days)s days ago, with no estimate since', self.days)
        else:
            said = ngettext('The weight measured %(date)s, %(days)s day ago, with no estimate since',
                            'The weight measured %(date)s, %(days)s days ago, with no estimate since', self.days)
        parts = [said % params]
        for words in ('' if self.unread else sampled.said(self.sample), blind_said(self.blind_days, self.counted, self.blind_on), outside_said(self.outside_days, self.counted),
                      capped_said(self.capped_days, self.counted)):
            if words:
                parts.append(str(words))
        return '; '.join(parts)


def estimate_of(item, unit_day):
    """The Estimate of a unit's fish (`item`: farm.stock.read.UnitStock, its production fish) from its day of today
    (`unit_day`: projection.UnitDay of `estimated`), its counts said (`counted`) until `with_estimates` says for whom;
    None without a day."""
    if unit_day is None:
        return None
    shares = {share.batch_id: share for share in unit_day.shares}
    book = biomass = ZERO
    measured, blind, outside, capped, factors, feedings = [], (), 0, 0, {}, set()
    for share in item.counted:
        found = shares.get(share.batch.pk)
        factor = found.capped_factor if found is not None else None
        book += share.grams
        biomass += share.grams * factor if factor is not None else share.grams
        if factor is not None:
            factors[share.batch.pk] = factor
        if found is not None and found.measured_on:
            measured.append((found.measured_on, found.as_stocked and found.last_weighed == found.measured_on, share.batch.pk))
        elif share.last_weighed or share.since:
            measured.append((share.last_weighed or share.since, getattr(share, 'as_stocked', False), share.batch.pk))
        if found is not None:
            blind, outside = max(blind, found.blind_on, key=len), max(outside, found.outside_days)
            capped = max(capped, found.capped_days)
            feedings |= found.counted_feedings
    for share in unit_day.shares:            # the cleaner fish beside them: their size against their own species
        if share.batch_id not in factors and share.capped_factor is not None:
            factors[share.batch_id] = share.capped_factor
    oldest = min((on for on, _stocked, _batch_id in measured), default=None)
    stocked = bool(measured) and all(was for on, was, _batch_id in measured if on == oldest)
    sample = sampled.fewest(share.sample for share in item.counted if share.last_weighed == oldest)
    return Estimate(biomass / 1000, book / 1000, oldest, unit_day.day, len(blind), outside, stocked, capped, True, factors,
                    frozenset(feedings), blind, frozenset(batch_id for on, _stocked, batch_id in measured if on == oldest), sample=sample)


def feed_shown(user=None):
    """Whether `user`, the person looking, may read the feed behind an estimate (H1; the coordinator's call of
    2026-12-12: the feed detail stays the feeding right's): the right to read the feeding records, never whether some
    work is hidden from them. Without `user`: the system may; a person the caller did not name may not."""
    if user is None:
        return sealing.who() is None
    from .services import VIEW                            # the feeding's own right (its services import this module)
    return user.has_perm(VIEW)


def counts_shown(user, *groups):
    """THE rule of the counts of feeding days an estimate's sentences say (REVIEW-2 M1 and M2; Estimate.said,
    Threshold.outside_said_to, the capacity and size questions of a stock write, the weighing dialog's estimate line):
    [whether each group's count is said to `user`], a group being the ids of the feedings on the days it counts
    (projection.ShareDay.counted_feedings). Said to a person with the feeding right (`feed_shown`) who may read every one
    of those feedings; otherwise the sentence is said without its number, the 12-07 precedent: an estimate is computed as
    the system (`estimated`), so its counts take in the days of a confidential cell, and the meal board puts the person's
    own count beside it. A unit with no feeding hidden from them keeps its counts, so what they read of it is the same
    with a trial and without it (experiments' non-interference test). One statement for every group (sealing.hidden_among
    as `user`; kept for the rest of the request), none without the right, without ids, or for a person from whom nothing
    is hidden."""
    groups = [frozenset(group) for group in groups]
    if not feed_shown(user):
        return [False] * len(groups)
    every = frozenset().union(*groups)
    if user is None or not every:
        return [True] * len(groups)
    hidden = _hidden_feedings(user, every)
    return [not (group & hidden) for group in groups]


def _hidden_feedings(user, ids):
    """The ids among `ids` of the feeding records hidden from `user`: read in the request's own context when they are
    the person looking (one question a request: sealing.memo), else as them."""
    try:
        looking = sealing.who()
    except sealing.NoViewer:
        looking = None
    if looking is not None and looking.user_id == user.pk:
        return sealing.memo(('feedings hidden', ids), lambda: sealing.hidden_among(FeedingRecord, ids))
    with sealing.as_viewer(user):
        return sealing.hidden_among(FeedingRecord, ids)


def with_estimates(stock, days=None, now=None, user=None):
    """Gives each UnitStock of `stock` ({unit id: UnitStock}, the units whose stock the person may see) its Estimate
    (UnitStock.estimate, REVIEW-06-08 M2), so its density, capacity and room are read at the estimate; returns `stock`.
    THE one reader of them for every page (H1 of REVIEW-1 of core-fixes-5): the units list in both looks, the drawer,
    the monitoring cards, the attention strip and a dialog's room; the capacity question of a write reads the same walk
    (farm.stock.services._held_estimates). Computed as the system (`estimated`), once a request for the same units
    (core.sealing.memo). `days`: {unit id: projection.UnitDay of the unit's today} a caller's walk already holds (`figures`
    with `ration`: the monitoring cards, the alarms' snapshot; the meal board's), whose weights are the system's whoever
    looks (`project`): kept as the request's own. A unit without a day keeps the book. A unit whose fish data is withheld
    from the person is not in `stock` at all, so it gets no estimate.
    `user`: the person a page prints the estimate's sentence for (`counts_shown`: the counts of feeding days are said to
    them with the feeding right, where none of the feedings counted is hidden from them; one question for the page);
    without one, the counts are said to the system only (the meal board, a dialog's room and the alarms' snapshot print
    no sentence)."""
    if not stock:
        return stock
    asked = ('the stock estimate', frozenset(stock))
    if days is None:
        days = sealing.memo(asked, lambda: _estimates_today(stock, now))
    elif stock.keys() <= days.keys():
        # what this page asks of the same units after it (the company overview's sites, after the strip's count) is this walk,
        # not a second one; never of a walk that could not read one of them, whose book nobody said was the book
        sealing.memo(asked, lambda: days)
    found = {unit_id: estimate_of(item, days.get(unit_id)) for unit_id, item in stock.items()}
    counting = [unit_id for unit_id, estimate in found.items()
                if estimate is not None and (estimate.blind_days or estimate.outside_days or estimate.capped_days)]
    for unit_id, counted in zip(counting, counts_shown(user, *(found[unit_id].feedings for unit_id in counting))):
        found[unit_id] = replace(found[unit_id], counted=counted)
    for unit_id, item in stock.items():
        estimate = found[unit_id]
        if estimate is not None and any(day_unread(batch_id, estimate.measured_on) for batch_id in estimate.measured_of):
            estimate = replace(estimate, unread=True)
        item.estimate = estimate
    return stock


def _estimates_today(stock, now=None):
    """{unit id: projection.UnitDay of its today} of the units of `stock`, from one walk (`estimated`)."""
    return _of_today(stock, estimated, now)


def rations_today(stock, now=None):
    """{unit id: projection.UnitDay of its today, None without one} of the units of `stock` ({unit id: UnitStock}), from
    one walk from the measured points their fish run from: today's ration and estimate, as whoever is looking reads the
    feed. What a page shows that prints no weighing's correction (the cards, the attention strip)."""
    return _of_today(stock, partial(project, measured_from=True), now)


def _of_today(stock, walked, now):
    today = {unit_id: local_today(item.unit) for unit_id, item in stock.items()}
    days = walked(list(stock), list(today.items()), now=now).days
    return {unit_id: days.get((unit_id, day)) for unit_id, day in today.items()}


@dataclass(frozen=True)
class Measured:
    """A measured point of a batch in a unit: the day, what it is (fold.PointKind: the start of the stay, a weighing,
    the harvest that closed it), the fish and their measured average then; for a weighing, how it was measured
    (farm.WeightSource: reference data) with the sample where it has one, and the correction it made to the estimate
    (projection.Correction: the estimate it replaced, the realised bFCR since the previous point against the expected
    FCR). A stocking has no source: its weight is the supplier's or the hatchery's own."""
    kind: str
    day: date
    fish: int
    avg_weight_g: Decimal
    source: object = None
    sample_count: int = None
    sample_weight_kg: Decimal = None
    correction: object = None


def measured_points(projection, unit_id, batch_id):
    """THE measured points of a batch in a unit, oldest first: those of its current stay there (fold.Stay.points, the
    walk's own), whatever measured them. Every page that sets a plan or an estimate beside what was measured reads
    them here, so a new source (a biomass camera) is one more row of farm.WeightSource on a weighing line and no
    second path. The lines' sources and samples are the stock's read (stock.read.how_measured)."""
    stays = projection.walked.stays.get((unit_id, batch_id))
    if not stays:
        return []
    points = stays[-1].points
    # What was counted and weighed on a day in a cell is the cell's: no point of it to whoever may not read it (FED-LATE-2).
    shut = sealing.hidden_places(StockMovement, [(unit_id, point.day) for point in points])
    points = [point for point in points if (unit_id, point.day) not in shut]
    how = how_measured([point.line_id for point in points])
    corrections = {}
    for correction in projection.corrections(unit_id, batch_id):
        corrections[correction.day] = correction      # two weighings of one day: the later one's stands
    found = []
    for point in points:
        measured = how.get(point.line_id) or stock_measured()
        found.append(Measured(
            point.kind, point.day, point.fish, point.avg_weight_g, measured.source, measured.sample_count,
            measured.sample_weight_kg,
            corrections.get(point.day) if point.kind == PointKind.WEIGHING else None))
    return found


def book_on(unit, day):
    """The unit on `day` (fold.Day): the grams of its batches at the start and at the end of the day."""
    return books_on([unit.pk], day)[unit.pk]


def books_on(unit_ids, day):
    """{unit id: fold.Day} of several units on one day (`book_on`), in one walk."""
    days = _walk(unit_ids, [], [(unit_id, day) for unit_id in unit_ids], since=day).days
    return {unit_id: days[(unit_id, day)] for unit_id in unit_ids}


def threshold_of(unit, day, book):
    """The biomass (kg) a threshold on the day's feed reads (the 10 % acknowledgement, the owner's 8-G2 of 2026-12-06):
    each batch of `book` (fold.Day, the batches fed) at the growth model's estimate of the day, its fish those the day's
    feed was given to, at the start of the day (REVIEW-1 of core-fixes-4, M1: never those left after a harvest or a move
    later that day), at the average after the day's measured points (a weighing that day is the estimate: it restarts
    there) and before its feed (projection.ShareDay.capped_start_kg): the estimate whose growth
    never goes above the day's ration at any temperature (projection.ShareDay.capped_factor at the start of the day's
    feeding; REVIEW-06-08 M5: at a stand-in temperature feed above the ration still grows the estimate the pages show,
    and a threshold read against it would rise with the feed it questions), times its fish then; the one walk of that
    estimate (`estimated`: as the system, from the fish's measured point). A batch the walk has no estimate of that day
    (its fish all left the unit that day) is read at its book of the start of the day."""
    return thresholds_of({unit.pk: book}, day)[unit.pk]


def thresholds_of(books, day):
    """{unit id: Threshold} of several units on one day (`books`: {unit id: fold.Day}), each as `threshold_of` reads it, in
    one walk: what a treatment's dose is worked out on (farm.health.dose)."""
    days = estimated(list(books), [(unit_id, day) for unit_id in books]).days
    return {unit_id: _threshold(book, days.get((unit_id, day))) for unit_id, book in books.items()}


def _threshold(book, found):
    shares = {share.batch_id: share for share in (found.shares if found else [])}
    total, outside, feedings = ZERO, 0, set()
    for batch_id, grams in book.weights.items():
        share = shares.get(batch_id)
        if share is None:
            total += grams / 1000
        else:
            total += share.capped_start_kg
            outside = max(outside, share.outside_days)
            feedings |= share.counted_feedings
    return Threshold(total, outside, tuple(shares[batch_id] for batch_id in book.weights if batch_id in shares), frozenset(feedings),
                     frozenset(book.weights))


def day_rations(thresholds, day):
    """{key: DayRation or None} of `thresholds` ({(unit id, target): Threshold} of `day`): the day's whole ration of those very
    fish at the weight the threshold is read at, by the table and the temperature the meal board reads. None where the table of
    one of the batches gives none that day (no table, a temperature outside it, a fast), so that no part is taken for the whole;
    and where the person looking may not read the table (`project`): a question must not tell them of a trial's."""
    def ration(shares, batches):
        found = [share for share in shares if share.batch_id in batches]
        if not batches or {share.batch_id for share in found} != batches or any(share.start.sfr is None for share in found):
            return None
        return DayRation(sum((share.capped_start_kg * share.start.sfr.value / HUNDRED for share in found), ZERO),
                         '; '.join(dict.fromkeys(str(share.start.temperature_said) for share in found)))
    if not _something_hidden():
        return {key: ration(each.shares, each.batches) for key, each in thresholds.items()}
    units = sorted({unit_id for unit_id, _target in thresholds}, key=str)
    days = project(units, [(unit_id, day) for unit_id in units]).days
    return {key: ration(days[(key[0], day)].shares if (key[0], day) in days else (), each.batches)
            for key, each in thresholds.items()}


@dataclass(frozen=True)
class DayRation:
    """What the feeding table gives the fish fed on a day (`day_rations`): the kilos, and the temperature it is read at, in
    words."""
    kg: Decimal
    at: str


@dataclass(frozen=True)
class Threshold:
    """What the 10 % acknowledgement reads (`threshold_of`): the biomass (kg), the most feeding days a batch of it was
    fed outside the table since its measured point (8-G1), which its question says (REVIEW-1 of core-fixes-4, L3), the
    fish it is of (`shares`: projection.ShareDay), the ids of the feedings on the days it counts, and the batches fed (`batches`:
    one that left the unit that day has no share)."""
    biomass_kg: Decimal
    outside_days: int = 0
    shares: tuple = ()
    feedings: frozenset = frozenset()
    batches: frozenset = frozenset()

    @property
    def anchor(self):
        """The measured point the estimate runs from, in the words and the language of the moment (`anchor_of`)."""
        return anchor_of(self.shares)

    @property
    def measured_on(self):
        return min((share.measured_on for share in self.shares if share.measured_on is not None), default=None)

    def outside_said_to(self, user):
        """Its days fed outside the table, in words, as said to `user` (`counts_shown`); '' when none."""
        if not self.outside_days:
            return ''
        [counted] = counts_shown(user, self.feedings)
        return outside_said(self.outside_days, counted)


def anchor_of(shares):
    """The measured point an estimate of `shares` (projection.ShareDay) runs from, in words ('' with none): the oldest,
    "as stocked on 22.11.2026" when it is a stocking's mean weight, "the weighing on 22.11.2026" otherwise (a weighing, a
    grading's measured fish), with the fish weighed where they are known ("the weighing of 50 fish on …"). What a question says its estimate is ("… (as stocked on 22.11.2026 and the growth since)"),
    never "the last weighing" of fish that were never weighed (the coordinator's call of 2026-12-12)."""
    points = [(share.measured_on, share.as_stocked and share.last_weighed == share.measured_on, share.batch_id)
              for share in shares if share.measured_on is not None]
    if not points:
        return ''
    oldest = min(on for on, _stocked, _batch_id in points)
    stocked = all(was for on, was, _batch_id in points if on == oldest)
    if any(day_unread(batch_id, oldest) for on, _stocked, batch_id in points if on == oldest):
        return _('as stocked, the day not shown') if stocked else _('a weighing, the day not shown')
    if stocked:
        return _('as stocked on %(date)s') % {'date': shown_date(oldest)}
    return sampled.weighing_said(sampled.fewest(share.sample for share in shares if share.measured_on == oldest == share.last_weighed),
                                 shown_date(oldest))


def threshold_biomass_kg(unit, day, book):
    """The biomass (kg) the 10 % acknowledgement reads (`threshold_of`)."""
    return threshold_of(unit, day, book).biomass_kg


def fed_outside(records):
    """The ids of those of `records` given while the water was outside the feeding table, credited as growth up to the
    ration of its nearest column (8-G1: projection.Projector.outside): what the records list marks. One walk of their
    units' lineage, as the board's."""
    records = list(records)
    days = sorted({(record.unit_id, record.date) for record in records}, key=str)
    if not days:
        return set()
    # the walk of the listed records' days, from the measured points their fish run from (REVIEW-1 of core-fixes-4, M3):
    # a day's feedings are credited whatever came before that point, so the marks are the whole walk's
    walked = estimated({unit_id for unit_id, _day in days}, days)
    return walked.projector.outside & {record.pk for record in records}


def split_of(records):
    """{record id: {batch id: kg}}: the batches each record fed and their part of it."""
    unit_ids = {record.unit_id for record in records}
    if not unit_ids:
        return {}
    return _walk(unit_ids, [Feeding(record.pk, record.unit_id, record.date, record.amount_kg, target=record.target)
                            for record in records], since=min(record.date for record in records)).split


def batches_fed(records):
    """{record id: the batches it fed (`split_of`), by their code}: what the records list and its file name."""
    split = split_of(records)
    batches = batches_of({batch_id for parts in split.values() for batch_id in parts})
    return {pk: sorted((batches[batch_id] for batch_id in parts), key=lambda batch: batch.code) for pk, parts in split.items()}


def fed(units, first, last):
    """{(unit id, batch id, feed id): kg} of the live feedings of `units` dated from `first` to `last`, each split
    among the batches it fed as `split_of` splits it (the batches in the unit at the start of its day, by their book
    biomass then). The reports read the feed of a period here, never from the records' own kilos."""
    records = list(FeedingRecord.objects.filter(unit__in=list(units), date__gte=first, date__lte=last))
    feed_of = {record.pk: (record.unit_id, record.feed_id) for record in records}
    found = {}
    for record_id, parts in split_of(records).items():
        unit_id, feed_id = feed_of[record_id]
        for batch_id, kilos in parts.items():
            key = (unit_id, batch_id, feed_id)
            found[key] = found.get(key, ZERO) + kilos
    return found


def records_of_batch(batch, records):
    """The ids of `records` (a queryset) that fed `batch`: those whose split gives it a part."""
    unit_ids = set(StockMovement.objects.filter(batch=batch, operation__is_deleted=False)
                   .values_list('unit_id', flat=True))
    candidates = list(records.filter(unit_id__in=unit_ids, date__gte=batch.input_date))
    return [pk for pk, parts in split_of(candidates).items() if batch.pk in parts]


# ---- the last feeding of the fish ----------------------------------------------------------------
@dataclass(frozen=True)
class LastFed:
    """When fish were last fed: the moment on the clock of the feeding's site (its date and time; a record
    without a time counts from the end of its day, so a fast is never overstated) and the record. `hidden`: it was given in
    confidential work the person looking may not read: a fast counts from it all the same, and no page says its day, its
    hour or its unit (`FED_HIDDEN`)."""
    moment: datetime
    record: FeedingRecord
    hidden: bool = False

    @property
    def timed(self):
        return self.record.time is not None


def fed_moment(record):
    """A feeding's moment on its site's clock: its date and time, or the end of its day without a time. A time of the hour
    the clocks go back is there twice, and one of the hour they go forward not at all; the record keeps the time as it
    was typed, so it is read as the later of its two instants (core.dates.on_clock_or_later, beside the one check of a
    wall time on a clock), so a fast is never overstated (review 2 of core-fixes-2, L1: the earlier reading made a fast
    an hour longer than it may have been)."""
    if record.time is None:
        return start_of(record.date + timedelta(days=1), record.unit)
    return on_clock_or_later(datetime.combine(record.date, record.time), zone_of(record.unit.production_department.site))


def first_fed_after(batch_ids):
    """{(unit id, day): the day of the first feeding in the unit after it, None while there is none} for each day on which fish of these
    batches came into a unit: fish that came in on a day have been fed there from then on (a feeding of the day they came may have been
    given before them). One query, however many batches. Read as the system, as the ledger is (farm.stock.read._read_lines): what it
    decides, which water limits count (farm/water/stages.py), is the same whoever looks."""
    fed = FeedingRecord.objects.filter(unit_id=OuterRef('unit_id'), date__gt=OuterRef('operation__date')).order_by('date')
    came = (live_lines().filter(batch_id__in=batch_ids, count_delta__gt=0).order_by()
            .annotate(fed=Subquery(fed.values('date')[:1])).values_list('unit_id', 'operation__date', 'fed').distinct())
    with sealing.system('the first feeding of a batch: which water limits count for it'):
        return {(unit_id, day): first for unit_id, day, first in came}


@dataclass(frozen=True)
class Where:
    """A unit the fish now in another unit were in, and over which days (both included): the unit handled since they
    came into it, the unit they came from up to the day they left it, and so on back along their own path."""
    unit_id: object
    first: date
    last: date


@dataclass
class _Stay:
    """A batch in a unit from the line that brought fish of it in while it had none there (`at`: that line's place in
    the ledger's order, `since`: its day), and the transfers that brought more of it in during the stay (`arrivals`:
    (the arriving line's place, its day, the unit the fish left, the place of the line they left it by), in order)."""
    at: int
    since: date
    arrivals: list = field(default_factory=list)


class Paths:
    """Where fish were, back along their own path: the ledger's lines indexed ONCE, in the ledger's own order
    (farm.stock.fold.operations: the day, then the order the operations were entered, the order they happened in),
    for every unit asked afterwards (`where`). A transfer has a day and no time, so a path is cut at a PLACE in that
    order, never at a day: fish that left a unit by one transfer were in it up to that transfer, whatever was entered
    for the unit later the same day (a unit emptied and refilled on one day, a move there and back, a grading day:
    read by day, the lines after the move were taken for the stay the fish left, and their last feeding was lost,
    review F-02). Indexed once whatever the number of units (review F-04: once per unit, a units list of 200 units
    cost 60 times one of 25)."""

    def __init__(self, lines):
        self.days = []                           # the day of every line, in the ledger's order: where a day ends
        self.stays = defaultdict(list)           # (unit, batch) -> [_Stay], oldest first
        running = defaultdict(int)
        left = {}                                # (operation, pair) -> (the unit a transfer's fish left, that line's place)
        for op, op_lines in operations(lines):
            for line in op_lines:
                place, key = len(self.days), (line.unit_id, line.batch_id)
                self.days.append(op.date)
                if line.count_delta > 0 and running[key] <= 0:     # a new stay: what came before is not these fish
                    self.stays[key].append(_Stay(place, op.date))
                running[key] += line.count_delta
                if line.kind == MovementKind.TRANSFER_OUT:
                    left[(op.id, line.pair)] = (line.unit_id, place)
                elif line.kind == MovementKind.TRANSFER_IN and (op.id, line.pair) in left:
                    source, out = left[(op.id, line.pair)]
                    if source != line.unit_id:
                        self.stays[key][-1].arrivals.append((place, op.date, source, out))

    def where(self, unit_id, batch_ids, day, since=None):
        """[Where] of the fish of `batch_ids` that are in `unit_id` on `day` (after every line dated `day` or before).
        For each batch, the unit itself from the start of its stay there to `day`; for every arrival of that stay by a
        transfer, the unit it came from, from the start of the batch's stay THERE (the stay the fish left: the one
        going on just before the line they left by) to the day of the move (the move has no time, so its day counts in
        both units: a fast is never overstated), and so on back. A unit the fish were never in, and their old unit
        after they left it, are not in it: a sibling group fed elsewhere after a split does not break the fast of the
        fish handled (flow fault S-01). Nothing before `since` is followed."""
        found = {}                               # (unit, batch, the stay's place) -> [the stay's day, the last day]
        followed = {}                            # the same -> the place its arrivals are followed up to
        todo = [(unit_id, batch_id, bisect_right(self.days, day), day) for batch_id in batch_ids]
        while todo:
            unit, batch, cut, last = todo.pop()
            if since is not None and last < since:
                continue
            stays = self.stays.get((unit, batch), ())
            index = bisect_left(stays, cut, key=lambda stay: stay.at) - 1      # the stay going on before the cut
            if index < 0:
                continue
            stay = stays[index]
            key = (unit, batch, stay.at)
            if key in found:
                found[key][1] = max(found[key][1], last)
            else:
                found[key] = [stay.since, last]
            start = followed.get(key, 0)
            if cut <= start:
                continue                         # this stay's arrivals before the cut are followed already
            followed[key] = cut
            for _place, moved_on, source, out in stay.arrivals[bisect_left(stay.arrivals, (start,)):
                                                               bisect_left(stay.arrivals, (cut,))]:
                todo.append((source, batch, out, moved_on))
        return [Where(unit, first if since is None else max(first, since), last)
                for (unit, _batch, _at), (first, last) in found.items()]


def fed_where(lines, unit_id, batch_ids, day, since=None):
    """`Paths(lines).where(...)` for one unit: [Where] of the fish of `batch_ids` in `unit_id` on `day`."""
    return Paths(lines).where(unit_id, batch_ids, day, since)


def last_fed_of(asked, lines=None, target=FeedTarget.PRODUCTION):
    """{unit id: LastFed or None}: THE reader of when the fish in a unit were last fed, for every page and check
    that says it (the handling check and its acknowledgement, the earliest harvest date, the units list, the drawer, the
    production plans, the cards). `asked`: [(unit, day, the ids of its batches of `target` that day, since or None)];
    which target a handling or a figure is of: `handled`.

    The fast is of the FISH IN THE UNIT, not of a batch across every unit it was ever in (flow fault S-01; the owner,
    14.11.2026: fish of two batches in one unit are one group, one fast for the unit whichever batch a dialog names):
    the feedings of their target in the units and days `fed_where` gives for each batch in the unit, on or before
    `day`; the latest of them decides (the least-fasted fish: they cannot be handled apart). A cleaner fish's feeding
    is not the production fish's, nor theirs its own (FED-V1: lumpfish moved out of a salmon cage were said to have fasted
    as long as the salmon). One ledger read (none when the caller holds the lines of these batches already: `lines`, a walk's),
    indexed once (`Paths`), and one query of the feedings, for all the units asked: each answer's record and moment
    come from that one read, so a feeding voided or changed while it runs cannot break or split the answer.

    **Read as stored, whoever asks** (FED-LATE-2), as a medicine withdrawal is: fish fed yesterday in a trial's cell were said
    to have fasted since before it to whoever may not read the trial, and a harvest of them was let through without a
    question. What they may not read of it is marked (`LastFed.hidden`), and said without its day."""
    asked = list(asked)
    found = {unit.pk: None for unit, _day, _ids, _since in asked}
    batch_ids = {batch_id for _unit, _day, ids, _since in asked for batch_id in ids}
    if not batch_ids:
        return found
    paths = Paths(ledger(batch_ids) if lines is None else [line for line in lines if line.batch_id in batch_ids])
    places = {unit.pk: paths.where(unit.pk, ids, day, since) for unit, day, ids, since in asked}
    every = [place for found_for in places.values() for place in found_for]
    if not every:
        return found
    # ONE read of the candidates (`_newest_fed`), every column of each (they are never all built as records): each
    # weighed by the one rule (`fed_moment`) on its unit's clock, and only the winners built as records, from the very
    # rows read. So a feeding voided, deleted or changed meanwhile can neither be missing from the answer nor disagree
    # with its own moment: the answer is of that one snapshot, as when the records were read whole. (The units are read
    # beside it: no feeding names a unit that is not there, the database refuses a hard delete of one. A unit of the
    # fish's path hidden from the person today is read for its clock, and named as a restricted unit: `_lineage_units`,
    # `_restricted`; its feedings dated before its cell are open to everyone, sealing-hotfix REVIEW-1 H-1.)
    unit_ids = {place.unit_id for place in every}
    units, seen = _lineage_units(unit_ids)
    columns = [column.attname for column in FeedingRecord._meta.concrete_fields]
    at = {name: columns.index(name) for name in ('id', 'unit_id', 'date', 'time', 'created_at')}
    by_unit = defaultdict(list)
    hiding = _something_hidden()
    with _as_stored(hiding):
        rows, read = _newest_fed(every, target, columns)
    for row in read:
        weighed = _Fed(row[at['id']], row[at['date']], row[at['time']], row[at['created_at']],
                       units[row[at['unit_id']]], row)
        by_unit[row[at['unit_id']]].append((weighed, fed_moment(weighed)))
    for unit_id, where in places.items():
        counted = {each.pk: (each, moment) for place in where for each, moment in by_unit.get(place.unit_id, ())
                   if place.first <= each.date <= place.last}
        if counted:
            # the latest in real time (review 3 of core-fixes-2, L5: two moments of one zone compare by the wall)
            winner, moment = max(counted.values(), key=lambda each: (each[1].astimezone(UTC), each[0].created_at))
            record = FeedingRecord.from_db(rows.db, columns, winner.row)
            record.unit = winner.unit if winner.unit.pk in seen else _restricted(winner.unit)
            found[unit_id] = LastFed(moment, record)
    shut = sealing.hidden_places(FeedingRecord, [(fed.record.unit_id, fed.record.date) for fed in found.values() if fed]) \
        if hiding else ()
    return {unit_id: replace(fed, hidden=True) if fed and (fed.record.unit_id, fed.record.date) in shut else fed
            for unit_id, fed in found.items()}


def _newest_fed(places, target, columns):
    """(the queryset, its rows as `columns`) of the feedings of `target` among which the latest of each place (Where) is:
    those of the newest day fed in it, and of the day before that (a feeding without a time counts from the end of its day,
    so it can be as late as the first of the next). A stay is years of feedings and only its last one is asked for.

    Which day is the newest is one read and its feedings another: a feeding voided between the two leaves its day empty,
    and the days are asked again, so the answer is never "not fed" for fish that were."""
    unit, on = columns.index('unit_id'), columns.index('date')
    for _again in range(10):
        newest = _newest_days(places, target)
        units_on = defaultdict(set)
        for unit_id, day in newest:
            units_on[day].add(unit_id)
        condition = Q(pk__in=[])
        for day, unit_ids in units_on.items():
            condition |= Q(unit_id__in=unit_ids, date__in=[day - timedelta(days=1), day])
        rows = FeedingRecord.objects.filter(condition, target=target)
        read = list(rows.values_list(*columns)) if newest else []
        if newest <= {(row[unit], row[on]) for row in read}:
            return rows, read
    raise RuntimeError('The last feedings changed each time they were read.')


def _newest_days(places, target):
    """{(unit id, the newest day a live feeding of `target` was given in it on or before the last day of a place)} of
    `places` (Where), none before the place's first day. One statement: a look back from each last day along the unit's
    records."""
    first_of = defaultdict(dict)                    # unit id -> {the last day of a place in it: the earliest first day}
    for place in places:
        days = first_of[place.unit_id]
        days[place.last] = min(days.get(place.last, place.first), place.first)
    spans = {unit_id: sorted((first, last) for last, first in days.items()) for unit_id, days in first_of.items()}
    bounds, looks = {}, {}
    for index in range(max(map(len, spans.values()))):
        for end, name in enumerate((f'since_{index}', f'until_{index}')):
            bounds[name] = Case(*(When(pk=unit_id, then=Value(own[index][end])) for unit_id, own in spans.items()
                                  if index < len(own)), output_field=DateField())
        looks[f'newest_{index}'] = Subquery(FeedingRecord.objects.filter(
            unit=OuterRef('pk'), target=target, date__gte=OuterRef(f'since_{index}'), date__lte=OuterRef(f'until_{index}'),
        ).order_by('-date').values('date')[:1])
    rows = sealing.unsealed(Tank).filter(pk__in=list(spans)).annotate(**bounds).annotate(**looks).values_list('pk', *looks)
    return {(unit_id, day) for unit_id, *days in rows for day in days if day is not None}


@dataclass(frozen=True)
class _Fed:
    """A feeding as `last_fed_of` weighs it: what `fed_moment` reads, its entry time for a tie, its unit, and `row`, all
    its columns as read, from which a winner is built."""
    pk: object
    date: date
    time: time
    created_at: datetime
    unit: object
    row: tuple


@dataclass(frozen=True)
class Handled:
    """The fish of a unit a handling handles, or a figure is of: the ids of its batches of one target, and that target
    (FeedTarget): whose feedings are theirs."""
    batch_ids: frozenset
    target: str = FeedTarget.PRODUCTION


def handled(unit, day, batch=None):
    """The fish a handling of `unit` on `day` handles (Handled): the batches of its target (fold.Day.target_of: the cleaner
    fish when `batch`, the one it names, is one of them or when the unit holds nothing else; else the production fish) in it
    at the start of the day or at its end (fish that arrive on the day are handled with the others)."""
    return handled_of([(unit, day, batch)])[(unit.pk, day, batch.pk if batch is not None else None)]


def handled_of(asked):
    """{(unit id, day, batch id or None): Handled} of `handled` for every (unit, day, batch or None) asked, from one walk of
    the units (a page of fifty units reads the ledger once, not fifty times)."""
    asked = list(asked)
    if not asked:
        return {}
    days = _walk({unit.pk for unit, _day, _batch in asked}, [], [(unit.pk, day) for unit, day, _batch in asked],
                 since=min(day for _unit, day, _batch in asked)).days
    found = {}
    for unit, day, batch in asked:
        named, book = batch.pk if batch is not None else None, days[(unit.pk, day)]
        fish = book.of(target := book.target_of(named))
        found[(unit.pk, day, named)] = Handled(frozenset(fish.start) | frozenset(fish.end), target)
    return found


def last_fed_at(unit, day, since=None, batch=None):
    """The latest feeding (LastFed) of the fish in `unit` on or before `day`, back to `since`; None when no record fed
    them (`last_fed_of`, for one unit). `batch`: the one a handling names, which says whether its fish are the cleaner fish
    beside the production fish; the fast is the group's, never one batch's."""
    fish = handled(unit, day, batch)
    return last_fed_of([(unit, day, fish.batch_ids, since)], target=fish.target)[unit.pk]


# ---- FCR -----------------------------------------------------------------------------------------
def _last_on(points, day):
    """The index of the last measured point on `day` (the state at the end of that day), else None."""
    found = [index for index, point in enumerate(points) if point.day == day]
    return found[-1] if found else None


def window(stay, first=None, last=None):
    """The stay's FCR window: from its first measured point to its last weighing (or the harvest that closed it).
    Fish moved unweighed before the last weighing (fold `moves`): from the first point after that move, or, with no point between,
    the whole stay, which then says so and has no growth (Window.unweighed_move).
    A bound `first` or `last` (a day) puts that end on the stay's measured point of that day (the last of the day);
    a day without a measured point gives None, never an interpolated one, and so does a window that would not
    start before it ends. Unbounded it is the whole stay's."""
    points = stay.points
    start = (0 if points else None) if first is None else _last_on(points, first)
    if start is None:
        return None
    if last is None:
        ends = [index for index, point in enumerate(points) if index > start
                and point.kind in (PointKind.WEIGHING, PointKind.CLOSE)]
        end = ends[-1] if ends else None
    else:
        end = _last_on(points, last)
    if end is None or end <= start:
        return None
    if first is None:
        start = next((index for index in range(start, end) if points[index].moves == points[end].moves), start)
    start, end = points[start], points[end]
    return Window(start, end, stay.fed_kg(start.day, end.day, closing=end.kind == PointKind.CLOSE))


def measured_on(unit_ids, day):
    """{(unit id, batch id)} of the batches in these units whose stay has a measured point (stocking, fish graded in, a
    weighing, the harvest that closed it) on `day`: a window can start or end there (`window`)."""
    unit_ids = list(unit_ids)
    walked = _walk(unit_ids, [], since=day)
    return {key for key, stays in walked.stays.items()
            if key[0] in unit_ids and any(point.day == day for stay in stays for point in stay.points)}


def windows_in(unit_ids, first=None, last=None):
    """{(unit id, batch id): Window} of the batches that were in these units, over the days `first` and `last`
    (window(): each a day with a measured point of the stay, else the share has no window; None: the stay's own
    end). One walk of the units' feeding from `first` on. A batch that came into a unit more than once has the
    window of its latest stay that has one. A replicate's FCR is `Conversion` of the windows of its tanks."""
    unit_ids = list(unit_ids)
    walked = _walk(unit_ids, feedings(unit_ids, since=first), since=first)
    found = {}
    for key, stays in walked.stays.items():
        if key[0] not in unit_ids:           # the ledger follows the batches into other units too
            continue
        for stay in stays:
            made = window(stay, first, last)
            if made is not None:
                found[key] = made
    return found


@dataclass
class Conversion:
    """Feed conversion over windows: ΣF / ΣG (bFCR) and ΣF / Σ economic gain (eFCR)."""
    windows: list = field(default_factory=list)
    weighed_once: bool = False        # no window yet, and fish of it weighed once since they came in (ShareFeeding)
    withheld: bool = False            # a window holds feed or fish hidden from the person looking: none is given (ShareFeeding)

    @property
    def feed_kg(self):
        return sum((item.feed_kg for item in self.windows), ZERO)

    @property
    def moved_unweighed(self):
        """Whether the growth of one of its windows is not known, fish having been moved unweighed: nor is the sum's."""
        return any(item.unweighed_move for item in self.windows)

    @property
    def gain_kg(self):
        return sum((item.gain_kg for item in self.windows), ZERO)

    @property
    def economic_gain_kg(self):
        return sum((item.economic_gain_kg for item in self.windows), ZERO)

    @property
    def biological(self):
        return None if self.moved_unweighed else ratio(self.feed_kg, self.gain_kg)

    @property
    def economic(self):
        return None if self.moved_unweighed else ratio(self.feed_kg, self.economic_gain_kg)

    def _why(self, gain):
        if self.withheld:
            return STAY_HIDDEN
        if not self.windows:
            return WEIGHED_ONCE if self.weighed_once else UNWEIGHED
        if self.moved_unweighed:
            return MOVED_UNWEIGHED
        if self.feed_kg <= 0:
            return UNFED
        return NO_GAIN if gain <= 0 else ''

    @property
    def why_no_biological(self):
        return self._why(self.gain_kg)

    @property
    def why_no_economic(self):
        return self._why(self.economic_gain_kg)


@dataclass
class ShareFeeding:
    """A batch in a unit now: the feed of its current stay and its FCR window. To a person outside a confidential trial the
    tank was in, a figure is not said when the trial's feed or fish are in it (FED-LATE-2), as the stay's survival is not
    (BatchShare.stay_seen): the feed of the stay when a feeding of it is hidden (`fed_seen`), the window, its feed, its
    growth and both FCRs when a feeding or a stock line of its days is (`withheld`, and `window` is None). A window before
    the trial, or one that starts after it, is whole and stays."""
    batch: object
    stay: object
    window: Window = None
    cleaner: bool = False
    fed_seen: bool = True
    withheld: bool = False

    @property
    def fed_kg(self):
        return self.stay.fed_kg() if self.fed_seen else None

    @property
    def conversion(self):
        return Conversion([self.window] if self.window else [], self.weighed_once, self.withheld)

    @property
    def weighed_once(self):
        """Fish moved in and weighed once since (FED-9): that weighing is the window's start, not its end."""
        return (self.window is None and not self.withheld
                and any(point.kind == PointKind.WEIGHING for point in self.stay.points))


def _share_feeding(unit_id, share, stay, unread):
    """The ShareFeeding of a share (stock.read.BatchShare) of the unit now, from its `stay` as stored. `unread`: the days of
    the unit's feedings hidden from the person looking."""
    made, fed = window(stay), unread & stay.feed.keys()
    withheld = made is not None and (any(made.start.day <= day <= made.end.day for day in fed) or not (
        share.reads is None or share.reads.between(unit_id, share.batch.pk, made.start.day, made.end.day)))
    return ShareFeeding(share.batch, stay, None if withheld else made, share.cleaner, not fed, withheld)


@dataclass
class Week:
    """The unit's last WEEK days (the drawer): what it was fed today and over the days, and the feed rate. Of days of which
    some lie in a cell the person looking may not read (`withheld`), neither the feed nor the rate is given: the sum of the
    other days is not the week's, and the whole gives the cell's away (FED-LATE-2)."""
    first: date
    today_kg: Decimal
    today_meals: int          # None unless every record of today says its meals
    kg: Decimal               # None: withheld
    biomass_days_kg: Decimal  # the sum of B over the days with fish
    feed: object              # the feed of the latest record of the current stay
    withheld: bool = False
    feed_hidden: bool = False      # the latest record of the stay is hidden from them: no older feed is called the one in use

    @property
    def sfr(self):
        return HUNDRED * self.kg / self.biomass_days_kg if self.biomass_days_kg and not self.withheld else None


@dataclass
class UnitFeeding:
    """The feeding figures of a unit with fish; for a detailed unit (the drawer, a detailed card) also its last WEEK days, today's ration
    (projection.UnitDay) and the corrections of its weighings."""
    today: date
    last_fed: date = None
    last_fed_in: object = None     # the unit that feeding was in, when it is not this one (the fish were moved in since)
    last_fed_hidden: bool = False  # it was given in confidential work the person may not read (LastFed.hidden): no day, no unit
    shares: list = field(default_factory=list)
    week: Week = None
    ration: object = None
    corrections: list = field(default_factory=list)

    @property
    def conversion(self):
        """Over the windows of its own fish's shares (`own`); a share without one is left out of both sums. None when one of
        them is withheld: the others' alone would be said as the unit's."""
        if any(share.withheld for share in self.own):
            return Conversion(withheld=True)
        return Conversion([share.window for share in self.own if share.window],
                          any(share.weighed_once for share in self.own))

    @property
    def own(self):
        """The shares its figures are of: the production fish's, or the cleaner fish's when they are alone in it (D-1)."""
        return [share for share in self.shares if not share.cleaner] or self.shares

    @property
    def unweighed(self):
        """The batches of its own fish without a window (named in the drawer)."""
        return [share.batch for share in self.own if not share.window]


def figures(stock, details=(), ration=False, corrected_from=None):
    """{unit id: UnitFeeding} of the units with fish (`stock`: read.stock_of). For each unit of `details` (Tank
    objects) also its last WEEK days (`weeks`) and today's ration (projection.UnitDay); with `ration`, today's ration of
    every unit with fish. `corrected_from`: the first day a page lists weighings of; then also the corrections of the
    weighings of the fish that were in the units of `details` since, whole (None: the page prints none, and none is said).

    Each walk reads no more than it needs: every unit's feed since the stays of its fish began, summed by day, for its FCR;
    the rations from the last measured points (`rations_today`), for the page, the drawer and a wall of cards alike; and only for the
    corrections the whole lives of the fish of the detailed units.

    The feed is walked as stored, whoever asks, and **a figure that rests on feed or fish hidden from the person is not said**
    (FED-LATE-2): made of the rest it is wrong (an FCR too good, a feed rate too low), made of all of it it gives the
    trial's feed and its dead away, by a subtraction. Each says why in its place: `ShareFeeding`, `Week`, `LastFed`."""
    if not stock:
        return {}
    unit_ids = list(stock)
    today = {unit_id: local_today(item.unit) for unit_id, item in stock.items()}
    since = {unit_id: min(share.since for share in item.shares) for unit_id, item in stock.items()}
    detailed = [unit for unit in details if unit.pk in stock]
    days = []
    for unit in detailed:
        first = today[unit.pk] - timedelta(days=WEEK - 1)
        days += [(unit.pk, first + timedelta(days=n)) for n in range(WEEK)]
        since[unit.pk] = min(since[unit.pk], first)
    with _as_stored(_something_hidden()):
        fed_days = _fed_by_day(since)
        walked = _walk(unit_ids, fed_days, days, since=since)
    # the days of these, and of the week, that lie in a cell the person may not read (none, and not asked, for most people)
    shut = sealing.hidden_places(FeedingRecord, [*((fed.unit_id, fed.date) for fed in fed_days), *days])
    unread = defaultdict(lambda: defaultdict(set))       # unit id -> target -> the days of feed hidden from them
    for fed in fed_days:
        if (fed.unit_id, fed.date) in shut:
            unread[fed.unit_id][fed.target].add(fed.date)
    ids, lives, rations = [unit.pk for unit in detailed], None, {}
    if detailed and corrected_from is not None:
        lives = project(ids, [(pk, today[pk]) for pk in ids], since=corrected_from)
        rations = {pk: lives.days.get((pk, today[pk])) for pk in ids}
    asked = {pk: stock[pk] for pk in (unit_ids if ration else ids) if pk not in rations}
    if asked:
        rations.update(rations_today(asked))
    # When the fish in each unit were last fed: the one reader (`last_fed_of`), so the list, the drawer, the plans and
    # the cards say what the handling check says (fish moved in bring their last meal in their old unit). It reads the
    # lines the walk has just folded (every batch in these units since the stays began): no second read of the ledger, so a
    # page or a wall of cards costs the queries it cost before (monitoring's recorded counts, review F-01).
    last = last_fed_in(stock, lines=walked.lines)
    result = {}
    for unit_id, item in stock.items():
        fed = last.get(unit_id)
        said = fed if fed and not fed.hidden else None
        unit = result[unit_id] = UnitFeeding(today[unit_id], said.record.date if said else None,
                                             said.record.unit if said and said.record.unit_id != unit_id else None,
                                             bool(fed and fed.hidden))
        for share in item.shares:
            unit.shares.append(_share_feeding(unit_id, share, walked.stays[(unit_id, share.batch.pk)][-1],
                                              set().union(*unread[unit_id].values())))
        unit.ration = rations.get(unit_id)
    for unit, week in weeks(detailed, stock, today, walked, shut, unread).items():
        result[unit.pk].week = week
        result[unit.pk].corrections = lives.corrections(unit.pk) if lives is not None else []
    return result


def last_fed_in(stock, lines=None):
    """{unit id: LastFed or None} of the units with fish (`stock`: read.stock_of): what `figures` says of each as its
    last feeding, `last_fed_of` the fish counted in it on its today, back to any day. A page that shows nothing else of
    the figures (the production plans) asks this alone and walks no feeding; `lines`: the ledger lines of these batches
    when the caller has them (a walk's)."""
    asked = defaultdict(list)
    for item in stock.values():
        fish = _own(item)
        asked[fish.target].append((item.unit, local_today(item.unit), fish.batch_ids, None))
    return {unit_id: fed for target, units in asked.items()
            for unit_id, fed in last_fed_of(units, lines=lines, target=target).items()}


def own_shares(item):
    """The shares of a unit's stock (stock.read.UnitStock) its feeding is planned and said of: those its stock figures
    count, or its cleaner fish when they are alone in it (D-1; FED-3, FED-C1: a tank of lumpfish fed every day said it was
    never fed, and the feed plan left it out)."""
    return item.counted or list(item.shares)


def _own(item):
    """`own_shares` as a feeding is asked for them (Handled)."""
    shares = own_shares(item)
    return Handled(frozenset(share.batch.pk for share in shares), shares[0].target if shares else item.target)


def weeks(units, stock, today, walked, shut, unread):
    """{unit: Week} of the units (Tank objects with fish, `stock` and `today` by unit id, `walked` the walk that
    kept their last WEEK days): two queries for all of them, the records of the days and the feed in use. What is hidden
    from the person: `shut`, the (unit id, day) in a cell, and `unread`, the days fed in one by unit and target."""
    if not units:
        return {}
    ids = [unit.pk for unit in units]
    first = {unit.pk: today[unit.pk] - timedelta(days=WEEK - 1) for unit in units}
    # The production fish's feed against their biomass; the cleaner fish's feedings are theirs (D-1, D-2), and the unit's
    # when they are alone in it (`_own`).
    target = {unit_id: _own(stock[unit_id]).target for unit_id in ids}
    theirs = Q()
    for each in set(target.values()):
        theirs |= Q(unit_id__in=[unit_id for unit_id in ids if target[unit_id] == each], target=each)
    records = {unit_id: [] for unit_id in ids}
    for record in FeedingRecord.objects.filter(theirs, date__gte=min(first.values())).select_related('feed'):
        if record.date >= first[record.unit_id]:
            records[record.unit_id].append(record)
    # The latest record of each unit's current stay: the feed in use (the record order of FeedingRecord.Meta).
    stays = min((stock[unit_id].since for unit_id in ids if stock[unit_id].since), default=max(today.values()))
    latest = {record.unit_id: record for record in
              FeedingRecord.objects.filter(theirs, date__gte=stays).select_related('feed')
              .order_by('unit_id', *FeedingRecord._meta.ordering).distinct('unit_id')}
    found = {}
    for unit in units:
        mine, day = records[unit.pk], today[unit.pk]
        of_today = [record for record in mine if record.date == day]
        meals = [record.meals for record in of_today]
        current = latest.get(unit.pk)
        in_use = current if current is not None and stock[unit.pk].since and current.date >= stock[unit.pk].since \
            else None
        span = [first[unit.pk] + timedelta(days=n) for n in range(WEEK)]
        biomass = {each: walked.days[(unit.pk, each)].of(target[unit.pk]).biomass_kg for each in span}
        hidden = unread[unit.pk][target[unit.pk]]
        withheld = bool(hidden & biomass.keys()) or any(biomass[each] for each in span if (unit.pk, each) in shut)
        later = max((each for each in hidden if stock[unit.pk].since and each >= stock[unit.pk].since), default=None)
        feed_hidden = later is not None and (in_use is None or in_use.date < later)
        found[unit] = Week(
            first=first[unit.pk],
            today_kg=sum((record.amount_kg for record in of_today), ZERO),
            today_meals=sum(meals) if meals and None not in meals else None,
            kg=None if withheld else sum((record.amount_kg for record in mine if record.date <= day), ZERO),
            biomass_days_kg=sum(biomass.values(), ZERO),
            feed=in_use.feed if in_use and not feed_hidden else None,
            withheld=withheld, feed_hidden=feed_hidden,
        )
    return found


# ---- the meal board's lines ---------------------------------------------------------------------------------
def drift(today, measured_on):
    """How far the estimate has run since its measured point (owner decision Q6; the days are the platform owner's:
    core.platform.weigh_days): '', 'soon' or 'now'."""
    if measured_on is None:
        return ''
    days = (today - measured_on).days
    soon, now = platform.weigh_days()
    return 'now' if days > now else 'soon' if days > soon else ''


def meal_lines(unit_day, batches, today):
    """The line of each batch of a unit's day (projection.UnitDay, None: no day): its ShareDay, its batch (`batches`:
    by id), why it has no ration, whether its fish are cleaner fish (marked as such; without a feeding table of their
    own they have no ration and no why, D-1), the drift of its estimate and the days since its measured point. The meal
    board and the monitoring cards print these and nothing computed beside them. On the first day of a fast that starts
    inside it, the line has its ration until that moment and the fast's why after it (`fast_said`).

    The day names its batches; `batches` is what the caller has (the unit's stock now) and may lack one: the day is the
    fold at the end of the unit's TODAY, the stock the fold of every line there is, so a line dated after today (a clock
    set back before the ledger's newest lines, a site whose time zone was moved a day behind) leaves a batch in the day
    that the stock no longer holds. Such a batch is read here, in one query for all of them, never a KeyError on a
    page."""
    shares = unit_day.shares if unit_day else []
    missing = {share.batch_id for share in shares} - batches.keys()
    if missing:
        batches = {**batches, **Batch.all_objects.select_related('species').in_bulk(missing)}
    return [{'share': share, 'batch': batches[share.batch_id], **fast_said(share, batches[share.batch_id]),
             'cleaner': batches[share.batch_id].species.is_cleaner_fish,
             'drift': drift(today, share.measured_on),
             # None too where the day is not for the person looking: that the fish must be weighed is said all the same
             'estimate_days': (today - share.measured_on).days
             if share.measured_on and not day_unread(share.batch_id, share.measured_on) else None}
            for share in shares]


def meal_of(lines):
    """The next meal of the fish of `lines` (`meal_lines`) together, as Record meal fills it in and a round's row says it: its
    kilos at the estimate now, to the gram (`amount_kg`), and the band's `feed` when their batches eat one; None when one of them
    has no ration or none has a meal to come."""
    due = [line['share'] for line in lines if line['share'].next_meal_kg is not None]
    if not due or any(line['share'].ration_kg is None for line in lines):
        return None
    feeds = {share.end.band.feed for share in due}
    return {'amount_kg': sum(share.next_meal_kg for share in due).quantize(Decimal('0.001'), ROUND_HALF_UP),
            'feed': feeds.pop() if len(feeds) == 1 else None}


def meal_notes(lines):
    """What is said beside the next meals of `lines` of the temperature they are read at (REVIEW-5 P5-1), as the meal board says
    it: each batch's source (`said`) and, for a stand-in, its warning (`stand_in`)."""
    return ration_notes([line for line in lines if line['share'].next_meal_kg is not None])


def ration_notes(lines):
    """`meal_notes` of every one of `lines` that has a ration, also one that is given or of a day that is over."""
    shares = [(line['batch'].code, line['share']) for line in lines if line['share'].ration_kg is not None]
    return {'stand_in': [f'{code}: {share.end.stand_in_note}' for code, share in shares if share.end.stand_in_note],
            'said': [f'{code}: {share.end.temperature_said}' for code, share in shares if not share.end.stand_in_note]
            + [f'{code}: {share.elsewhere_said}' for code, share in shares if share.elsewhere_said]}


def fast_said(share, batch):
    """What a line says of a batch's day (`why`, whether it is `fasting`, `feed_until`), the fast first whatever the
    ration's state (review 3 of core-fixes-2, F2: water outside the table hid the fast): on a day a fast covers whole,
    and on its first day once it has started (ShareDay.stopped), the fast's why; before that moment, why there is no
    ration if there is none, and until when the fish may be fed (the owner's decision of 2026-12-06)."""
    end = share.end
    fasts = end.fast is not None and (end.until is None or share.stopped) and not end.cleaner_fish
    feed_until = ''
    if end.until is not None and not share.stopped:
        # a feeding without a time on this first day is after the fast's start (REVIEW-06-08 L7): said beside it
        untimed = end.fast.untimed_said()
        feed_until = fasting.feed_until_text(end.until, end.fast.item.unit) + (f'. {untimed}' if untimed else '')
    return {'why': end.fast.why() if fasts else end.why(batch), 'fasting': fasts, 'feed_until': feed_until}


def recorded_on(unit_ids, day):
    """{(unit id, target): [the live feedings of `day`, the first entered first]} of these units, each with its feed and who
    recorded it, as the person looking may read them: what a round's row shows beside the amount to enter
    (farm/feeding/feeding_round.py), and what is compared with it at the save (services `_not_as_shown`)."""
    found = defaultdict(list)
    for record in (FeedingRecord.objects.filter(unit_id__in=list(unit_ids), date=day).select_related('feed', 'created_by')
                   .order_by('created_at', 'pk')):
        found[record.unit_id, record.target].append(record)
    return found


def untimed_on(unit_id, day, target=FeedTarget.PRODUCTION):
    """The live feedings of a unit's fish of `target` on `day` recorded without a time, in the order of entry: each counts
    from the end of its day (`fed_moment`), which a fast of those fish starting inside that day says
    (farm.handling.fasting.Fast.untimed, REVIEW-06-08 L7)."""
    return untimed_of([(unit_id, day, target)]).get((unit_id, day, target), ())


def untimed_of(asked):
    """{(unit id, day, target): `untimed_on` of it} of many in one read (a plans list's fasts)."""
    asked = set(asked)
    if not asked:
        return {}
    condition = Q()
    for unit_id, day, target in asked:
        condition |= Q(unit_id=unit_id, date=day, target=target)
    found = defaultdict(list)
    for record in FeedingRecord.objects.filter(condition, time__isnull=True).order_by('created_at'):
        found[(record.unit_id, record.date, record.target)].append(record)
    return {key: tuple(records) for key, records in found.items()}


def fed_in(unit, start, end):
    """[(moment, record)] of the live feeding records of `unit` fed from `start` to before `end`, in time order: the feedings a
    unit's water history marks (Tank › Water). One without a time is its day's, from the day's first moment (or `start`): never the
    end of its day, as a fast counts it (`fed_moment`), which is the next day's first moment."""
    zone = zone_of(unit.production_department.site)
    first, last = start.astimezone(zone).date(), end.astimezone(zone).date()
    found = [(max(start_of(record.date, unit), start) if record.time is None else fed_moment(record), record)
             for record in FeedingRecord.objects.filter(unit=unit, date__gte=first, date__lte=last)
             .select_related('unit__production_department__site', 'feed')]
    return sorted(((at, record) for at, record in found if start <= at < end), key=lambda pair: pair[0].astimezone(UTC))


def named(pks):
    """{str(feeding id): FeedingRecord, with its feed, its unit and the unit's clock} of these feedings, voided ones too, as
    whoever is looking may read them: for a record that names a feeding."""
    return {str(each.pk): each for each in FeedingRecord.all_objects.filter(pk__in=list(pks)).select_related(
        'feed', 'unit__production_department__site')}


def records(unit_ids, first, last, target=None):
    """The live feeding records of these units from `first` to `last` (both included), fed to `target` when given, with
    their feed: the rows as recorded (an experiment's raw data, experiments/rawdata.py), read through the sealed manager."""
    rows = FeedingRecord.objects.filter(unit__in=unit_ids, date__range=(first, last)).select_related('feed')
    return rows if target is None else rows.filter(target=target)
