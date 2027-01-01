"""Which fish ate a day's feed, when fish left the unit that day (FED-2, FED-6, 11-G7). A stock operation has a date and no
time, a feeding may say no time either, so the ledger does not know whether a meal came before a move or after it. ONE rule
answers it for every page, kept by the projection's walk (farm/feeding/projection.py, `Projector.end_day`):

    The feed recorded in a unit on a day counts first for the batch's fish that are there at the end of the day, up to
    their day's ration (at a stand-in temperature too). What is above it was eaten by the fish that left the unit that day
    (moved, graded out, harvested, delivered), up to their own ration and only as far as they have not had it where they
    are now; it goes with them: its kilos, its share of the day, its growth and its marks. Only feed above everybody's
    ration is over the ration, shared by number among those who ate. A unit the batch left entirely is settled first.
    Without a ration to go by, the feed is shared by number.

- So a batch fed its ration and then moved is offered nothing more where it is now, and has grown by what it ate; and one
  moved in the morning and fed afterwards, in both units, has eaten its ration and no more. Before, all of a day's meals went
  to the fish left at its end: the moved fish were offered a second ration, and those left behind ate the feed of all.
- Dead, culled and recounted fish count as gone before the meals; a weighing as made before them (as the FCR windows of
  farm/feeding/read.py count it).
- The known limit: when only some of the day's meals were given and only some of the fish moved after them, the feed given
  still counts for the fish that stayed first (they are then shown to have more of their ration, the moved fish less).
- Feed eaten in a tank of confidential work is carried as any: the weight is the stock's, the same whoever looks; its kilos
  are not said to a person who may not read the feeding (farm.feeding.read.project).
- The book is not touched: a feeding's split among batches, FCR, the feed rate and the reports' feed are farm/feeding/fold.py's.

This module keeps where the fish of the day's lines went; it knows nothing of rations. Pure: no database."""
from dataclasses import dataclass, field
from decimal import Decimal

from farm.models.stock import MovementKind

ZERO = Decimal(0)
HERE = frozenset()                 # the path of fish that were in no other unit that day
GONE = (MovementKind.HARVEST, MovementKind.DELIVERY)        # fish that left the farm, fed before they did
LEAVES = (MovementKind.TRANSFER_OUT, *GONE)


@dataclass
class Left:
    """The fish of a batch that were in a unit during the day and are not at its end: `now`, {(unit, batch) they are in:
    their number}; `gone`, those that left the farm; `weight_g` and `capped_g`, their average when they left it, at the pages'
    estimate and at the threshold's."""
    now: dict = field(default_factory=dict)
    gone: Decimal = ZERO
    weight_g: Decimal = None
    capped_g: Decimal = None

    def __bool__(self):
        return bool(self.now) or self.gone > 0


class Moves:
    """The day's moves as the stock lines are folded (`line`, after each; `end_op`, after each operation): of every batch
    in a unit, how many of its fish came through which other units that day. A move takes fish of every such group by its
    share (nobody knows which), so the numbers are Decimals. Only the day being folded is kept."""

    def __init__(self):
        self.on = None
        self.paths = {}            # (unit, batch) -> {frozenset of the other units they were in that day: fish}
        self.gone = {}             # (unit, batch) -> the fish that were in the unit that day and left the farm
        self.weights = {}          # (unit, batch) -> [fish, grams, grams at the threshold's estimate] that left it
        self.moving = {}           # (operation id, pair) -> (batch id, the groups on their way)

    def line(self, line, count, grams=ZERO, capped=ZERO):
        """A stock line just folded: `count`, the batch's fish in the unit after it; `grams` and `capped`, what the fish
        that left with it weighed together, at the two estimates."""
        if line.op.date != self.on:
            self.on, self.paths, self.gone, self.weights = line.op.date, {}, {}, {}
        key, delta = (line.unit_id, line.batch_id), line.count_delta
        if delta < 0:
            groups = self.paths.get(key, {})
            leaves = line.kind in LEAVES
            if not groups and not leaves:
                return                                              # dead, culled, recounted: before the meals
            before = count - delta
            groups = {**groups, HERE: before - sum((fish for path, fish in groups.items() if path), ZERO)}
            leaving = {path: fish * -delta / before for path, fish in groups.items()}
            self.paths[key] = {path: fish - leaving[path] for path, fish in groups.items()} if count else {}
            if not leaves:
                return
            weighed = self.weights.setdefault(key, [ZERO, ZERO, ZERO])
            for index, value in enumerate((-delta, grams, capped)):
                weighed[index] += value
            leaving = {path | {line.unit_id}: fish for path, fish in leaving.items()}
            if line.kind == MovementKind.TRANSFER_OUT:
                self.moving[(line.op.id, line.pair)] = (line.batch_id, leaving)
            else:
                self._gone(line.batch_id, leaving)
        elif line.kind == MovementKind.TRANSFER_IN:
            groups = self.paths.setdefault(key, {})
            _batch, arriving = self.moving.pop((line.op.id, line.pair))
            for path, fish in arriving.items():
                path -= {line.unit_id}                              # there and back: they are here now
                groups[path] = groups.get(path, ZERO) + fish

    def _gone(self, batch_id, groups):
        for path, fish in groups.items():
            for unit_id in path:
                self.gone[(unit_id, batch_id)] = self.gone.get((unit_id, batch_id), ZERO) + fish

    def end_op(self, op):
        """Fish whose arrival is not among the lines read (it is hidden from the person looking) left what is read."""
        for key in [key for key in self.moving if key[0] == op.id]:
            self._gone(*self.moving.pop(key))

    def left(self, unit_id, batch_id, day):
        """The Left of a batch in a unit on `day`, the last one folded; an empty one when none of its fish left it then."""
        if day != self.on or (unit_id, batch_id) not in self.weights:
            return Left()
        now = {}
        for key, groups in self.paths.items():
            if key[1] == batch_id and key[0] != unit_id:
                fish = sum((fish for path, fish in groups.items() if unit_id in path), ZERO)
                if fish > 0:
                    now[key] = fish
        fish, grams, capped = self.weights[(unit_id, batch_id)]
        return Left(now, self.gone.get((unit_id, batch_id), ZERO), grams / fish, capped / fish)
