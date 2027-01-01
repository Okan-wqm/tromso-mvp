"""The store's book, worked out from its lines and the feeding records: pure, no database (inventory/read.py
loads the rows). A bucket is a lot in a location; one item is folded at a time, over every location of
every site, so a transfer between sites (owner decision Q-S6) is one fold.

Each day, in this order:

1. arrivals: delivered and moved-in lines add to their bucket;
2. departures: issued, written-off, returned and moved-out lines take from theirs, in the order entered;
3. feeding (feed only): the kilos each feeding record gave the site's units are drawn from the site's
   buckets, placed by its time against the counts of the day (after those that came before it) but, within
   a stage between two counts, from the stage's balance at its end, as main drew it against a day's moves (an
   arrival later in the stage covers an earlier feeding: R4-L2 of REVIEW-4, for core-fixes-6), first expired
   first out: lots not expired that day by expiry (none last),
   then by the day the lot first arrived, its number, the location's code; then expired lots, which is
   reported ("the book says feed of an expired lot was used"); what is left is **uncovered** feeding,
   reported per site and day and never refused (owner decision Q-S1: no later delivery fills it; it is
   fixed by recording the missing delivery on or before its day);
4. counts: a count sets every bucket of its location to the quantity counted (0 for what it does not
   list) at its time; its variance is the counted quantity less the book just before it (owner decision
   Q-S7);
5. the truth is the time it happened (REVIEW-2 and REVIEW-3 of core-fixes-3): what happened after a count,
   dated its day, comes after it (5-G3): the lines of its location in their place in the day (Op.seq: the
   operation's `ordered_at`, the time it happened, then `entered`, the order of entry), arrivals then
   departures, from what was counted; and a feeding after a count is drawn from what was counted (its
   time, `occurred`; a feeding and a count of one minute in the order they were recorded, the feeding
   first when that ties). Each location is cut at its own counts only, so a count of the silo moves no
   line of the store (`_stages`). Folded before the count, a transfer out entered after it was undone at
   its source by the count and kept at its destination, and feed given after a mid-day count was taken
   off the book before it (the count read +50 where it found the truth, and 50 kg stayed in the book).
   A time not given follows one rule for entries, counts and feeding alike (`occurred`).

The lines are facts a person recorded; the feeding is an estimate of which lots were fed (a record names
no lot). So a departure is checked against the **physical** book, the lines alone (`physical`): it may
never take a bucket below 0, on its day or later. And feeding draws only what no later departure of the
same bucket needs: its draw from a bucket is at most the lowest physical balance from that day up to the
bucket's next count, less what feeding drew before. The book therefore never goes below 0 and a recorded
departure never turns wrong because of a feeding (the source refused the feeding instead, STR-01)."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal

ZERO = Decimal(0)
LAST = datetime.max.replace(tzinfo=dt_timezone.utc)     # a count being entered: after every record of its minute


def occurred(day, said, recorded, zone):
    """(the moment, whether it was said): THE rule for the time a stock entry, a count or a feeding happened
    (REVIEW-3 of core-fixes-3, the coordinator's call). A time said is a minute of `day` on the clock of `zone`.
    Without one: recorded on its own day (on that clock), the minute it was recorded; else the start of its day.
    A function of what is stored (the day, the time said, the moment recorded), so a place never moves overnight."""
    if said is not None:
        return datetime.combine(day, said.replace(second=0, microsecond=0), tzinfo=zone), True
    if recorded.astimezone(zone).date() == day:
        return recorded.replace(second=0, microsecond=0), False
    return datetime.combine(day, time(0), tzinfo=zone), False
ARRIVALS = ('in', 'transfer_in')
DEPARTURES = ('out', 'transfer_out')


@dataclass(frozen=True)
class Op:
    id: object
    kind: str
    day: date
    seq: object            # its place in its day (ordered_at, entered): orders the operations of a day
    location: object = None   # a count's location
    created: object = None    # when it was recorded: a feeding of a count's minute is before it or after by this
    old: bool = False         # a count written before inventory 0003: it stands after every feeding of its day


@dataclass(frozen=True)
class Line:
    id: int
    op: Op
    lot: object
    location: object
    kind: str
    quantity: Decimal


@dataclass(frozen=True)
class Lot:
    id: object
    number: str
    expiry: date = None


@dataclass(frozen=True)
class Place:
    id: object
    site: object
    code: str


@dataclass(frozen=True)
class Shortfall:
    """A departure that takes its bucket below 0 in the physical book: `available` was there."""
    line: Line
    available: Decimal


@dataclass(frozen=True)
class Draw:
    day: date
    site: object
    bucket: tuple
    kg: Decimal
    expired: bool


@dataclass(frozen=True)
class Variance:
    op: Op
    bucket: tuple
    book: Decimal       # the book just before the count, at its time
    counted: Decimal

    @property
    def difference(self):
        return self.counted - self.book


@dataclass
class _Segment:
    """The physical balance of a bucket between two counts: points (day, balance after that day's moves),
    and the lowest balance from each point on (`floor`). It starts after `after` (a count's day) or at
    the beginning; `opened`: the count that opened it, (its time, when it was recorded), which a feeding of that day
    is drawn after when it came later."""
    after: date = None
    opened: tuple = None
    days: list = field(default_factory=list)
    values: list = field(default_factory=list)
    floor: list = field(default_factory=list)

    def point(self, day, value):
        if self.days and self.days[-1] == day:
            self.values[-1] = value
        else:
            self.days.append(day)
            self.values.append(value)

    def close(self):
        lowest, floor = None, []
        for value in reversed(self.values):
            lowest = value if lowest is None else min(lowest, value)
            floor.append(lowest)
        self.floor = list(reversed(floor))

    def index(self, day):
        """The point in force on `day`, or None before the first."""
        index = bisect_right(self.days, day) - 1
        return index if index >= 0 else None


def _moment(op):
    """The moment a count stands at among the feeding of its day, (its time, when it was recorded), or None: an old one
    (no time given, main's close of its day), which every feeding of its day comes before."""
    return (op.seq[0], op.created or LAST) if isinstance(op.seq, tuple) and not op.old else None


def _entered(op):
    """The order an operation was entered in (Op.seq's second part; a test's plain number is its own)."""
    return op.seq[1] if isinstance(op.seq, tuple) else op.seq


def _ordered(lines, legacy=False):
    """The lines in their day's order: the time it happened, then the order of entry; `legacy`, the order of entry
    alone, as main read a day (inventory 0003 placed a back-dated row at the start of its day, which main never did)."""
    if legacy:
        return sorted(lines, key=lambda line: (line.op.day, _entered(line.op), line.id))
    return sorted(lines, key=lambda line: (line.op.day, line.op.seq, line.id))


def _stages(moves, day_counts, legacy=False):
    """[(lines, counts)]: a day's moves and counts (each in the order entered), each location cut at its own
    counts only: stage n holds every line entered after n counts of its location that day, arrivals first
    and then departures, followed by the counts that are the (n + 1)th of their location. A count of the
    silo moves no line of the store (a departure entered before it stays covered by an arrival entered
    after it, as on any day); with no count the day is one stage, as before. `legacy`: the reading before
    5-G3 (every move of the day, then its counts), which `check_inventory` compares the book with."""
    if legacy:
        return [([line for line in moves if line.kind in ARRIVALS] + [line for line in moves if line.kind in DEPARTURES],
                 list(day_counts))]
    entered = defaultdict(list)                  # location -> the order of entry of its counts that day
    for op in day_counts:
        entered[op.location].append(op.seq)
    stages = defaultdict(lambda: ([], []))
    for line in moves:
        stages[bisect_left(entered[line.location], line.op.seq)][0].append(line)
    for op in day_counts:
        stages[entered[op.location].index(op.seq)][1].append(op)
    return [([line for line in lines if line.kind in ARRIVALS] + [line for line in lines if line.kind in DEPARTURES],
             counts) for lines, counts in (stages[n] for n in sorted(stages))]


def _physical(lines, counts, legacy=False):
    """The lines alone: each bucket's segments, the counts' resets, the first shortfall, and the balance each
    departure line leaves its bucket ({line id: (balance, the line, what was there before it)}): a write is judged on
    every departure's own balance, before and after it (R3-L1 of REVIEW-3 of core-fixes-3: a lowest balance per stage
    re-keyed when a count was added or voided, so a void that left an issue short was taken)."""
    days = defaultdict(lambda: ([], []))     # day -> (arrivals and departures in the order entered, counts)
    for line in _ordered(lines, legacy):
        if line.kind in ARRIVALS or line.kind in DEPARTURES:
            days[line.op.day][0].append(line)
    counted = defaultdict(dict)          # count op id -> {bucket: quantity}
    for line in lines:
        if line.kind == 'count':
            counted[line.op.id][(line.location, line.lot)] = line.quantity
    for op in sorted(counts, key=_entered if legacy else (lambda op: op.seq)):
        days[op.day][1].append(op)
    balance = defaultdict(lambda: ZERO)
    segments = defaultdict(lambda: [_Segment()])
    resets, shortfall, lows = [], None, {}
    for day in sorted(days):
        for stage, stage_counts in _stages(*days[day], legacy=legacy):
            for line in stage:
                bucket = (line.location, line.lot)
                before = balance[bucket]
                balance[bucket] = before + line.quantity
                if shortfall is None and balance[bucket] < 0:
                    shortfall = Shortfall(line, max(before, ZERO))
                if line.kind in DEPARTURES:
                    lows[line.id] = (balance[bucket], line, max(before, ZERO))
                segments[bucket][-1].point(day, balance[bucket])
            for op in stage_counts:
                found = counted.get(op.id, {})
                here = {bucket for bucket in segments if bucket[0] == op.location} | set(found)
                for bucket in sorted(here, key=str):
                    segment = segments[bucket][-1]
                    resets.append((op, bucket, len(segments[bucket]) - 1, balance[bucket], found.get(bucket, ZERO)))
                    balance[bucket] = found.get(bucket, ZERO)
                    # an old count (no time given, main's close of its day) opens no segment a feeding may follow
                    fresh = _Segment(after=day, opened=None if legacy else _moment(op))
                    fresh.point(day, balance[bucket])
                    segments[bucket].append(fresh)
                    if not segment.days:
                        segment.point(day, ZERO)
    for chain in segments.values():
        for segment in chain:
            segment.close()
    return dict(segments), resets, shortfall, lows


def made_short(lines, counts, before_lines, before_counts):
    """The first departure the write leaves below 0 and lower than it was without the write (`before_*`: the lines
    and counts as they were; a departure the write adds was at 0 before), or None: the rule a write keeps
    (inventory/services.py), every departure judged on its own balance, so every point in time after the write
    (H2-7, R3-L1). A shortfall already in the book (a past one, older than the correction window, that no void can
    reach any more) is not the write's, and stops nothing but a write that makes it deeper (M2, REVIEW-1 of
    core-fixes-3: every later write of its item was refused)."""
    after = _physical(lines, counts)[3]
    before = _physical(before_lines, before_counts)[3]
    found = [low for key, low in after.items() if low[0] < min(before.get(key, (ZERO,))[0], ZERO)]
    if not found:
        return None
    _balance, line, available = min(found, key=lambda low: (low[1].op.day, low[1].op.seq, low[1].id))
    return Shortfall(line, available)


def physical(lines, counts=()):
    """The first departure that takes its bucket below 0 in the physical book (the lines alone), or None:
    the rule every write path keeps (inventory/services.py)."""
    return _physical(lines, counts)[2]


def physical_end(lines, counts=(), legacy=False):
    """{bucket: balance} of the physical book after its last day (`legacy`: as it read before 5-G3)."""
    segments = _physical(lines, counts, legacy)[0]
    return {bucket: chain[-1].values[-1] if chain[-1].values else ZERO for bucket, chain in segments.items()}


class NotRead(LookupError):
    """A day asked of a book that was not read so far back: a fault of the caller, never a figure."""


class Folded:
    """The book of one item: what each bucket holds on any day, the feeding drawn and left uncovered, and
    the counts' variances (`legacy`: the whole book as it read before 5-G3, which `check_inventory` compares).

    A book need not be read from its first line (the ten-year speed work): a count sets its location to what was
    counted, so what came before it says nothing of what came after it. `openings` ({location: a count}) are the counts
    the lines of those locations begin at (none before it is among `lines` and `counts`), `arrived` the day each lot
    first arrived, which the lines no longer say, and `since` ({site: day}) the day from which the book is asked: the
    end of the day before it and all that happened from it on. `begins` and `begun` say where the feeding may begin."""

    def __init__(self, lines, counts, feeding, lots, places, legacy=False, openings=None, arrived=None, since=None):
        """`feeding`: [(site, day, (its time, when it was recorded), kilos)] (inventory.read._feeding, `occurred`), or
        {(site, day): kilos} with no time (drawn before the day's counts, as main read every feeding; `legacy` reads
        every feeding so); None: not known yet, `feed` brings it."""
        self.lots, self.places, self.legacy = lots, places, legacy
        self.openings, self.since = openings or {}, since or {}
        self.segments, self._resets, self.shortfall, _lows = _physical(lines, counts, legacy)
        # bucket -> the day each of its segments begins after, the first one at the beginning: they are searched, not walked
        self.starts = {bucket: [segment.after or date.min for segment in chain] for bucket, chain in self.segments.items()}
        self.counts = counts
        self.first_arrival = dict(arrived or {})
        if arrived is None:
            for line in _ordered(lines):
                if line.kind in (*ARRIVALS, 'count'):
                    self.first_arrival.setdefault(line.lot, line.op.day)
        # bucket -> segment index -> ([the days feeding drew from it], [the total drawn by then]): a sum kept, not added up
        # again at every feeding (INV-4: a year of feeding folded in the square of its records)
        self.drawn = defaultdict(lambda: defaultdict(lambda: ([], [])))
        self.orders = {}                  # site -> its buckets that may still give (_order)
        self.draws, self.uncovered, self.variances = [], [], []
        self.lines = lines
        if feeding is not None:
            self.feed(feeding)

    def feed(self, feeding):
        """Draws the whole feeding of the book, in the order it happened (once), and reads the counts' variances."""
        if isinstance(feeding, dict):
            feeding = [(site, day, None, kilos) for (site, day), kilos in feeding.items()]
        if self.legacy:
            feeding = [(site, day, None, kilos) for site, day, _at, kilos in feeding]
        for site, day, at, kilos in sorted(feeding, key=lambda fed: (fed[1], fed[2] is not None, fed[2] or (), str(fed[0]))):
            self._feed(site, day, kilos, at)
        self.variances = [
            Variance(op, bucket, before - self._drawn_in(bucket, index, op.day), counted)
            for op, bucket, index, before, counted in self._resets if self._read(self.places[op.location].site, op.day)]
        if self.since:                    # what came before it was read for its sake only: not whole, so not said
            self.draws = [draw for draw in self.draws if self._read(draw.site, draw.day)]
            self.uncovered = [short for short in self.uncovered if self._read(short[0], short[1])]

    def _read(self, site, day):
        return site not in self.since or day >= self.since[site]

    # ---- where the feeding may begin -------------------------------------------------------------
    def begins(self, site, day):
        """Whether the site's feeding may begin on `day`, what was drawn before it not known: {location: the moment of its
        first count of the day (`_moment`)} of the locations feeding may have drawn from before it, or None: one of them
        was not counted that day. A bucket feeding drew nothing from, whatever was fed, is known without a count: it can
        have given at most its floor on the day before (the floor only rises, and every draw stays within it)."""
        eve = day - timedelta(days=1)
        unknown = set()
        for location, op in self.openings.items():
            if self.places[location].site == site:
                if op.day > day:
                    return None           # its lines begin later
                if op.day == day:
                    unknown.add(location)
        for bucket in self.segments:
            if self.places[bucket[0]].site == site and bucket[0] not in unknown:
                _index, segment = self._segment(bucket, eve, counted=True)
                point = segment.index(eve)
                if point is not None and segment.floor[point] > 0:
                    unknown.add(bucket[0])
        found = {}
        for op in self.counts:
            if op.day == day and op.location in unknown and (
                    op.location not in found or op.seq < found[op.location].seq):
                found[op.location] = op
        return {location: _moment(op) for location, op in found.items()} if len(found) == len(unknown) else None

    def days_to_begin(self, site, asked):
        """The days the site's feeding may begin on (`begins`) for a book asked from `asked` on, the latest first: `asked`
        itself when nothing drawn before it matters, the days with a count, and at last the day of the site's first line,
        when the lines were read from the beginning."""
        if self.begins(site, asked) == {}:
            yield asked
            return
        days = {op.day for op in self.counts if op.day < asked and self.places[op.location].site == site}
        for day in sorted(days, reverse=True):
            if self.begins(site, day) is not None:
                yield day
        if not any(self.places[location].site == site for location in self.openings):
            yield min(chain[0].days[0] for bucket, chain in self.segments.items() if self.places[bucket[0]].site == site)

    def emptied(self):
        """[(location, the day of its last draw)]: the locations feeding emptied before their site's last count and nobody
        counted since. Only the drawing says that they hold nothing, so the site's feeding cannot begin at that count
        (`begins`): it is read from an earlier one, or from the first line, until they are counted at 0. None where another
        location holds the feed and was not counted that day either: counting the empty one would change nothing."""
        found = []
        for site, first in self.since.items():
            here = {bucket[0] for bucket in self.segments if self.places[bucket[0]].site == site}
            days_counted = [op.day for op in self.counts if op.day < first and op.location in here]
            if not days_counted:
                continue
            last, eve = max(days_counted), first - timedelta(days=1)
            left = {location: [bucket for bucket in self.segments if bucket[0] == location]
                    for location in here - {op.location for op in self.counts if op.day >= last}}
            if any(self.balance(bucket, eve) for buckets in left.values() for bucket in buckets):
                continue
            for location, buckets in left.items():
                drawn = [days[-1] for bucket in buckets for days, _totals in self.drawn[bucket].values() if days]
                if drawn and max(drawn) < last and any(
                        segment.values[segment.index(eve)] > 0 for segment in (
                            self._segment(bucket, eve, counted=True)[1] for bucket in buckets) if segment.index(eve) is not None):
                    found.append((location, max(drawn)))
        return found

    def begun(self, site, day, fed):
        """The feedings among `fed` (the site's, of `day` on) the book is drawn from when its feeding begins on `day`
        (`begins`), or None when it may not: one given between two of the day's first counts drew from a location not
        counted yet, unknown, or from one that was. Those before all of them are left out: the counts undo them."""
        opening = self.begins(site, day)
        if opening is None:
            return None
        kept = []
        for each in fed:
            _site, on, at, _kilos = each
            unseen = {location for location, moment in opening.items()
                      if moment is None or at is None or not moment < at} if on == day else ()
            if not unseen:
                kept.append(each)
            elif any(self.places[bucket[0]].site == site and bucket[0] not in unseen and self._gives(bucket, day, at)
                     for bucket in self.segments):
                return None
        return kept

    def _gives(self, bucket, day, at):
        """Whether a feeding of `day` at the moment `at` may draw from the bucket, whatever was drawn before it."""
        _index, segment = self._segment(bucket, day, at=at)
        point = segment.index(day)
        return point is not None and segment.floor[point] > 0

    # ---- the feeding draw ------------------------------------------------------------------------
    def _segment(self, bucket, day, counted=False, at=None):
        """(index, segment) in force on `day`: before its counts, after them (`counted`, the end of the day), or at
        the moment `at` ((its time, when it was recorded): after the counts of its day that came before it, up to the
        first old one, which every feeding of its day comes before, as main read it: R4-M2 of REVIEW-4)."""
        chain = self.segments.get(bucket)
        if not chain:
            return None, None
        starts = self.starts[bucket]
        if counted or at is None:
            index = (bisect_right if counted else bisect_left)(starts, day) - 1
            return index, chain[index]
        before = bisect_left(starts, day) - 1       # the segment in force before the day's counts
        chosen = before
        for index in range(before + 1, len(chain)):
            segment = chain[index]
            if segment.after != day or segment.opened is None or not segment.opened < at:
                break
            chosen = index
        return chosen, chain[chosen]

    def _drawn_in(self, bucket, index, until):
        """What feeding drew from the bucket's segment up to the end of the day `until`."""
        days, totals = self.drawn[bucket][index]
        found = bisect_right(days, until)
        return totals[found - 1] if found else ZERO

    def _order(self, site):
        """The site's buckets that may still give, in the order lots not expired are drawn (sorted once a site)."""
        if site not in self.orders:
            def key(bucket):
                lot = self.lots[bucket[1]]
                return (lot.expiry is None, lot.expiry or date.max, self.first_arrival.get(lot.id, date.max), lot.number,
                        self.places[bucket[0]].code, str(bucket[0]))     # two of one code: one of them is deleted
            self.orders[site] = sorted((bucket for bucket in self.segments if self.places[bucket[0]].site == site), key=key)
        return self.orders[site]

    def _feed(self, site, day, kilos, at=None):
        order = self._order(site)
        expired = 0                       # the first ones: by expiry, none last
        while expired < len(order) and (self.lots[order[expired][1]].expiry or date.max) < day:
            expired += 1
        left, spent = kilos, set()
        for bucket in order[expired:] + order[:expired]:
            if left <= 0:
                break
            index, segment = self._segment(bucket, day, at=at)
            if segment is None:
                continue
            days, totals = self.drawn[bucket][index]
            drawn = totals[-1] if totals else ZERO         # the feeding is folded in its order: no draw is later
            if index == len(self.segments[bucket]) - 1 and segment.floor[-1] <= drawn:
                spent.add(bucket)         # its last segment has nothing left on any later day: never asked again
                continue
            point = segment.index(day)
            if point is None:
                continue
            take = min(segment.floor[point] - drawn, left)
            if take <= 0:
                continue
            days.append(day)
            totals.append(drawn + take)
            lot = self.lots[bucket[1]]
            self.draws.append(Draw(day, site, bucket, take, lot.expiry is not None and lot.expiry < day))
            left -= take
        if spent:
            self.orders[site] = [bucket for bucket in order if bucket not in spent]
        if left > 0:
            self.uncovered.append((site, day, left))

    # ---- reading it ------------------------------------------------------------------------------
    def balance(self, bucket, day):
        """What the bucket holds at the end of `day`, its counts included."""
        site = self.places[bucket[0]].site
        if not self._read(site, day + timedelta(days=1)):
            raise NotRead(f'The book of {self.places[bucket[0]].code} was read from {self.since[site]}, not on {day}.')
        index, segment = self._segment(bucket, day, counted=True)
        if segment is None:
            return ZERO
        point = segment.index(day)
        if point is None:
            return ZERO
        return segment.values[point] - self._drawn_in(bucket, index, day)

    def on_hand(self, day):
        """{bucket: quantity} of every bucket that holds something at the end of `day`."""
        held = {bucket: self.balance(bucket, day) for bucket in self.segments}
        return {bucket: quantity for bucket, quantity in held.items() if quantity}

    def last_movement(self):
        """{bucket: the day of its latest line}."""
        latest = {}
        for line in self.lines:
            bucket = (line.location, line.lot)
            if bucket not in latest or line.op.day > latest[bucket]:
                latest[bucket] = line.op.day
        return latest
