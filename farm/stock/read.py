"""Reading the stock: the live lines out of the database, folded (farm/stock/fold.py), and what the
Production units page and the overview show per unit. Every figure is computed on read from the
ledger, so none can go stale (the source's density, capacity, FCR, SGR, last fed and days stocked
were stored and went wrong, STK-43 to STK-49).

Definitions (stock-db §4), for a unit u today:
- fish N = the sum of its live lines; biomass B = the fold's grams / 1000 (kg); average = B × 1000 / N (g);
- density = B / V, V the water volume, else the volume (m³); capacity = 100 × B / max biomass (%);
- days stocked = today − the start of the current stay of its batches (the earliest);
- survival = 100 × (1 − deaths / fish in, as the recounts since corrected them), losses = deaths + culls, both over the current stay
  (owner decision Q2: survival counts deaths only; fish taken as samples are left out of it, farm/stock/survival.py):
  "Survival here"; and the batch's own since it was stocked, in every
  unit, 100 × (1 − its deaths / its fish stocked) (7-G2: "Batch survival", BatchLife; since the takeover for an
  opening balance), never made with lines the person may not see;
- last weighing = the day the share's average was last measured: a weighing, or the stocking's mean weight (7-G3,
  `as_stocked`), the day fish were graded in, the takeover day, or the day of the fish a plain transfer brought.
FCR, the last feeding and the feed rate are read from the feeding records with the same ledger
(farm/feeding/read.py)."""
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

from django.db.models import (
    Case, Count, Exists, F, IntegerField, Max, Min, OuterRef, Prefetch, Q, Subquery, Sum, Value, When,
)
from django.db.models.functions import Coalesce, Least

from core import platform, sealing
from farm.models import Batch, Site, StockMovement, StockOperation, Tank, UnitRound
from farm.models.feeding import FeedTarget
from farm.models.stock import AdjustmentReason, MovementKind

from . import sampled
from .dates import local_today
from .fold import Line, Op, Share, fold
from .sizes import Lots, size_mixes
from .survival import Samples, as_sample, survival, together

HUNDRED = Decimal(100)
DAY = timedelta(days=1)


# The migrations of the ledger's columns the database has not had yet, by their names without the number. Only a dry run
# on a database not migrated yet (fix_seed_size_mix) says any: then no row can have such a value, and the ledger reads the
# lines without the column.
PENDING = ContextVar('ledger_pending', default=frozenset())


def _column(migration, column):
    """The ledger's `column`, or nothing on a database `migration` has not run on (PENDING)."""
    return column if migration not in PENDING.get() else Value(None, output_field=IntegerField())


# What was read while a page that only reads is made (`read_once`; None: nothing is kept): {batch id: [Line]}, and the answers of
# `fish_now` by their question.
_KEPT = ContextVar('ledger_kept', default=None)


@contextmanager
def read_once():
    """Inside it the lines of a batch are read from the database once, however many readers fold them (`ledger`), and where
    fish are now is asked once (`fish_now`): a page's stock, its feeding figures and its estimates fold the same fish. For what
    only reads: a page's GET (ReadOnceMiddleware), the alarms' snapshot. Never around a write, which must see the lines as they
    are after its locks and after itself (`services.lock_fish` ends it)."""
    if _KEPT.get() is not None:
        yield
        return
    token = _KEPT.set({})
    try:
        yield
    finally:
        _KEPT.reset(token)


def read_anew():
    """From here on every read of the ledger is the database's again (`read_once` ends): the fish are about to be written."""
    _KEPT.set(None)


def ledger(batch_ids, include_op=None):
    """The live lines of these batches, as the fold reads them. Every operation belongs to one batch,
    so the lines of an operation all come with its batch. `include_op`: an operation whose lines count although it is
    voided (the timeline before its void, farm/stock/services.py)."""
    kept = _KEPT.get()
    if kept is None or include_op is not None or PENDING.get():
        return _read_lines(batch_ids, include_op)
    batch_ids = set(batch_ids)
    if missing := batch_ids - kept.keys():
        found = {batch_id: [] for batch_id in missing}
        for line in _read_lines(missing):
            found[line.batch_id].append(line)
        kept.update(found)
    return [line for batch_id in batch_ids for line in kept[batch_id]]


def _read_lines(batch_ids, include_op=None):
    """`ledger`, from the database."""
    live = Q(operation__is_deleted=False) | Q(operation_id=include_op) if include_op else Q(operation__is_deleted=False)
    # Every line of the batches, as the system: a fold over part of a batch's lines is a wrong figure; what a person sees
    # of it is narrowed where it is shown (the units they may see, core.sealing).
    with sealing.system('the stock fold'):
        rows = list(StockMovement.objects.filter(live, batch_id__in=batch_ids).annotate(
            opening=_column('opening_balances', F('operation__opening_balance')),
            empties=_column('harvest_emptied', F('operation__harvest_record__emptied')),
            place=_column('stock_entered_again', F('operation__place'))).values_list(
            'id', 'operation_id', 'operation__kind', 'operation__date', 'unit_id', 'batch_id', 'kind', 'count_delta',
            'avg_weight_g', 'pair', 'measured_weight_kg', 'reason', 'batch__species__cleaner_fish_type',
            'opening', 'batch__input_date', 'empties', 'place', 'sample_count'))
    first = {}
    for row in rows:
        first[row[1]] = min(first.get(row[1], row[0]), row[0])
    ops = {}
    lines = []
    for line_id, op_id, op_kind, op_date, unit_id, batch_id, kind, delta, weight, pair, measured, reason, cleaner, \
            opening, stocked_on, empties, place, sample in rows:
        op = ops.setdefault(op_id, Op(op_id, op_kind, op_date, (place or first[op_id], first[op_id]),
                                      stocked_on if opening else None, bool(empties)))
        lines.append(Line(line_id, op, unit_id, batch_id, kind, delta, weight, pair, measured, reason, bool(cleaner), sample))
    return lines


class Measured(NamedTuple):
    """How a measured line of the ledger was measured: a weighing's source (farm.WeightSource) and its sample (fish
    weighed, their weight together) where it has one; nothing for a stocking or a harvest."""
    source: object = None
    sample_count: int = None
    sample_weight_kg: Decimal = None


def how_measured(line_ids):
    """{line id: Measured} of these ledger lines (the walk's measured points name them, feeding.fold.Point.line_id), in
    one query: the stock's own read of what measured its lines, whatever the source (a camera is one more row)."""
    found = {}
    for line in StockMovement.objects.select_related('weight_source').filter(pk__in=[pk for pk in line_ids if pk]):
        weighed = line.kind == MovementKind.WEIGHING
        found[line.pk] = (Measured(line.weight_source, line.sample_count, line.sample_weight_kg) if weighed
                          else Measured())
    return found


def moved_grams(batch_ids):
    """{line id: the grams it moved} for every live line of these batches: what the fold took out (a harvest
    line's book kilos, beside its weighed kilos) or brought in; None for a weighing, which sets the grams."""
    moved = {}
    fold(ledger(batch_ids), on_line=lambda line, share, grams: moved.__setitem__(line.id, grams))
    return moved


def share_on(unit_id, batch_id, day, without=None, place=None):
    """The batch in the unit at the end of `day` (after every operation dated that day or before); `without`: an
    operation left out (one just written, whose own checks read the book before it); `place`: as an operation that keeps
    this place in the order of the day finds it (one entered again, services `place_kept`), before what came after it."""
    lines = [line for line in ledger([batch_id]) if line.op.id != without and (
        line.op.date < day or line.op.date == day and (place is None or line.op.seq[0] < place))]
    return fold(lines).get((unit_id, batch_id)) or Share()


def mixed(species_ids, cleaner, sea):
    """Whether these species may not share a unit: a unit holds one species, except that on a sea site (`sea`)
    cleaner fish (species ids in `cleaner`) may join its production species, whose species stays one (owner
    decision Q1 with D-1; a hatchery's tank holds one, as the smolt report has one species per tank)."""
    if not sea:
        return len(species_ids) > 1
    return len(set(species_ids) - set(cleaner)) > 1


def sea_units(unit_ids):
    """The ids of these units on a sea site (Site type sea cage), deleted units included."""
    return set(Tank.all_objects.filter(pk__in=unit_ids, production_department__site__type=Site.Type.SEA_CAGE)
               .values_list('pk', flat=True))


def open_cages(unit_ids):
    """The ids of these units that are cages of a site which grows food fish or broodstock, or does not say what it grows
    (akvakulturdriftsforskriften § 25), deleted units included."""
    form = Site.ProductionForm
    return set(Tank.all_objects.filter(pk__in=list(unit_ids), kind=Tank.Kind.CAGE)
               .exclude(production_department__site__production_form__in=[form.SETTEFISK, form.OTHER])
               .values_list('pk', flat=True))


def live_lines():
    """The stock ledger's live lines (their operation not voided): what every count of fish is summed from."""
    return StockMovement.objects.filter(operation__is_deleted=False)


class CameIn(NamedTuple):
    """Fish of a batch that came into a unit on a day: stocked there (`source` None) or moved from the unit `source`."""
    batch_id: object
    unit_id: object
    day: object
    source: object = None


def came_in(batch_ids):
    """[CameIn] of the fish of these batches, oldest first and in the order they were entered within a day; a recount is none. One
    query. As the system, as the ledger is (`_read_lines`): where the fish of a batch have been is the same whoever looks."""
    left = StockMovement.objects.filter(operation=OuterRef('operation'), pair=OuterRef('pair'), kind=MovementKind.TRANSFER_OUT)
    with sealing.system('the stock fold: where the fish of a batch came from'):
        return [CameIn(*row) for row in live_lines().filter(
            batch_id__in=batch_ids, kind__in=(MovementKind.INPUT, MovementKind.TRANSFER_IN)).order_by('operation__date', 'id')
            .annotate(source=Subquery(left.values('unit_id')[:1])).values_list('batch_id', 'unit_id', 'operation__date', 'source')]


def lines_of_operation(operation):
    """The lines of one operation in the order they were written, for a question beside each of many (`OuterRef`)."""
    return StockMovement.objects.filter(operation=operation).order_by('id')


# What counts as dead wherever deaths are counted from the lines: no cull (a fish taken as a sample is one), no escape, no recount.
DIED = Q(kind=MovementKind.MORTALITY)


def deaths_on(unit_ids, day):
    """{(unit id, batch id): [the live mortality lines of `day` in these units, the first entered first]}, each with its
    operation and who recorded it, as the person looking may read them: what a round's row shows beside the number to enter
    (farm/stock/mortality_round.py), and what is compared with it at the save (unusual.py)."""
    found = defaultdict(list)
    for line in (live_lines().filter(DIED, unit_id__in=list(unit_ids), operation__date=day)
                 .select_related('operation__created_by').order_by('operation__created_at', 'pk')):
        found[line.unit_id, line.batch_id].append(line)
    return found


def died_between(unit_ids, first, last):
    """{unit id: how many were recorded dead in it from `first` to `last`}, as the person looking may read the lines; a unit with none
    recorded is left out."""
    return {unit_id: -died for unit_id, died in live_lines().filter(
        DIED, unit_id__in=list(unit_ids), operation__date__range=(first, last)).order_by().values_list('unit_id').annotate(
        died=Sum('count_delta'))}


DEAD_DAYS = 7            # the days `deaths_lately` goes back to, today among them: the week a person compares today with


@dataclass(frozen=True)
class Dead:
    """The fish of one kind recorded dead in a unit on its last days (`deaths_lately`), today the last of them."""
    days: tuple              # how many on each day, the oldest first; 0: somebody looked and found none (farm/stock/looked.py);
                             # None: nothing recorded that day, which does not say none died
    fish: int                # the fish in the unit on those days: those there at the end of today and those that left since
    fish_today: int          # the same of today alone
    withheld: bool = False   # an earlier day has a line the person may not read: `days` is today alone
    cleaner: object = None   # the Dead of the cleaner fish beside them, when any are recorded (D-1: figures of their own)
    there: tuple = ()        # the fish in the unit on each of `days`: those there at its end and those that left on it
    before: tuple = ()       # where the fish there now came today or yesterday: (how many days back, the dead, the fish) of today and
                             # yesterday, of those that stood there before them (farm/stock/raised.py)

    @property
    def today(self):
        return self.days[-1]

    @property
    def total(self):
        recorded = [count for count in self.days if count is not None]
        return sum(recorded) if recorded else None

    @property
    def percent_today(self):
        return HUNDRED * self.today / self.fish_today if self.today and self.fish_today else None

    @property
    def percent(self):
        return HUNDRED * self.total / self.fish if self.total and self.fish else None


def deaths_lately(units, stock, until=None):
    """{unit id: Dead} of today and the DEAD_DAYS - 1 days before it, each unit on its own site's days (`until`: {unit id: the day
    that stands for today}, as the ledger stands now: what a count entered for an earlier day is judged with): beside each unit of
    Production units, to see that the dead are rising. The deaths are those `deaths_on` lists and a stay's `deaths` count
    (`DIED`), in one grouped statement for all `units`, as the person looking may read them. `stock`: their `stock_of`.

    The days begin with the fish there now when those came inside them (`Dead.days` is shorter then), as "Survival here"
    does; the dead of today and yesterday among those before them are said apart (`Dead.before`). A unit without fish has its entry when some are recorded dead in it, over all the days: a tank whose last fish died
    yesterday must not read as merely empty. Nothing is summed over a day with a line the person may not read (`withheld`, of
    whatever kind the line is, so that the words do not tell of a death): the rest alone would be said as the week's. A trial
    that wrote no line makes no difference to what they read, here as in a stay's survival (LinesSeen)."""
    today = {unit.pk: local_today(unit) for unit in units} if until is None else until
    if not today:
        return {}
    span = [timedelta(days=back) for back in range(DEAD_DAYS)]
    lines = defaultdict(list)
    for unit_id, cleaner, *line in (
            live_lines().filter(unit_id__in=list(today), operation__date__gte=min(today.values()) - span[-1]).order_by()
            .values_list('unit_id', 'batch__species__cleaner_fish_type', 'operation__date', 'batch_id')
            .annotate(died=Sum('count_delta', filter=DIED), moved=Sum('count_delta'),
                      # all that left, but not what a recount took off: those fish were never there (the fold's `fish_in`)
                      left=Sum('count_delta', filter=Q(count_delta__lt=0) & ~Q(reason=AdjustmentReason.COUNT_CORRECTION)))):
        lines[unit_id, FeedTarget.CLEANER_FISH if cleaner else FeedTarget.PRODUCTION].append(line)
    shut = _days_with_hidden_lines([(unit_id, day - back) for unit_id, day in today.items() for back in span])
    looked = set(UnitRound.objects.filter(unit__in=list(today), date__gte=min(today.values()) - span[-1])
                 .values_list('unit_id', 'date'))
    found = {}
    for unit_id, day in today.items():
        item = stock.get(unit_id)
        own, cleaner = (_dead(lines[unit_id, target], item.of(target).shares if item else [], [day - back for back in span],
                              {at for at in span if (unit_id, day - at) in shut},
                              {day - at for at in span if (unit_id, day - at) in looked})
                        for target in (FeedTarget.PRODUCTION, FeedTarget.CLEANER_FISH))
        cleaner = cleaner if cleaner.total or cleaner.before or until is not None else None
        if item or own.total or own.before or own.withheld or cleaner:
            found[unit_id] = replace(own, cleaner=cleaner)
    return found


def _days_with_hidden_lines(places):
    """The (unit id, day) among `places` with a live line the person looking may not read: the days in a cell hidden from them
    (sealing.hidden_places: no statement for a person from whom nothing is hidden) on which something was written there."""
    shut = sealing.hidden_places(StockMovement, places)
    if not shut:
        return shut
    with sealing.system('the stock: which days of a unit have a line the person looking may not read'):
        return shut & set(live_lines().filter(unit_id__in={unit_id for unit_id, _day in shut},
                                              operation__date__in={day for _unit_id, day in shut}).order_by()
                          .values_list('unit_id', 'operation__date').distinct())


def _dead(lines, shares, days, shut, looked=frozenset()):
    """The Dead of one kind of fish in a unit from its `lines` ((day, batch id, died, moved, left), summed), its `shares` there
    now and its `days`, today first; `shut`: how far back (timedelta) the days lie with a line the person may not read; `looked`:
    the days on which somebody looked and found none dead."""
    there, batches = sum(share.count for share in shares), {share.batch.pk for share in shares}
    since = min((share.since for share in shares), default=None)
    by_day, others = defaultdict(lambda: [None, 0, 0]), [None, 0, 0]
    for day, batch_id, died, moved, left in lines:
        if day > days[0]:                     # dated ahead of the unit's today (a clock changed): the count has it already
            there -= moved
        else:
            of_day = by_day[day] if day != since or batch_id in batches else others     # what the fish before these did on the day these came
            of_day[0] = (of_day[0] or 0) - died if died is not None else of_day[0]
            of_day[1] += moved
            of_day[2] -= left or 0
    stocked, fish, counts, of_today, of_days, before = there > 0, there, [], None, [], ()
    for day in days:
        if days[0] - day in shut:
            return Dead(tuple(counts[:1]) or (None,), of_today or there, of_today or there, withheld=True,
                        there=tuple(of_days[:1]) or (there,))
        died, moved, left = by_day.get(day, (None, 0, 0))
        counts.append(0 if died is None and day in looked else died)
        of_days.append(there + left)
        fish += left
        of_today = fish if of_today is None else of_today
        there -= moved
        if stocked and day == since:
            before = _before(others, there, by_day.get(day - timedelta(days=1)), (days[0] - day).days, shut)
        if stocked and (day == since or there <= 0):    # the day their count here begins: a stocking, a takeover
            break
    return Dead(tuple(reversed(counts)), fish, of_today, there=tuple(reversed(of_days)), before=before)


def _before(others, there, eve, back, shut):
    """`Dead.before` of fish that came `back` days ago: `others`, what the fish before them did on that day, (died, moved, left);
    `there`: those of the fish there now that were there already as it began; `eve`: what all did on the day before it, None: nothing."""
    died, moved, left = others
    found = [(back, died, left)] if back <= 1 and died else []
    if back == 0 and eve is not None and eve[0] and timedelta(days=1) not in shut:
        found.append((1, eve[0], there - moved + eve[2]))
    return tuple(found)


def present(*by, **where):
    """THE definition of "fish present now" (the data-layering audit, M-4): the live lines (`where`: filters of a line,
    such as unit_id__in=...) grouped by `by` (fields of a line: 'unit_id', 'batch_id'), each group with the sum of its
    lines as `fish`, only the groups that hold fish (more than 0). A queryset of dicts, usable as a subquery
    (`.values('batch_id')`). The stock service keeps every batch's share of a unit at 0 or more on every day, so a
    positive sum is fish there. Every reader of "has fish", "the batches in stock", "the units a batch is in" asks this;
    a change of its meaning (a quarantine state, a date cut) is made here once. The live lines are asked for as "not of a
    voided operation": few operations are voided, and joining every line to its own made this read a second on a ten-year
    ledger."""
    return _summed(*by, **where).filter(fish__gt=0)


def _summed(*by, **where):
    voided_op = sealing.unsealed(StockOperation).filter(pk=OuterRef('operation'), is_deleted=True)
    return (StockMovement.objects.filter(~Exists(voided_op), **where).order_by().values(*by)
            .annotate(fish=Sum('count_delta')))


def fish_at_ends(unit_ids, day):
    """({unit id: the fish in it as `day` began}, {unit id: as it ended}), the units of `unit_ids` that hold or held fish: the
    fish there now, less what came and left since (so that only the days since are summed, whatever the ledger's age)."""
    now = {row['unit_id']: row['fish'] for row in present('unit_id', unit_id__in=unit_ids)}
    evening, morning = dict(now), dict(now)
    for row in live_lines().filter(unit__in=unit_ids, operation__date__gte=day).order_by().values('unit_id').annotate(
            since=Sum('count_delta'), later=Sum('count_delta', filter=Q(operation__date__gt=day))):
        morning[row['unit_id']] = now.get(row['unit_id'], 0) - row['since']
        evening[row['unit_id']] = now.get(row['unit_id'], 0) - (row['later'] or 0)
    return morning, evening


def died_since(first):
    """{unit id: the fish recorded dead in it from the day `first` on}."""
    return {row['unit_id']: -row['died'] for row in live_lines().filter(DIED, operation__date__gte=first)
            .order_by().values('unit_id').annotate(died=Sum('count_delta'))}


# From how many units on a page's question where fish are is answered from the sum of every unit, read once: a page of the farm
# asks it for its units, for those of a loop, for those a hold can have come through, each a sum of every line there ever was.
MANY = 12


def fish_now(*by, **where):
    """[`present`], as stored whoever looks: where fish are is a fact a rule or a page starts from, and the lines a person
    may not read (those of a trial's days, on a tank it has left) still put fish there. What is told of them is judged after:
    `withheld`, `batches_in_stock`, the managers of the units and the batches. The same question is asked once a page
    (`read_once`), and those about many units (`MANY`) from one sum of every unit."""
    kept = _KEPT.get()
    if kept is not None and set(by) <= {'unit_id', 'batch_id'} and where.keys() <= {'unit_id__in'}:
        asked = None if not where else set(where['unit_id__in'])
        if 'shares' in kept or asked is None or len(asked) >= MANY:
            if 'shares' not in kept:
                with sealing.system('where fish are now, as stored'):
                    kept['shares'] = list(_summed('unit_id', 'batch_id').exclude(fish=0))
            found = Counter()
            for row in kept['shares']:
                if asked is None or row['unit_id'] in asked:
                    found[tuple(row[each] for each in by)] += row['fish']
            return [{**dict(zip(by, key)), 'fish': fish} for key, fish in found.items() if fish > 0]
    key = by, frozenset((name, frozenset(value) if isinstance(value, (list, set, tuple)) else value) for name, value in where.items())
    if kept is not None and key in kept:
        return list(kept[key])
    with sealing.system('where fish are now, as stored'):
        found = list(present(*by, **where))
    if kept is not None:
        kept[key] = found
    return list(found)


def holds_fish(unit_id):
    """Whether fish are in the unit now (`fish_now`): a rule of the unit asks it (its status, its size), and a tank a trial
    had left was set to fallow and resized with the trial's fish in it (EXP-V1)."""
    return bool(fish_now('unit_id', unit_id=unit_id))


def has_lines(unit_id):
    """Whether the ledger has a live line in the unit, now or in the past, as stored (`holds_fish`)."""
    with sealing.system('whether a unit has stock history, as stored'):
        return live_lines().filter(unit_id=unit_id).exists()


def unit_counts(unit_ids):
    """{unit id: fish in it now} from the live lines, as stored (`holds_fish`; a rule's count, never shown: units without
    lines are left out, a unit emptied counts 0)."""
    unit_ids = list(unit_ids)
    with sealing.system('the count of a unit a rule asks about, as stored'):
        return {row['unit_id']: row['fish'] for row in _summed('unit_id', unit_id__in=unit_ids)}


def fish_of_batch(batch_id):
    """{unit id: fish of the batch in it now} (units it has left are left out), for a batch the person may read."""
    return {row['unit_id']: row['fish'] for row in fish_now('unit_id', batch_id=batch_id)}


def batches_in_stock():
    """The ids of the batches with fish in a unit now, less those hidden from the person looking."""
    found = {row['batch_id'] for row in fish_now('batch_id')}
    return found - sealing.hidden_among(Batch, found)


def arrivals(batch_ids):
    """{batch id: (the first day its fish came, the ids of the units they were put into)} from the live lines that took them
    in (a stocking, or the takeover of an opening balance), as stored: a rule about what the fish brought with them asks
    it (farm/health/arrival.py). A batch whose stocking is voided is left out."""
    found = {}
    with sealing.system('the day and the units a batch came into, as stored'):
        lines = live_lines().filter(batch__in=list(batch_ids), kind=MovementKind.INPUT).values_list(
            'batch_id', 'operation__date', 'unit_id')
        for batch_id, day, unit_id in lines:
            first, units = found.get(batch_id, (day, set()))
            found[batch_id] = (min(first, day), units | {unit_id})
    return found


def partly_hidden(site_ids):
    """The ids of the units of these sites with a live line the person looking may not read: the fish of such a unit, summed from the
    lines they may read, would be a wrong number (fish that died or left inside a trial's days would still be there). Empty, with no
    statement, when no confidential work is hidden from them."""
    if not any(sealing.reach().hidden.values()):
        return set()

    def by_unit():
        return dict(live_lines().filter(unit__production_department__site__in=list(site_ids)).order_by().values('unit_id')
                    .annotate(counted=Count('id')).values_list('unit_id', 'counted'))
    seen = by_unit()
    with sealing.system('the stock: which units have a line the person looking may not read'):
        return {unit_id for unit_id, count in by_unit().items() if seen.get(unit_id) != count}


def production_changes(site_ids, shown=False, since=None):
    """{site id: [(day, order, operation id, production fish more or fewer)]} of the live operations that changed how many
    production fish a site holds, in the ledger's order (the day, then the place in it, as `ledger` reads it): every line, as
    stored, since a day worked out from some of them is a wrong day. Fish taken over with an opening balance are there from
    the day they were stocked. What a site's fallow is worked out from (farm/stock/at_sea.py). `shown`: without the units the
    person looking may not read every line of (`partly_hidden`), for a number that is said to them (farm/health/controls.py).
    `since`: only the days from it on are asked about. What the site held before it is one event of no operation on the day before
    it, and of the batches gone before it nothing is read (`there_since`), so a site costs the same however many years it has."""
    site, found = 'unit__production_department__site', {}
    left_out = partly_hidden(site_ids) if shown else ()
    with sealing.system('the stock: when a site held production fish, as stored'):
        lines = (live_lines().filter(**{f'{site}__in': list(site_ids)}, batch__species__cleaner_fish_type='')
                 .exclude(unit__in=left_out).order_by()
                 .annotate(day=Case(When(operation__opening_balance__isnull=False, then=F('batch__input_date')),
                                    default=F('operation__date'))))
        if since is not None:
            units = Tank.all_objects.filter(production_department__site__in=list(site_ids)).values_list('pk', flat=True)
            lines = lines.filter(batch__in={batch_id for _unit_id, batch_id in there_since(units, since)})
            for site_id, fish in lines.filter(day__lt=since).values_list(site).annotate(Sum('count_delta')):
                if fish:
                    found[site_id] = [(since - timedelta(days=1), 0, None, fish)]
            lines = lines.filter(day__gte=since)
        rows = list(lines.values_list(site, 'operation', 'day')
                    .annotate(fish=Sum('count_delta'),
                              order=Coalesce('operation__place', Min('pk'), output_field=IntegerField())).exclude(fish=0))
    for site_id, operation, day, fish, order in rows:
        found.setdefault(site_id, []).append((day, order, operation, fish))
    return {site_id: sorted(events, key=lambda event: event[:2]) for site_id, events in found.items()}


def day_counted(operation):
    """The day an operation's fish count from: its own, and for a takeover with an opening balance the day they were stocked."""
    with sealing.system('the stock: the day the fish of a takeover were stocked'):
        taken_over = live_lines().filter(operation=operation, operation__opening_balance__isnull=False).order_by()
        return taken_over.aggregate(day=Min('batch__input_date'))['day'] or operation.date


def first_production_days(site_ids):
    """{site id: the day of its first live line of a production fish}, as stored; a site that never held any is left out."""
    with sealing.system('the stock: when a site first held production fish, as stored'):
        return dict(live_lines().filter(unit__production_department__site__in=list(site_ids), batch__species__cleaner_fish_type='')
                    .order_by().values_list('unit__production_department__site')
                    .annotate(first=Min(Least('operation__date', 'batch__input_date'))))


def naming_event(event):
    """The live mortalities and culls that name a health event, earliest first: a queryset, read as whoever evaluates it."""
    return StockOperation.objects.filter(health_event=event).order_by('date')


def units_naming_event(event):
    """The units of those operations: a queryset, read as whoever evaluates it (a unit is found through an operation they
    may read only)."""
    return Tank.objects.filter(movements__operation__in=naming_event(event).order_by()).distinct().order_by('code')


def stored_codes(codes):
    """Those of these codes a batch has, a voided one too, as stored: tells the code of a batch hidden from the person from
    that of one being stocked, whose save was taken back."""
    with sealing.system('whether a batch is a hidden one or the one being stocked'):
        return set(Batch.all_objects.filter(code__in=codes).values_list('code', flat=True))


def batches_ever_in(unit_ids):
    """The ids of every batch that ever had a live line in these units: found as stored, less those the person looking
    may not read. A batch they read elsewhere is found by its hidden lines too: its fish here are counted by the fold of
    every line (`ledger`), and whether they were found hung on which other units were asked with this one."""
    unit_ids = list(unit_ids)
    with sealing.system('the batches that were in a unit, as stored'):
        found = set(live_lines().filter(unit_id__in=unit_ids).order_by().values_list('batch_id', flat=True).distinct())
    return found - sealing.hidden_among(Batch, found)


def units_ever_of(batch_ids):
    """The ids of every unit these batches ever had a live line in, as stored."""
    with sealing.system('the units a batch was in, as stored'):
        return set(live_lines().filter(batch_id__in=list(batch_ids)).order_by().values_list('unit_id', flat=True).distinct())


def clocks_ever_of(unit_ids, species=None):
    """The names of the clocks (Site.timezone; None: a unit without a site) of every unit that the batches ever in these
    units, and those of `species`, were ever in, as stored: a name or two, however many batches."""
    with sealing.system('the units a batch was in, as stored'):
        asked = Q(batch__in=live_lines().filter(unit_id__in=list(unit_ids)).values('batch'))
        if species is not None:
            asked |= Q(batch__species=species)
        return set(live_lines().filter(asked).order_by().values_list(
            'unit__production_department__site__timezone', flat=True).distinct())


def there_since(unit_ids, day):
    """{(unit id, batch id)} of the batches with fish in these units (None: in any) at any moment of a day from `day` on, as
    stored. Their fish are there now, or they have a live line there dated `day` or later: fish leave by a line, so a
    batch that is not there now was last there on the day of its last line. Nothing of the batches gone before is read,
    so a reader of the days from `day` on costs the same however many years of emptied batches the units have behind
    them."""
    where = {} if unit_ids is None else {'unit_id__in': list(unit_ids)}
    found = {(row['unit_id'], row['batch_id']) for row in fish_now('unit_id', 'batch_id', **where)}
    with sealing.system('the batches that were in a unit, as stored'):
        return found | set(live_lines().filter(operation__date__gte=day, **where).order_by()
                           .values_list('unit_id', 'batch_id').distinct())


def there_since_each(days):
    """`there_since` of units each from a day of its own ({unit id: day}), in as many statements as for one: of a unit that
    was filled last month nothing of the year before is read because another has held its fish for so long."""
    if not days:
        return set()
    units = list(days)
    found = {(row['unit_id'], row['batch_id']) for row in fish_now('unit_id', 'batch_id', unit_id__in=units)}
    with sealing.system('the batches that were in a unit, as stored'):
        rows = list(live_lines().filter(operation__date__gte=min(days.values()), unit_id__in=units).order_by()
                    .values_list('unit_id', 'batch_id').annotate(last=Max('operation__date')))
    return found | {(unit_id, batch_id) for unit_id, batch_id, last in rows if last >= days[unit_id]}


def batches_since_each(days):
    """The batches of `there_since_each`, less those the person looking may not read (as `batches_since`)."""
    found = {batch_id for _unit_id, batch_id in there_since_each(days)}
    return found - sealing.hidden_among(Batch, found)


def batches_since(unit_ids, day):
    """The ids of the batches of `there_since`, less those the person looking may not read (as `batches_ever_in`, whose
    answer it is part of): what a fold for the days from `day` on reads. A batch gone from the units before has no fish in
    them on any of those days, and a batch's fold is of its own lines, so leaving it out changes nothing they say."""
    found = {batch_id for _unit_id, batch_id in there_since(unit_ids, day)}
    return found - sealing.hidden_among(Batch, found)


class Moved(NamedTuple):
    """Fish of a batch moved from one unit to another (one leg of a transfer, a split or a grading); None: an end the person looking
    may not see."""
    operation: object
    batch: object
    day: date
    recorded: object
    left: object
    came: object


def moves(since, *, batches=None, into=None):
    """[Moved] the live moves dated `since` or later, in the order of their days: of these batches, or into these units (ids)."""
    lines = live_lines().filter(kind__in=(MovementKind.TRANSFER_OUT, MovementKind.TRANSFER_IN), operation__date__gte=since)
    if into is not None:
        lines = lines.filter(operation__in=live_lines().filter(kind=MovementKind.TRANSFER_IN, unit__in=into, operation__date__gte=since)
                             .values('operation'))
    if batches is not None:
        lines = lines.filter(batch__in=batches)
    ends = defaultdict(dict)
    for operation, pair, kind, unit_id, batch_id, day, recorded in lines.order_by('operation__date', 'operation__created_at', 'pk').values_list(
            'operation', 'pair', 'kind', 'unit', 'batch', 'operation__date', 'operation__created_at'):
        ends[(operation, pair, batch_id, day, recorded)][kind] = unit_id
    found = [Moved(operation, batch_id, day, recorded, units.get(MovementKind.TRANSFER_OUT), units.get(MovementKind.TRANSFER_IN))
             for (operation, _pair, batch_id, day, recorded), units in ends.items()]
    return found if into is None else [move for move in found if move.came in into]


class Spans:
    """When each batch was in each unit, roughly: (the day of its first live line there, the day of its last; None while fish
    of it are there), a gap between two stays not seen. What a reader of the medicine withdrawal finds the fish by that a
    hold can have reached, or can have come from, before it reads any ledger. As the system: a stay missed in a sealed
    tank would be fish missed that a hold reached (core.sealing); it is the reader's, never printed.

    **It reads what it is asked, never the farm's history**: a batch whole, by its own lines (`batches`), and a unit from a
    day on (`units`: every batch with fish there on a day from it on, `there_since`). What was read stays read, so a reader
    and those it asks share one. The walks (`reach`, `upstream`) go on from the units of a level to the next, a few queries
    a level however many units and batches it has; after STEPS levels they read every unit from the day they have come to
    at once, so a hold that went through a chain of units costs no more queries the longer the chain. A write
    makes a new one after it has written."""
    STEPS = 2

    def __init__(self):
        self.of_batch = {}                       # batch id -> {unit id: span}: whole, {} for a batch without a live line
        self.of_unit = defaultdict(dict)         # unit id -> {batch id: span}: of the batches read
        self.cleaner = set()                     # the batches of a cleaner-fish species among them
        self._since = {}                         # unit id -> the day from which every batch in it is read ...
        self._everywhere = date.max              # ... and the day from which every batch in any unit is

    def batches(self, batch_ids):
        """Reads these batches: every unit each was ever in."""
        missing = set(batch_ids) - self.of_batch.keys()
        if not missing:
            return
        self.of_batch.update({batch_id: {} for batch_id in missing})
        with sealing.system('the stock fold'):
            rows = list(live_lines().filter(batch_id__in=missing).order_by()
                        .values('unit_id', 'batch_id', 'batch__species__cleaner_fish_type')
                        .annotate(first=Min('operation__date'), last=Max('operation__date'), fish=Sum('count_delta')))
        for row in rows:
            unit_id, batch_id = row['unit_id'], row['batch_id']
            span = row['first'], None if row['fish'] > 0 else row['last']
            self.of_batch[batch_id][unit_id] = self.of_unit[unit_id][batch_id] = span
            if row['batch__species__cleaner_fish_type']:
                self.cleaner.add(batch_id)

    def units(self, days, step=0):
        """Reads every batch with fish in a unit of `days` ({unit id: day}) on a day from its day on; `step`: the levels a
        walk has come through already (STEPS)."""
        asked = {unit_id: day for unit_id, day in days.items() if day < min(self._everywhere, self._since.get(unit_id, date.max))}
        if not asked:
            return
        if step < self.STEPS:
            self.batches({batch_id for _unit_id, batch_id in there_since_each(asked)})
            self._since.update(asked)
        else:
            day = min(asked.values())
            self.batches({batch_id for _unit_id, batch_id in there_since(None, day)})
            self._everywhere = day

    def between(self, unit_ids, first, last):
        """The batches whose span in one of `unit_ids` shares a day with `first`..`last` (never fewer than
        Presence.batches_during says of its days)."""
        unit_ids = set(unit_ids)
        self.units(dict.fromkeys(unit_ids, first))
        return self.met(unit_ids, first, last)

    def met(self, unit_ids, first, last):
        """`between`, among the batches read already."""
        return {batch_id for unit_id in unit_ids for batch_id, (began, ended) in self.of_unit.get(unit_id, {}).items()
                if began <= last and (ended is None or first <= ended)}

    def came(self, batch_id):
        """The day of a batch's first live line (None: it has none)."""
        self.batches([batch_id])
        return min((began for began, _ended in self.of_batch[batch_id].values()), default=None)

    def reach(self, seeds, until=None):
        """The batches fish held from `seeds` ([(unit id, batch id, day)]) can have reached before `until` (None: with no
        end), by the spans alone: a lot (a batch in a unit) is reached from the day held fish can
        have been in it; from then until its fish left, every batch in that unit is reached there (they share the
        unit; never from a lot of cleaner fish, whose hold no other fish take: the owner's decision 6), and every other
        unit the lot's batch is still in, or comes into (its fish may have been moved there). Never
        fewer than the medicine withdrawal's walk reaches (farm.health.withdrawal.Reader._walk, which reads the moves and
        the days exactly); more, since a span does not say which fish moved. What a reader loads beyond the exposed
        batches, and what a write locks: bounded by the time a hold is in force, not by the farm's history."""
        since, level, step = {}, list(seeds), 0
        while level:
            self.batches({batch_id for _unit_id, batch_id, _day in level})
            taken = {}
            for unit_id, batch_id, day in level:
                span = self.of_batch[batch_id].get(unit_id)
                if span is None:
                    continue
                day = max(day, span[0])
                if (span[1] is not None and span[1] < day) or (until is not None and day >= until):
                    continue
                if (unit_id, batch_id) not in since or day < since[(unit_id, batch_id)]:
                    since[(unit_id, batch_id)] = taken[(unit_id, batch_id)] = day
            passing, days = [(lot, day) for lot, day in taken.items() if lot[1] not in self.cleaner], {}
            for (unit_id, _batch_id), day in passing:
                days[unit_id] = min(day, days.get(unit_id, day))
            self.units(days, step)
            step += 1
            level = [(where, batch_id, day) for (unit_id, batch_id), day in taken.items()
                     for where in self.of_batch[batch_id] if where != unit_id]
            for (unit_id, batch_id), day in passing:
                ended = self.of_batch[batch_id][unit_id][1]
                level += [(unit_id, other, day) for other, (began, _left) in self.of_unit[unit_id].items()
                          if other != batch_id and (ended is None or began <= ended)]
        return {batch_id for _unit_id, batch_id in since}

    def downstream(self, unit_ids, first=None):
        """The batches a write about `unit_ids` dated `first` (None: of any day) can join to or part from the fish there:
        those in the units from that day on and every batch they can have reached since (`reach`). A move of held fish
        into a unit holds the fish of that unit wherever they went afterwards, so a write locks these."""
        day = first or date.min
        self.units(dict.fromkeys(unit_ids, day))
        return self.reach([(unit_id, batch_id, day) for unit_id in unit_ids for batch_id in self.of_unit.get(unit_id, ())])

    def upstream(self, batch_ids, last):
        """{batch id: the last day a hold on its fish can have been passed on towards fish of `batch_ids`} (those themselves:
        `last`): `reach` read backwards. A hold comes to a batch from a batch it shared a unit with, on a day they were both
        there; that one's own holds matter up to that day, so it is followed back in turn, through the units it was in by
        then. By the spans, which are never shorter than the stays: it may name a batch no hold came from, never leave out one that
        a hold came from. A batch of cleaner fish passes nothing on (`reach`), so it is never followed back to."""
        until, step = dict.fromkeys(batch_ids, last), 0
        level = set(until)
        while level:
            self.batches(level)
            days = {}
            for batch_id in level:
                for unit_id, (began, _ended) in self.of_batch[batch_id].items():
                    if began <= until[batch_id]:
                        days[unit_id] = min(began, days.get(unit_id, began))
            self.units(days, step)
            step += 1
            found = set()
            for batch_id in level:
                for unit_id, (began, ended) in self.of_batch[batch_id].items():
                    end = until[batch_id] if ended is None else min(ended, until[batch_id])
                    for other, (first, left) in self.of_unit[unit_id].items():
                        shared = end if left is None else min(end, left)
                        if (other != batch_id and other not in self.cleaner and shared >= max(began, first)
                                and (other not in until or until[other] < shared)):
                            until[other] = shared
                            found.add(other)
            level = found
        return until


class Presence:
    """Which batch had fish in which unit on which day, from the counts of the live lines alone (no fold:
    a count is the sum of the lines up to a day). A batch counts on a day (`present`) when it had fish there at the
    end of that day or of the day before, so fish stocked, moved or harvested that day count. The water judges
    a sample for the species present (farm/water/read.py), the health module finds the units a batch was in
    (farm/health/withdrawal.py).

    The ends of the days do not see fish that came into a unit and left it again on ONE day. `during` does: the batch
    had fish in the unit at some moment of the day (at the end of the day before, or fish of it came in that day).
    The medicine withdrawal asks that (which fish a course reached, which batches held a unit on a harvest's day:
    review F-03 of the flow faults); `present` keeps its meaning for everything else.

    Build it with `of_units` (every batch that was in these units, or with `since` those with fish there on a day from it on:
    `there_since`; it then answers for those days only) or `of_batches` (every unit these batches were in)."""

    def __init__(self, rows):
        """`rows`: (unit id, batch id, date, count delta) of live lines."""
        changes = defaultdict(lambda: defaultdict(int))
        self.arrived = defaultdict(set)              # (unit, batch) -> the days fish of the batch came into the unit
        for unit_id, batch_id, day, delta in rows:
            changes[(unit_id, batch_id)][day] += delta
            if delta > 0:
                self.arrived[(unit_id, batch_id)].add(day)
        self.moves = defaultdict(list)               # day -> [(unit left, unit entered, batch)]: `of_batches(moves=True)`
        self.transfers = set()                       # (operation, pair, unit left, unit entered, batch) of those moves
        self.timelines = {}                          # (unit, batch) -> (days, fish at the end of each)
        self.units = defaultdict(set)                # batch -> the units it was ever in
        self.batches = defaultdict(set)              # unit -> the batches ever in it
        for (unit_id, batch_id), by_day in changes.items():
            days, counts, running = [], [], 0
            for day in sorted(by_day):
                running += by_day[day]
                days.append(day)
                counts.append(running)
            self._note((unit_id, batch_id), days, counts)

    @classmethod
    def _of(cls, lines):
        return cls(lines.values_list('unit_id', 'batch_id', 'operation__date', 'count_delta'))

    @classmethod
    def of_units(cls, unit_ids, first=None, last=None, since=None):
        """`since`: only the batches with fish there on a day from it on (`there_since`): the same answers for those days,
        and nothing of the batches that had left before it.
        `first`, `last`: only the days between them are asked about. The lines before `first` are read summed, as fish
        that came on the day before it, and those after `last` likewise on the day after it: the same answers for those
        days, and the batches ever there (without `since`), without a row for each line of the years outside them."""
        lines = live_lines().filter(unit_id__in=unit_ids)
        if since is not None:
            lines = lines.filter(batch_id__in={batch_id for _unit_id, batch_id in there_since(unit_ids, since)})
        if first is None and last is None:
            return cls._of(lines)
        within, summed = lines, []
        if first is not None:
            within, summed = within.filter(operation__date__gte=first), [(lines.filter(operation__date__lt=first), first - DAY)]
        if last is not None:
            within = within.filter(operation__date__lte=last)
            summed.append((lines.filter(operation__date__gt=last), last + DAY))
        rows = [(unit_id, batch_id, day, count) for outside, day in summed for unit_id, batch_id, count in
                outside.order_by().values_list('unit_id', 'batch_id').annotate(Sum('count_delta'))]
        return cls([*rows, *within.values_list('unit_id', 'batch_id', 'operation__date', 'count_delta')])

    @classmethod
    def whether(cls, unit_ids):
        """Every batch ever in these units, and only WHETHER its fish were there, from the first day to the last: the
        timelines hold the day of its first line and the days on which its fish came to a unit without any of it (1) or the
        last of them left (0). `present`, `present_between`, `days_of` and the batches ever there are those of `of_units`; how
        many there were, and what came in on a day (`during`), it was not read for and does not answer.

        The database adds the lines up, one row a stay: fish that all came on one day were there from it to the day of the
        last line that took any of them, as a batch's share of a unit is 0 or more on every day (the stock service). Only
        where fish of a batch came on several days can the unit have stood without it between, and its lines are read."""
        found, day, came = cls(()), 'operation__date', Q(count_delta__gt=0)
        found.arrived = None
        lines = live_lines().filter(unit_id__in=unit_ids).order_by()
        several = set()
        for unit_id, batch_id, begun, first, last, turned, fish in lines.values_list('unit_id', 'batch_id').annotate(
                begun=Min(day), first=Min(day, filter=came), last=Max(day, filter=came),
                turned=Max(day, filter=~Q(count_delta=0)), fish=Sum('count_delta')):
            if first != last:
                several.add((unit_id, batch_id))
                continue
            there = {begun: 0}
            if first is not None:
                there[first] = int(fish > 0 or turned > first)
                if fish <= 0:
                    there[turned] = 0
            found._note((unit_id, batch_id), list(there), list(there.values()))
        if several:
            whole = cls._of(lines.filter(unit_id__in={unit_id for unit_id, _batch in several},
                                         batch_id__in={batch_id for _unit, batch_id in several}))
            for lot in several:
                days, counts = whole.timelines[lot]
                found._note(lot, days, [int(count > 0) for count in counts])
        return found

    def _note(self, lot, days, counts):
        self.timelines[lot] = days, counts
        self.units[lot[1]].add(lot[0])
        self.batches[lot[0]].add(lot[1])

    def only(self, unit_ids):
        """What it says of these units alone (of one read by `whether` for many)."""
        found = type(self)(())
        found.arrived = None
        for unit_id in unit_ids:
            for batch_id in self.batches.get(unit_id, ()):
                found._note((unit_id, batch_id), *self.timelines[(unit_id, batch_id)])
        return found

    @classmethod
    def of_batches(cls, batch_ids, moves=False):
        """`moves`: also which unit the fish of every transfer left and which they entered (`moves`, `transfers`, `days`),
        read in the same query: what the medicine withdrawal follows held fish by."""
        lines = live_lines().filter(batch_id__in=batch_ids)
        if not moves:
            return cls._of(lines)
        rows = list(lines.values_list('unit_id', 'batch_id', 'operation__date', 'count_delta', 'kind',
                                      'operation_id', 'pair'))
        presence = cls(row[:4] for row in rows)
        left = {(operation_id, pair): unit_id for unit_id, _batch, _day, _delta, kind, operation_id, pair in rows
                if kind == 'transfer_out'}
        for unit_id, batch_id, day, _delta, kind, operation_id, pair in rows:
            source = left.get((operation_id, pair)) if kind == 'transfer_in' else None
            if source is not None:
                presence.moves[day].append((source, unit_id, batch_id))
                presence.transfers.add((operation_id, pair, source, unit_id, batch_id))
        presence.days = sorted({row[2] for row in rows})
        return presence

    def add(self, other):
        """Takes in the lines of other batches (a Presence `of_batches(moves=True)` of batches this one has not)."""
        self.timelines.update(other.timelines)
        self.arrived.update(other.arrived)
        for batch_id, unit_ids in other.units.items():
            self.units[batch_id] |= unit_ids
        for unit_id, batch_ids in other.batches.items():
            self.batches[unit_id] |= batch_ids
        for day, moves in other.moves.items():
            self.moves[day].extend(moves)
        self.transfers |= other.transfers
        self.days = sorted({*self.days, *other.days})

    def count_at_end(self, unit_id, batch_id, day):
        """The fish of the batch in the unit after every line dated `day` or before."""
        timeline = self.timelines.get((unit_id, batch_id))
        if timeline is None:
            return 0
        days, counts = timeline
        index = bisect_right(days, day) - 1
        return counts[index] if index >= 0 else 0

    def present(self, unit_id, batch_id, day):
        return self.count_at_end(unit_id, batch_id, day) > 0 or self.count_at_end(unit_id, batch_id, day - DAY) > 0

    def during(self, unit_id, batch_id, day):
        """Whether the batch had fish in the unit at any moment of `day`: there at the end of the day before, or fish
        of it came in that day, also when they left again the same day. Wherever `present` says yes, this does."""
        return (self.count_at_end(unit_id, batch_id, day - DAY) > 0
                or day in self.arrived.get((unit_id, batch_id), ()))

    def batches_during(self, unit_id, day):
        """The batches that had fish in the unit at any moment of `day` (`during`)."""
        return {batch_id for batch_id in self.batches.get(unit_id, ()) if self.during(unit_id, batch_id, day)}

    def during_between(self, unit_id, batch_id, first, last):
        """Whether the batch had fish in the unit at any moment of a day from `first` to `last`, both included: on
        `first` (`during`), or fish of it came in on a later one of those days."""
        if first > last:
            return False
        return (self.during(unit_id, batch_id, first)
                or any(first < day <= last for day in self.arrived.get((unit_id, batch_id), ())))

    def batches_in(self, unit_id, day):
        """The batches with fish in the unit on `day`."""
        return {batch_id for batch_id in self.batches.get(unit_id, ()) if self.present(unit_id, batch_id, day)}

    def units_of(self, batch_id, day):
        """The units the batch had fish in on `day`."""
        return {unit_id for unit_id in self.units.get(batch_id, ()) if self.present(unit_id, batch_id, day)}

    def present_between(self, unit_id, batch_id, first, last):
        """Whether the batch had fish in the unit on any day from `first` to `last`, both included. The count
        changes only on the days of its lines, so those days and `first` are the only ones to look at."""
        if first > last:
            return False
        if self.present(unit_id, batch_id, first):
            return True
        days, counts = self.timelines.get((unit_id, batch_id), ((), ()))
        return any(first < day <= last and count > 0 for day, count in zip(days, counts))

    def days_of(self, lots):
        """[(first day, last day)] of the days on which any of these lots ((unit id, batch id)) had fish in its unit
        (`present`), in order and without overlap (`last` None while fish are there still)."""
        found = []
        for lot in lots:
            came = None
            for day, count in zip(*self.timelines.get(lot, ((), ()))):
                if count > 0:
                    came = came or day
                elif came:
                    found.append((came, day))
                    came = None
            if came:
                found.append((came, None))
        merged = []
        for first, last in sorted(found, key=lambda span: span[0]):
            if merged and (merged[-1][1] is None or first <= merged[-1][1]):
                merged[-1] = merged[-1][0], None if None in (merged[-1][1], last) else max(merged[-1][1], last)
            else:
                merged.append((first, last))
        return merged

    def stays(self, unit_id, batch_ids):
        """[(first day, last day)] of the stays in the unit of the fish of these batches, oldest first: the days without a
        break on which fish of them were there at the end of the day (`last` None while they still are). A day on which
        every batch of them left and others came is a break too: from that day the unit holds other fish."""
        batch_ids = [batch_id for batch_id in batch_ids if (unit_id, batch_id) in self.timelines]
        found, before = [], set()
        for day in sorted({day for batch_id in batch_ids for day in self.timelines[(unit_id, batch_id)][0]}):
            now = {batch_id for batch_id in batch_ids if self.count_at_end(unit_id, batch_id, day) > 0}
            if not before & now:
                if before:
                    found[-1] = (found[-1][0], day - DAY)
                if now:
                    found.append((day, None))
            before = now
        return found


@dataclass
class BatchShare:
    """A batch in a unit now, from the fold."""
    batch: Batch
    count: int
    grams: Decimal
    since: object
    last_weighed: object
    fish_in: int
    deaths: int
    culls: int
    unit_count: int = 0      # the unit's fish of its kind (production or cleaner fish), for the share by count
    siblings: int = 1        # the batches of its kind in the unit, itself included
    lots: list = field(default_factory=list)   # sizes.Lot: its fish by size (a grading's classes kept apart)
    as_stocked: bool = False  # its average last measured is the stocking's mean weight (7-G3)
    sample: tuple = None      # (the fish that average was weighed on, the fish there then); None: not known (sampled.said)
    batch_life: object = None  # BatchLife: the batch since it was stocked, in every unit (7-G2); None: not read
    # Whether the person looking may read every line of the stay (REVIEW-1 M5; `stay_seen`, asked of LinesSeen when a
    # figure first needs it; None: every line): its own figures (survival here, the losses) are made of every line as the
    # system keeps them, and are not shown when some lie in a confidential cell they may not read (a death in a trial's
    # tank before it left the cell), as the batch's are not (BatchLife.seen).
    reads: object = None
    unit_id: object = None
    samples: Samples = None   # the fish of the stay taken as samples: left out of its survival, among its culls

    past = False             # in the unit now (PastShare: a batch that left it inside the correction window)

    @property
    def cleaner(self):
        """Cleaner fish (a cleaner-fish species), beside the unit's production fish (D-1)."""
        return self.batch.species.is_cleaner_fish

    @property
    def target(self):
        return FeedTarget.CLEANER_FISH if self.cleaner else FeedTarget.PRODUCTION

    @property
    def biomass_kg(self):
        return self.grams / 1000

    @property
    def avg_weight_g(self):
        return self.grams / self.count

    @property
    def percent_of_unit(self):
        return HUNDRED * self.count / self.unit_count

    @property
    def since_unread(self):
        """Whether the day the stay began is not for the person looking (`day_unread`)."""
        return day_unread(self.batch.pk, self.since)

    @property
    def stay_seen(self):
        return self.reads is None or self.reads.stay(self.unit_id, self.batch.pk, self.since)

    @property
    def survival(self):
        """The stay's survival, "Survival here": of the fish that came into the unit since the stay began; None when part
        of the stay is hidden from the person (`stay_seen`)."""
        return survival(self.fish_in, self.deaths, self.samples) if self.stay_seen else None

    @property
    def batch_survival(self):
        """The batch's survival since it was stocked, in every unit (7-G2); None when it is not read, or not shown to the
        person (BatchLife.seen)."""
        return self.batch_life.survival if self.batch_life is not None else None

    @property
    def losses(self):
        return self.deaths + self.culls if self.stay_seen else None


@dataclass(frozen=True)
class BatchLife:
    """A batch since it was stocked, in every unit it was in (7-G2): the fish stocked (an opening balance's, taken over)
    as every recount since corrected them (`stocked`: a stay's fish that came in are counted so too, STK-9), those that
    died (deaths only, owner decision Q2), its first stocking's day (an opening balance's takeover day: the
    deaths before it are not known, `opening`), and whether the person looking may read every line of it (`seen`, asked
    of LinesSeen when a figure first needs it; None: every line): a batch figure is never made with lines hidden from
    them (a death in a confidential trial's tank), it is not shown."""
    stocked: int
    deaths: int
    since: object
    opening: bool = False
    batch_id: object = None
    reads: object = None
    samples: Samples = None

    @property
    def seen(self):
        return self.reads is None or self.reads.batch(self.batch_id)

    @property
    def survival(self):
        return survival(self.stocked, self.deaths, self.samples) if self.seen else None


def day_unread(batch_id, day):
    """Whether what was done to the batch on `day` is hidden from the person looking: a trial stocked, weighed or moved the fish
    that day, and no line of the batch they may read bears the day. The fish, their number and their weight today are for
    whoever keeps the tank they are in now; the day it was done is said as not shown."""
    if day is None or (batch_id, day) not in sealing.hidden_values(
            StockMovement, 'batch_id', 'operation__date', where=Q(operation__is_deleted=False)):
        return False
    return not sealing.memo(('a line read', batch_id, day), lambda: StockMovement.objects.filter(
        batch=batch_id, operation__date=day, operation__is_deleted=False).exists())


def seen_lines(batch_ids):
    """{(unit id, batch id, day): how many live lines of these batches the person looking may read} (the lines' sealed
    manager), in one grouped statement; None, with no statement, when no confidential work is hidden from them
    (core.sealing.reach, read once a request by the seal itself). Set against the ledger's own lines (`ledger`, every
    line, read as the system), it says which of a batch's lines, a stay's, lie where they may not read."""
    if not any(sealing.reach().hidden.values()):
        return None
    return {(unit_id, batch_id, day): count for unit_id, batch_id, day, count in
            live_lines().filter(batch_id__in=list(batch_ids)).order_by()
            .values('unit_id', 'batch_id', 'operation__date').annotate(lines=Count('id'))
            .values_list('unit_id', 'batch_id', 'operation__date', 'lines')}


class LinesSeen:
    """Which of a stock read's lines (`lines`, the ledger's, every line as the system) the person looking may read,
    asked once, when a batch's or a stay's figure first needs it (seen_lines: one grouped statement, none when no
    confidential work is hidden from them): a page or a poll that shows no such figure asks nothing more."""

    def __init__(self, lines, batch_ids):
        # who is looking now (core.sealing.capture): asked later, it is still who the stock was read for
        self._lines, self._batch_ids, self._days, self._looking = lines, list(batch_ids), None, sealing.capture()

    def _hidden(self):
        """{(unit id, batch id): {the days on which a line of theirs is hidden from the person}}."""
        if self._days is None:
            with sealing.restore(self._looking):
                read = seen_lines(self._batch_ids)
            self._days = {}
            if read is not None:
                every = Counter((line.unit_id, line.batch_id, line.op.date) for line in self._lines)
                for (unit_id, batch_id, day), count in every.items():
                    if read.get((unit_id, batch_id, day), 0) != count:
                        self._days.setdefault((unit_id, batch_id), set()).add(day)
        return self._days

    def batch(self, batch_id):
        """Whether they may read every line of the batch, in every unit."""
        return not any(batch == batch_id for _unit_id, batch in self._hidden())

    def stay(self, unit_id, batch_id, since):
        """Whether they may read every line of the batch's stay in the unit since `since` (its first day)."""
        days = self._hidden().get((unit_id, batch_id))
        return not days or (since is not None and max(days) < since)

    def between(self, unit_id, batch_id, first, last):
        """Whether they may read every line of the batch in the unit from `first` to `last` (both included): what a figure
        between two measured points asks (the FCR's window: farm.feeding.read.figures)."""
        return not any(first <= day <= last for day in self._hidden().get((unit_id, batch_id), ()))


def batch_lives(lines, batch_ids, reads=None):
    """{batch id: BatchLife} of these batches from their ledger lines (`ledger`, every line, read as the system), each
    told whether the person looking reads every one of them (`reads`, LinesSeen: made here when not given)."""
    reads = reads or LinesSeen(lines, batch_ids)
    found = {batch_id: [0, 0, None, False, None] for batch_id in batch_ids}
    if any(as_sample(line.kind, line.reason) for line in lines):
        lines = sorted(lines, key=lambda line: line.op.date)            # samples are left out from the day after them on
    for line in lines:
        life = found.get(line.batch_id)
        if life is None:
            continue
        if life[4] is not None:
            life[4].until(line.op.date, life[0], life[1])
        if line.kind == MovementKind.INPUT:
            life[0] += line.count_delta
            if life[2] is None or line.op.date < life[2]:
                life[2], life[3] = line.op.date, line.op.stocked_on is not None
        elif line.reason == AdjustmentReason.COUNT_CORRECTION:
            life[0] += line.count_delta
        elif line.kind == MovementKind.MORTALITY:
            life[1] -= line.count_delta
        elif as_sample(line.kind, line.reason):
            life[4] = life[4] or Samples()
            life[4].take(line.op.date, -line.count_delta)
    return {batch_id: BatchLife(stocked, deaths, since, opening, batch_id, reads, samples)
            for batch_id, (stocked, deaths, since, opening, samples) in found.items()}


@dataclass(frozen=True)
class PastShare:
    """A batch that has no fish in a unit now and had some on a day a record may still be dated on (inside the
    correction window): what a dialog offers beside the batches there now, so that a mortality, a weighing or a
    treatment of a day the fish were there can still be entered once the unit is empty (flow fault S-04). The
    service decides on the record's own day, as for every record."""
    batch: Batch
    until: object                # the last day it had fish in the unit: they left on it

    past = True
    count = 0

    @property
    def cleaner(self):
        return self.batch.species.is_cleaner_fish


def ever_stocked():
    """The units that ever had fish the person looking may see, as a query of their ids."""
    return StockMovement.objects.filter(operation__is_deleted=False).values('unit')


def left_within(units, first_of, production=False):
    """{unit id: [PastShare]} of the batches that have no fish in a unit now and still had some on a day from
    `first_of(unit)` on (the first day a record of the unit may be dated: farm.stock.dates.earliest), by code; a unit
    with none is left out. With `production`, production fish only. THE gate of a dialog that records something of a
    past day: fish that were there on a day that may still be dated, not fish there today."""
    units = list(units)
    from_day = {unit.pk: first_of(unit) for unit in units}
    if not units:
        return {}
    presence = Presence.of_units(list(from_day), since=min(from_day.values()))
    gone = defaultdict(list)
    for unit in units:
        first = from_day[unit.pk]
        for batch_id in presence.batches.get(unit.pk, ()):
            days, counts = presence.timelines[(unit.pk, batch_id)]
            if counts[-1] <= 0 and days[-1] >= first:
                gone[unit.pk].append((batch_id, days[-1]))
    batches = batches_of({batch_id for found in gone.values() for batch_id, _day in found})
    shares = {unit_id: sorted((PastShare(batches[batch_id], day) for batch_id, day in found
                               if not (production and batches[batch_id].species.is_cleaner_fish)),
                              key=lambda share: share.batch.code)
              for unit_id, found in gone.items()}
    return {unit_id: found for unit_id, found in shares.items() if found}


def offered_day(unit):
    """The day a dialog offers for a new record of `unit` (None: no unit chosen yet): its today while it holds fish;
    NONE when it is empty now. A record of an emptied unit is of a day its fish were still there (flow fault S-04), which
    the person gives: today would be refused ("T-01 holds no fish on …"), and offering it invited that (review F-09:
    the stock dialogs gave no day, the feeding, treatment and sea-lice dialogs still gave today)."""
    if unit is not None and not unit_counts([unit.pk]).get(unit.pk):
        return None
    return local_today(unit)


def offered(unit, stock, first):
    """The batches a dialog of `unit` offers: those in it now (`stock`, its UnitStock or None) and those that left it
    on a day from `first` on (`left_within`)."""
    return [*(stock.shares if stock else []), *left_within([unit], lambda _unit: first).get(unit.pk, [])]


def held_together(stocks):
    """(the kilos, whether any of them is an estimate) of several units' fish: the total of what each unit shows
    (`UnitStock.held_kg`), so a head, a tile and a column say one figure (STK-5: 500 kg above a row of 590)."""
    stocks = list(stocks)
    return (sum((stock.held_kg for stock in stocks), Decimal(0)),
            any(stock.estimate is not None and stock.estimate.estimated for stock in stocks))


@dataclass
class UnitStock:
    """The fish in one unit now: every batch in it (`shares`), and the unit's figures, which are those of its
    production fish (`counted`). Cleaner fish beside them (D-1) are not in a unit's fish, biomass, density or
    capacity (D-2): they are their own figures, `of(FeedTarget.CLEANER_FISH)`. Density and capacity are of `held_kg`:
    the estimate when a page gave it one (`estimate`: farm.feeding.read.with_estimates, REVIEW-06-08 M2), else the
    book; the book alone does not grow between weighings."""
    unit: Tank
    shares: list = field(default_factory=list)
    target: str = FeedTarget.PRODUCTION
    estimate: object = None       # farm.feeding.read.Estimate of these fish now, when a page asked for it

    @property
    def counted(self):
        """The shares the figures are of: the production fish, or the cleaner fish of `of`."""
        return [share for share in self.shares if share.target == self.target]

    @property
    def cleaner(self):
        """The cleaner fish's shares beside the production fish (D-1)."""
        return [share for share in self.shares if share.cleaner]

    @property
    def cleaner_stock(self):
        """The cleaner fish as a unit's figures of their own (count, biomass, average)."""
        return self.of(FeedTarget.CLEANER_FISH)

    def of(self, target):
        """The unit's fish of one kind, production or cleaner fish, with their own figures."""
        return UnitStock(self.unit, [share for share in self.shares if share.target == target], target)

    @property
    def count(self):
        return sum(share.count for share in self.counted)

    @property
    def grams(self):
        return sum((share.grams for share in self.counted), Decimal(0))

    @property
    def biomass_kg(self):
        return self.grams / 1000

    @property
    def avg_weight_g(self):
        return self.grams / self.count if self.count else None

    @property
    def volume_m3(self):
        """The volume the fish live in: the water volume, else the volume."""
        return self.unit.water_volume_m3 or self.unit.volume_m3

    @property
    def held_kg(self):
        """The biomass density, capacity and the room left are read from: the estimate now when one was given (M2),
        else the book."""
        return self.estimate.biomass_kg if self.estimate is not None else self.biomass_kg

    @property
    def density(self):
        volume = self.volume_m3
        return self.held_kg / volume if volume else None

    @property
    def capacity(self):
        maximum = self.unit.max_biomass_kg
        return HUNDRED * self.held_kg / maximum if maximum else None

    @property
    def over_capacity(self):
        return self.capacity is not None and self.capacity > HUNDRED

    @property
    def high_mark(self):
        """The share of its capacity (%) above which a unit is nearly full: the tick on its bar, the platform owner's."""
        return platform.capacity_high_percent()

    @property
    def nearly_full(self):
        return self.capacity is not None and self.capacity > self.high_mark

    @property
    def since(self):
        """The start of the current stay of the unit's fish: the production fish's, the cleaner fish's when a unit
        holds only them."""
        return min((share.since for share in self.counted or self.shares), default=None)

    @property
    def fish_in(self):
        return sum(share.fish_in for share in self.counted)

    @property
    def deaths(self):
        return sum(share.deaths for share in self.counted)

    @property
    def culls(self):
        return sum(share.culls for share in self.counted)

    @property
    def stay_seen(self):
        """Whether the person looking may read every line of the stay of each of its batches (BatchShare.stay_seen): the
        unit's stay figures are not shown otherwise (REVIEW-1 M5)."""
        return all(share.stay_seen for share in self.counted)

    @property
    def losses(self):
        return self.deaths + self.culls if self.stay_seen else None

    @property
    def survival(self):
        return together(self.counted) if self.stay_seen else None

    @property
    def last_weighed(self):
        return max((share.last_weighed for share in self.counted if share.last_weighed), default=None)

    @property
    def as_stocked(self):
        """Whether the unit's last measured average is a stocking's mean weight (7-G3): every batch measured on that day
        was measured at its stocking."""
        day = self.last_weighed
        return day is not None and all(share.as_stocked for share in self.counted if share.last_weighed == day)

    @property
    def sample(self):
        """The sample its last measured average was weighed on, of several batches the smallest (sampled.fewest)."""
        return sampled.fewest(share.sample for share in self.counted if share.last_weighed == self.last_weighed)

    @property
    def one_batch(self):
        """The unit's only batch of its kind (its BatchShare), whose batch figures a card can say beside the unit's; None
        with several."""
        counted = self.counted
        return counted[0] if len(counted) == 1 else None

    @property
    def batches(self):
        return [share.batch for share in self.counted]

    @property
    def size_mixes(self):
        """[sizes.SizeMix] of every lot in the unit (production and cleaner fish, each against its own species) at the
        estimate the page gave the unit (`estimate`: farm.feeding.read.with_estimates, its capped factors), else at its
        measured weight with its day: one basis with the write's size question and the meal board's chip (REVIEW-1 of
        core-fixes-4, L11; the estimate density reads, computed as the system)."""
        return self.size_mixes_at(self.estimate.factors if self.estimate is not None else None)

    def size_mixes_at(self, factors=None):
        """The same at the feeding walk's estimates where feed was credited (`factors`: batch id -> the estimate over
        the measured average, sizes.size_mixes): what the meal board, which shows the estimates, warns about."""
        return size_mixes({share.batch.pk: share.lots for share in self.shares},
                          {share.batch.pk: share.batch for share in self.shares}, factors)

    def days(self, today):
        """How many days its fish have been here; None when that is not known, or not for the person looking."""
        if any(share.since_unread for share in self.counted or self.shares if share.since == self.since):
            return None
        return (today - self.since).days if self.since else None


def voided():
    """The voided operations the person may read: what a dialog can enter again (farm/stock/again.py)."""
    return StockOperation.all_objects.filter(is_deleted=True)


def operations_as_of(operation_ids, moment):
    """{operation id: StockOperation} of these operations, each voided as it was at `moment`: one voided after it is read
    as standing then, one voided by then as voided (a void undone since is read as it stands now: an operation keeps no
    history of its voids). Read, never saved: `save` and `delete` raise."""
    found = StockOperation.all_objects.in_bulk(list(operation_ids)) if operation_ids else {}
    for operation in found.values():
        if operation.is_deleted and operation.deleted_at is not None and operation.deleted_at > moment:
            operation.is_deleted = False
        operation.save = operation.delete = _read_only
    return found


def _read_only(*args, **kwargs):
    raise TypeError('An operation as it stood at a past moment is read, never saved or deleted.')


def batches_of(batch_ids):
    """{batch id: Batch, with its species} of these batches (deleted ones too: a record that names one still names it)."""
    return Batch.all_objects.select_related('species').in_bulk(batch_ids)


def every_batch():
    """Every batch the person may read, newest first, one of a voided stocking too: what a page of past records filters by."""
    return list(Batch.all_objects.order_by('-input_date', '-code'))


def operations_of(batch):
    """The ids of the operations with a line of this batch: a queryset, for the records that name an operation."""
    return StockMovement.objects.filter(batch=batch).values('operation')


def operations_named(pks):
    """{str(operation id): StockOperation, with its lines and their units} of these operations, voided ones too, as whoever is
    looking may read them: for a record that names an operation."""
    return {str(each.pk): each for each in StockOperation.all_objects.filter(pk__in=list(pks)).prefetch_related(lines_with_units())}


def lines_with_units(path='movements'):
    """The prefetch of the lines of operations with each line's unit, its site and clock: for a page that names operations
    (`path`: where the lines stand from the row it reads)."""
    return Prefetch(path, StockMovement.objects.select_related('unit__production_department__site'))


def withheld(units):
    """{the ids of those of `units` whose data the person looking may not read today}: the tank's own seal (core.sealing,
    a master record sealed while today is inside a cell) read for the part `data`, the stock's. A holder of a
    confidential experiment's water or systems sees its tanks, never their fish: the fold reads every line of a batch as
    the system, so fish stocked before the cell were shown with the cell's own lines (a death, a harvest) folded in, more
    of the data than an outsider, who reads none of it (REVIEW-6 §4). Such a tank says so, never "empty", and takes no
    stock or feeding write from them (sealing-hotfix REVIEW-1 M-2). A unit out of every such cell is none of them, whatever
    fish it holds: those a trial stocked and left in it are fed, watched and held by their withdrawal by whoever keeps the
    tank now, so their batch is read there (farm/sealing.py `_in_an_open_unit`; before it such a tank read as empty, and
    fish were stocked on top, EXP-17, then as closed to the people who were to tend it). None for the system and a person
    from whom nothing is hidden, with no query; read once a request for the same units otherwise (sealing.memo)."""
    return withheld_ids([unit.pk for unit in units])


def withheld_ids(ids):
    """`withheld` of units named by their ids."""
    if not ids or not any(sealing.reach().hidden.values()):
        return frozenset()

    def read():
        shown = set(sealing.narrow(Tank.all_objects.filter(pk__in=ids), part='data').values_list('pk', flat=True))
        return frozenset(pk for pk in ids if pk not in shown)
    return sealing.memo(('withheld', frozenset(ids)), read)


def data_shown(units):
    """`units` less those whose data the person looking may not read today (`withheld`)."""
    units = list(units)
    hidden = withheld(units)
    return [unit for unit in units if unit.pk not in hidden] if hidden else units


def day_shown(units, day, model=StockMovement, own=False):
    """`day`, or None when a row of `model` on any of `units` dated `day` would be hidden from the person looking
    (core.sealing.hidden_places; a model that spans days is asked of that one day): what a write's dialog may read and
    show of a day (core-fixes-6 A1: the handling panel, the weighing's estimate, the treatment's fast, the feeding's
    split and fast), the services' guard (farm.stock.services.refuse_withheld, `own` as there) asked by the page before
    it reads the book. None for no day."""
    if day is None:
        return None
    units = list(units)
    span = isinstance(sealing.seal_of(model).day, tuple)
    # a day ahead of a unit's today is not asked: the form refuses it as in the future, never tells a booking
    places = [(unit.pk, (day, day) if span else day) for unit in units if day <= local_today(unit)]
    return None if places and sealing.hidden_places(model, places, own=own) else day


def next_with_fish(unit):
    """The unit with fish after `unit` on its site, as the list of units stands (department, then code), of those whose data the
    person may read; None when it is the last, or stands on no site."""
    department = unit.production_department
    if department.site_id is None:
        return None
    holding = {row['unit_id'] for row in fish_now('unit_id')}
    after = Tank.objects.filter(Q(production_department__name__gt=department.name)
                                | Q(production_department__name=department.name, code__gt=unit.code),
                                production_department__site=department.site_id, pk__in=holding)
    return next(iter(data_shown(after.select_related('production_department').order_by('production_department__name', 'code'))), None)


def stock_of(units):
    """{unit id: UnitStock} of the units that hold fish now, of those whose data the person may read (`data_shown`); a
    unit without fish is left out."""
    units = data_shown(units)
    # none of these batches is hidden from the person: their units would be withheld
    batch_ids = {row['batch_id'] for row in fish_now('batch_id', unit_id__in=[unit.pk for unit in units])}
    if not batch_ids:
        return {}
    lots = Lots()
    lines = ledger(batch_ids)
    reads = LinesSeen(lines, batch_ids)
    return _unit_stocks(units, fold(lines, before=lots.before, on_line=lots.line), batch_ids, lots,
                        batch_lives(lines, batch_ids, reads), reads)


def stock_on(units, day):
    """{unit id: UnitStock} of the units that held fish at the end of `day` (after every operation dated that day
    or before): the fold of the batches in them from `day` on, cut at `day`. A month's last day gives its closing stock, the
    day before it its opening stock. A unit without fish then is left out."""
    batch_ids = batches_since([unit.pk for unit in units], day)
    lines = [line for line in ledger(batch_ids) if line.op.date <= day]
    lots = Lots()
    return _unit_stocks(units, fold(lines, before=lots.before, on_line=lots.line), batch_ids, lots) if lines else {}


def _unit_stocks(units, shares, batch_ids, lots=None, lives=None, reads=None):
    """{unit id: UnitStock} of `units` from the fold's shares: each unit's batches with fish, oldest stay first, with
    their batch's life (`lives`, batch_lives; the stock now reads it, a past day's stock does not) and whether the person
    looking reads every line of the stay (`reads`, LinesSeen: a stay with a line hidden from them on or after its first
    day is not)."""
    batches = batches_of(batch_ids)
    by_id = {unit.pk: unit for unit in units}
    stock = {}
    for (unit_id, batch_id), share in shares.items():
        if share.count and unit_id in by_id:
            stock.setdefault(unit_id, UnitStock(by_id[unit_id])).shares.append(BatchShare(
                batches[batch_id], share.count, share.grams, share.since, share.last_weighed, share.fish_in,
                share.deaths, share.culls, lots=lots.of.get((unit_id, batch_id), []) if lots else [],
                as_stocked=share.as_stocked, sample=share.sample, batch_life=(lives or {}).get(batch_id), reads=reads, unit_id=unit_id,
                samples=share.samples))
    for unit_stock in stock.values():
        kinds = {target: unit_stock.of(target) for target in FeedTarget.values}
        unit_stock.shares.sort(key=lambda share: (share.cleaner, share.since, share.batch.code))
        for share in unit_stock.shares:
            share.unit_count = kinds[share.target].count
            share.siblings = len(kinds[share.target].shares)
    return stock


class InPeriod(NamedTuple):
    """What a monthly or weekly report reads of its units: the stock at the end of the day before the period
    (`opening`) and at its last day (`closing`), as `stock_on` gives them, and the live lines dated in it (`lines`)."""
    opening: dict
    closing: dict
    lines: list


def in_period(units, first, last):
    """The InPeriod of `units` from the day `first` to the day `last`, both included."""
    return InPeriod(stock_on(units, first - DAY), stock_on(units, last), movements(units, first, last))


@dataclass(frozen=True)
class Movement:
    """A live ledger line of a unit in a period, as the reports read it: what it did, its reason, the grams the fold
    moved with it (None for a weighing, which sets the grams instead), and for a transfer the unit at its other end."""
    line_id: int
    operation_id: object
    operation_kind: str
    date: object
    unit_id: object
    batch_id: object
    kind: str
    count: int                  # count_delta: + into the unit, - out of it, 0 for a weighing
    reason: str
    grams: Decimal = None
    measured_weight_kg: Decimal = None
    other_unit_id: object = None
    opening: bool = False       # a line of an opening balance: fish the farm already had, never fish stocked

    @property
    def kilos(self):
        """The weighed kilos when the line has them (dead fish, a harvest's catch), else the fold's."""
        if self.measured_weight_kg is not None:
            return self.measured_weight_kg
        return None if self.grams is None else self.grams / 1000


def movements(units, first, last):
    """[Movement] of the live lines in `units` dated from `first` to `last` (both included), in the fold's order. The
    grams come from folding every line up to `last` of the batches in the units from `first` on, so a line moves exactly what
    the stock says it moved; a transfer's other end is the line of the same operation with the same pair. A suspected escape
    whose fish nobody has counted moved none and is not among them (`uncounted_escapes`)."""
    unit_ids = {unit.pk for unit in units}
    lines = [line for line in ledger(batches_since(unit_ids, first)) if line.op.date <= last]
    grams = {}
    fold(lines, on_line=lambda line, share, moved: grams.__setitem__(line.id, moved))
    ends = {}
    for line in lines:
        if line.pair is not None:
            ends.setdefault((line.op.id, line.pair), []).append(line)
    found = []
    for line in sorted(lines, key=lambda line: (line.op.date, line.op.seq, line.id)):
        if line.unit_id not in unit_ids or line.op.date < first or line.uncounted:
            continue
        other = None
        if line.pair is not None:
            other = next((end.unit_id for end in ends[(line.op.id, line.pair)] if end.id != line.id), None)
        found.append(Movement(line.id, line.op.id, line.op.kind, line.op.date, line.unit_id, line.batch_id, line.kind,
                              line.count_delta, line.reason, grams.get(line.id), line.measured_weight_kg, other,
                              line.op.stocked_on is not None))
    return found


def uncounted_escapes(units, first, last):
    """The live lines of the suspected escapes from `units` dated from `first` to `last` whose fish nobody has counted: what every
    figure of fish and losses of those days is without."""
    return list(live_lines().filter(unit__in=units, kind=MovementKind.ADJUSTMENT, count_delta=0, operation__date__range=(first, last))
                .select_related('operation', 'unit').order_by('operation__date', 'id'))


def harvests_on(unit, first, last):
    """The live harvest operations that took fish out of `unit` on a day from `first` to `last`, oldest first: the
    harvests a unit's water history marks (Tank › Water). Through the lines' sealed manager: a harvest whose line in this
    unit is hidden from the person (it was taken in a trial's cell) is not marked."""
    return (StockOperation.objects.filter(
        sealing.visible_exists(StockMovement, 'operation', unit=unit, kind=MovementKind.HARVEST),
        date__gte=first, date__lte=last).order_by('date'))


def lines_of(unit_ids, first, last):
    """The live stock lines of these units whose operation is dated from `first` to `last` (both included), with their
    operation and batch: the ledger's rows as recorded (an experiment's raw data, experiments/rawdata.py)."""
    return live_lines().filter(unit__in=unit_ids, operation__date__range=(first, last)).select_related('operation',
                                                                                                        'batch')
