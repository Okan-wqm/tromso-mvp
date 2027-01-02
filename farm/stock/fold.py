"""The stock as the ledger says it: one pure, date-ordered fold of the live lines (stock-db §6.3).

The count of a batch in a unit is the sum of its lines; the biomass needs the order of events, so it is
this one function over the lines, ordered by the operation's date, then by the order the operations
were entered (the first line id of each; one entered again in place of a voided one, on its day, keeps that
one's: a correction never moves what was recorded after it, STK-3), and inside an operation removals first,
then weighings, then arrivals. Nothing here touches the database: the stock service, the page and check_stock all
fold the same way, and the feeding walk (farm/feeding/fold.py) reads the same fold through its hooks.

The rules (the source got each of these wrong somewhere, STK-14, STK-24, STK-29):
- fish leave at the share's own average on that day, so the average does not move;
- fish of a stated weight (selected fish) leave with that weight, and may not weigh as much as the
  whole share: weigh the unit first;
- the last fish out take whatever the book holds, so no biomass is left without fish;
- a weighing sets the share's biomass to its count times the measured average;
- fish moved between units arrive with exactly the grams that left the source;
- a grading is a weighing of the whole lot: the graded fish carry their measured weight and the
  fish that stay get their own measured average (a weighing line of the same operation). Fish it leaves
  without one (it graded every fish, and a record before it was corrected since) were not weighed: they keep the
  average the book had, never what the graded fish's weights leave over (STK-2: 10 fish of 100 g read 4,050 g each).
  No write makes such a grading (`unsettled`);
- an opening balance (fish the farm already had when it started using the platform) starts their stay on the real
  stocking date, and its average counts as measured on its own day, the takeover day;
- the day the share's average was last measured (`last_weighed`) is kept for every way fish come into a unit where the
  batch had none (7-G3): a stocking's mean weight is its first measured weight (`as_stocked`: the pages say "as stocked"
  with its day, never a farm weighing), graded fish and an opening balance were measured on their day, and fish moved by
  a plain transfer bring the day theirs was measured. A weighing measures the whole share on its day.
Grams are Decimals at full precision, never rounded here; the page rounds for display."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import groupby

from farm.models.stock import AdjustmentReason, MovementKind, OperationKind

from .survival import Samples, as_sample

ZERO = Decimal(0)


@dataclass(frozen=True)
class Op:
    """An operation as the fold needs it."""
    id: object
    kind: str
    date: date
    seq: object       # the order of entry, which orders operations within a day: (the place it keeps, its first line id)
    stocked_on: date = None   # an opening balance's: its batch's real stocking date, before the operation's own day
    empties: bool = False     # a harvest that emptied its unit of the batch, as the person said (HarvestRecord.emptied)


@dataclass(frozen=True)
class Line:
    id: int
    op: Op
    unit_id: object
    batch_id: object
    kind: str
    count_delta: int
    avg_weight_g: Decimal = None
    pair: int = None
    # A weighed total beside the book (dead fish, a harvest's catch): never in the fold, read by the
    # feeding walk for the biomass removed.
    measured_weight_kg: Decimal = None
    # The line's reason (a mortality's cause, a cull's reason): read by the reports; the fold reads a recount's, and
    # whether a cull's fish were taken as samples.
    reason: str = ''
    # Its batch is of a cleaner-fish species (D-1): never in the fold, read by the feeding walk, which feeds the
    # cleaner fish and the production fish of a unit apart.
    cleaner: bool = False
    # How many fish a weighing's average was weighed on; None when only the average is known.
    sample: int = None

    @property
    def uncounted(self):
        """Whether it is a suspected escape whose fish nobody has counted: no fish leave until they are."""
        return self.kind == MovementKind.ADJUSTMENT and self.count_delta == 0


class StockError(Exception):
    """The lines describe something that cannot happen; `line` is where it happens."""
    SHORT = 'short'                        # more fish out than the batch has in the unit that day
    NOTHING_TO_WEIGH = 'nothing_to_weigh'  # a weighing where the batch has no fish that day
    OVER_BOOK = 'over_book'                # selected fish weigh as much as the whole share or more
    NO_AVERAGE = 'no_average'              # fish added at the share's average where it has none
    UNPAIRED = 'unpaired'                  # a transfer in without its transfer out
    NO_BIOMASS = 'no_biomass'              # fish left with no biomass
    UNWEIGHED = 'unweighed'                # a grading leaves fish in its source it did not weigh (`unsettled`)
    NOT_EMPTIED = 'not_emptied'            # a harvest that emptied its unit leaves fish in it (`unsettled`)

    def __init__(self, reason, line, available=0):
        super().__init__(reason)
        self.reason, self.line, self.available = reason, line, available


@dataclass
class Share:
    """One batch in one unit. `since` is the start of the current stay (the day the batch last arrived
    in the unit while it had none of it there); the counters run from then."""
    count: int = 0
    grams: Decimal = ZERO
    since: date = None
    last_weighed: date = None
    as_stocked: bool = False      # the average last measured is the stocking's mean weight (7-G3)
    sample: tuple = None          # (the fish it was weighed on, the fish there then); None: not known (farm/stock/sampled.py)
    fish_in: int = 0
    deaths: int = 0
    culls: int = 0                # fish taken as samples too; `samples`: what they are in the survival, None without any
    samples: Samples = None

    @property
    def biomass_kg(self):
        return self.grams / 1000

    @property
    def avg_weight_g(self):
        return self.grams / self.count if self.count else None


def _stage(line):
    if line.count_delta < 0:
        return 0
    return 1 if line.kind == MovementKind.WEIGHING else 2


def operations(lines):
    """[(op, its lines)] in the order they happened."""
    ordered = sorted(lines, key=lambda line: (line.op.date, line.op.seq, _stage(line), line.id))
    return [(op, list(group)) for op, group in groupby(ordered, key=lambda line: line.op)]


def _take(share, k, line, weighed=frozenset()):
    """Takes `k` fish out of the share; returns the grams that left. `weighed`: the shares the operation weighs too."""
    if k > share.count:
        raise StockError(StockError.SHORT, line, share.count)
    weight = line.avg_weight_g
    if weight is not None and line.op.kind == OperationKind.GRADING:
        out = k * weight                        # graded fish carry their measured weight
        if (line.unit_id, line.batch_id) not in weighed:
            kept = share.grams * (share.count - k) / share.count     # fish it did not weigh keep the average they had
            share.count, share.grams = share.count - k, kept
            return out
    elif k == share.count:
        out = share.grams                       # the last fish take what the book holds
    elif weight is None:
        out = share.grams * k / share.count     # at the share's average
    else:
        out = k * weight                        # selected fish of a stated weight
        if out >= share.grams:
            raise StockError(StockError.OVER_BOOK, line)
    share.count -= k
    share.grams = share.grams - out if share.count else ZERO
    return out


def _weighed(op_lines):
    """{(unit id, batch id)} of the shares an operation weighs."""
    return frozenset((line.unit_id, line.batch_id) for line in op_lines if line.kind == MovementKind.WEIGHING)


def unsettled(op, op_lines, shares):
    """What an operation said of the fish that stay and the ledger no longer bears out, as a StockError, or None:
    `shares` as they are after it (fold's `observe`). A grading weighed the whole lot, so fish that stay in its source
    have their own weight (its weighing line); a harvest that emptied its unit of the batch (`Op.empties`) leaves none of
    it there. An operation cannot be entered so, but a record before it, corrected
    since, can leave fish it never saw. The fold reads such a ledger all the same (a page never fails on it): the
    writes refuse to make one (farm.stock.services `_validate`) and check_stock names one that is there."""
    if op.kind == OperationKind.GRADING:
        weighed = _weighed(op_lines)
        for line in op_lines:
            key = (line.unit_id, line.batch_id)
            if line.kind == MovementKind.TRANSFER_OUT and key not in weighed and shares[key].count:
                return StockError(StockError.UNWEIGHED, line, shares[key].count)
    if op.empties:
        for line in op_lines:
            if line.kind == MovementKind.HARVEST and shares[(line.unit_id, line.batch_id)].count:
                return StockError(StockError.NOT_EMPTIED, line, shares[(line.unit_id, line.batch_id)].count)
    return None


def _arriving(share, line, moved):
    """The grams of the fish a line brings in."""
    if line.kind == MovementKind.TRANSFER_IN:
        if line.pair not in moved:
            raise StockError(StockError.UNPAIRED, line)
        return moved[line.pair]
    if line.avg_weight_g is not None:
        return line.count_delta * line.avg_weight_g
    if not share.count:
        raise StockError(StockError.NO_AVERAGE, line)
    return share.grams * line.count_delta / share.count


def _measured(line, op, measured):
    """(the day the average of fish arriving where their batch had none was measured, whether it was their stocking's
    mean weight, the sample it was weighed on): a stocking's own day (an opening balance's takeover day is the farm's count, not a stocking's weight),
    a transfer's fish bring theirs (a grading's were weighed on its day), anything else has none."""
    if line.kind == MovementKind.INPUT:
        return op.date, op.stocked_on is None, None
    if line.kind == MovementKind.TRANSFER_IN:
        return measured.get(line.pair, (None, False, None))
    return None, False, None


def fold(lines, observe=None, *, before=None, on_line=None):
    """{(unit id, batch id): Share} after every line. `observe(op, shares)` is called after each
    operation, with the shares as they are then (the stock service checks capacity and species there),
    `before(op, shares)` before it, and `on_line(line, share, grams)` after each line with the grams it
    moved: the grams that left, or came in (None for a weighing, which sets the share's grams). Raises
    StockError at the first line that cannot happen."""
    shares = {}
    for op, op_lines in operations(lines):
        if before is not None:
            before(op, shares)
        moved = {}
        measured = {}           # pair -> (the day the moved fish's average was measured, whether at their stocking, its sample)
        touched = []
        weighed = _weighed(op_lines)
        for line in op_lines:
            share = shares.setdefault((line.unit_id, line.batch_id), Share())
            touched.append((share, line))
            k = line.count_delta
            grams = None
            if share.samples is not None:
                share.samples.until(op.date, share.fish_in, share.deaths)
            if line.uncounted:
                if not share.count:
                    raise StockError(StockError.SHORT, line)
                grams = ZERO
            elif k < 0:
                out = grams = _take(share, -k, line, weighed)
                if line.kind == MovementKind.MORTALITY:
                    share.deaths -= k
                elif line.kind == MovementKind.CULL:
                    share.culls -= k
                    if as_sample(line.kind, line.reason):
                        share.samples = share.samples or Samples()
                        share.samples.take(op.date, -k)
                elif line.reason == AdjustmentReason.COUNT_CORRECTION:
                    share.fish_in += k          # a recount says how many fish came in, fewer as well as more (STK-9)
                elif line.kind == MovementKind.TRANSFER_OUT:
                    moved[line.pair] = out
                    measured[line.pair] = ((op.date, False, None) if op.kind == OperationKind.GRADING
                                           else (share.last_weighed, share.as_stocked, share.sample))
            elif line.kind == MovementKind.WEIGHING:
                if not share.count:
                    raise StockError(StockError.NOTHING_TO_WEIGH, line)
                share.grams = share.count * line.avg_weight_g
                share.last_weighed, share.as_stocked = op.date, False
                share.sample = (line.sample, share.count) if line.sample else None
            else:
                grams = _arriving(share, line, moved)
                if not share.count:
                    share.since, share.fish_in, share.deaths, share.culls = op.stocked_on or op.date, 0, 0, 0
                    share.last_weighed, share.as_stocked, share.sample = _measured(line, op, measured)
                    share.samples = None
                share.count += k
                share.grams += grams
                share.fish_in += k
            if on_line is not None:
                on_line(line, share, grams)
        for share, line in touched:
            if share.count and share.grams <= 0:
                raise StockError(StockError.NO_BIOMASS, line)
        if observe:
            observe(op, shares)
    return shares


def unsettled_of(lines):
    """[(op, StockError)] of every operation of a ledger `unsettled` finds, in its order."""
    lines_of = {}
    for line in lines:
        lines_of.setdefault(line.op.id, []).append(line)
    found = []

    def observe(op, shares):
        if (problem := unsettled(op, lines_of[op.id], shares)) is not None:
            found.append((op, problem))

    fold(lines, observe)
    return found
