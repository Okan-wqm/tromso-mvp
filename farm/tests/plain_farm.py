"""The farm's books read the plain way: every row there is, from the first day, one day after the other, by the shortest path
from the rules (README: Stock, Feeding, Withdrawals). The oracle of farm/tests/test_random_farms.py: it lives with the tests,
never in the product, asks none of the product's readers, folds, walks or temperature books, and leaves nothing out because it
"cannot matter". Slow, and meant to be.

What is written here is the rule, in the order the rule is done: the figures are decimals of 28 digits, so a product divided
is not a quotient multiplied, and the last digit of a stored or compared figure is part of the answer.

- `Rows`: the stored rows, as stored (one read as the system).
- `Books`: the stock (fish, grams, stays), the feed's split, the measured points, where the fish were (their last meal), and
  the estimate of the growth model with its ration, on every day.
- `Holds` (plain_holds.py): the medicine withdrawals.

What the rows of a random farm never hold is not here, and refused where it is met (`Rows.__init__`): probe days and sensors,
planned harvests and their fasts, temperature profiles without points, a system nested in another."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

from django.db.models import F, Q

from core import sealing
from core.models import PlatformSettings
from farm import models as m

DAY = timedelta(days=1)
ZERO = Decimal(0)
PRODUCTION, CLEANER = 'production', 'cleaner_fish'


def midnight(day, zone):
    return datetime.combine(day, time.min, tzinfo=zone)


@dataclass(frozen=True)
class Operation:
    id: object
    kind: str
    day: object
    order: tuple          # its place in its day
    stocked_on: object    # an opening balance's: the real stocking day
    emptied: bool         # a harvest said to have emptied the unit of the batch
    wasted: bool          # a harvest no one ate: destroyed or ensiled
    lines: tuple


@dataclass(frozen=True)
class Line:
    id: int
    unit: object
    batch: object
    kind: str
    fish: int
    weight: Decimal
    pair: int
    weighed_kg: Decimal
    reason: str


@dataclass(frozen=True)
class Meal:
    """A live feeding record."""
    id: object
    unit: object
    day: object
    kg: Decimal
    meals: int
    time: object
    recorded: object
    target: str
    feed: object


class Rows:
    """The live rows, each table read whole. `without`: the ids of operations left out; `also`: operations that are not
    stored (`Operation`), what a write would leave; `voided`: the ids of voided operations read as if they stood."""

    def __init__(self, without=(), also=(), voided=()):
        with sealing.system('test: the plain reading of every row'):
            self._read(set(without), voided)
        self.operations = sorted([*self.operations, *also], key=lambda op: (op.day, op.order))

    def _read(self, without, voided):
        self.units = {unit.pk: unit for unit in m.Tank._base_manager.select_related('production_department__site', 'system')}
        self.zone = {pk: ZoneInfo(unit.production_department.site.timezone) for pk, unit in self.units.items()}
        self.batches = {batch.pk: batch for batch in m.Batch._base_manager.select_related('species')}
        self.cleaner = {pk for pk, batch in self.batches.items() if batch.species.cleaner_fish_type}
        lines = defaultdict(list)
        for row in m.StockMovement._base_manager.order_by('pk').values_list(
                'operation_id', 'id', 'unit_id', 'batch_id', 'kind', 'count_delta', 'avg_weight_g', 'pair', 'measured_weight_kg',
                'reason'):
            lines[row[0]].append(Line(*row[1:]))
        opening = set(m.OpeningBalance._base_manager.values_list('operation_id', flat=True))
        harvests = {row[0]: row[1:] for row in m.HarvestRecord._base_manager.values_list('operation_id', 'emptied', 'purpose')}
        self.operations = []
        for pk, kind, day, place in m.StockOperation._base_manager.filter(
                Q(is_deleted=False) | Q(pk__in=voided)).values_list('id', 'kind', 'date', 'place'):
            if pk in without:
                continue
            first, (emptied, purpose) = lines[pk][0].id, harvests.get(pk, (False, 'food'))
            self.operations.append(Operation(
                pk, kind, day, (place or first, first), self.batches[lines[pk][0].batch].input_date if pk in opening else None,
                emptied, purpose != 'food', tuple(lines[pk])))
        self.meals = [Meal(*row) for row in m.FeedingRecord._base_manager.filter(is_deleted=False).values_list(
            'id', 'unit_id', 'date', 'amount_kg', 'meals', 'time', 'created_at', 'target', 'feed_id')]
        self.protocols = {each.pk: each for each in m.FeedingProtocol._base_manager.all()}
        self.bands, cells = defaultdict(list), defaultdict(list)
        for cell in m.ProtocolRate._base_manager.order_by('temperature_c'):
            cells[cell.band_id].append((cell.temperature_c, cell.sfr_pct))
        for band in m.ProtocolBand._base_manager.order_by('min_weight_g'):
            self.bands[band.protocol_id].append((band, cells[band.pk]))
        self.given_tables = list(m.ProtocolAssignment._base_manager.filter(is_deleted=False))
        self.profiles, self.points = {each.pk: each for each in m.TemperatureProfile._base_manager.all()}, defaultdict(list)
        for point in m.TemperatureProfilePoint._base_manager.order_by('weight_g'):
            self.points[point.profile_id].append((point.weight_g, point.temperature_c))
        self.given_profiles = list(m.TemperatureProfileAssignment._base_manager.filter(is_deleted=False))
        self.settings = PlatformSettings.get()
        # the water: every sample with a temperature, by the unit or the system its point is of
        self.water, self.samples, self._daily = defaultdict(list), defaultdict(lambda: defaultdict(list)), {}
        places = {point.pk: point for point in m.SamplingPoint._base_manager.all()}
        for point_id, at, value in m.WaterMeasurement._base_manager.filter(
                is_deleted=False, temperature_c__isnull=False).order_by('measured_at').values_list(
                'point_id', 'measured_at', 'temperature_c'):
            point = places[point_id]
            self.water[point.unit_id or point.system_id].append((at, value, point.inactive_since))
            self.samples[point.unit_id or point.system_id][point_id].append((at, value))
        # the systems a unit was in: [(from, None: always; until, None: still; the system, None: in none)], the first one first
        self.within = defaultdict(list)
        for unit, *stay in m.UnitSystemPeriod._base_manager.order_by(F('valid_from').asc(nulls_first=True)).values_list(
                'unit_id', 'valid_from', 'valid_to', 'system_id'):
            self.within[unit].append(tuple(stay))
        for pk, unit in self.units.items():
            assert self.within[pk][-1][1:] == (None, unit.system_id), f'{unit.code}: the system it is in is not its last'
        for model in (m.ProbeDay, m.HandlingPlanItem):
            assert not model._base_manager.exists(), f'{model.__name__}: the plain reading does not know it'
        assert not any(unit.system_id and unit.system.parent_id for unit in self.units.values())

    def system_at(self, unit, moment):
        """The system a unit was in at a moment, or None."""
        return next(system for since, until, system in self.within[unit]
                    if (since is None or since <= moment) and (until is None or moment < until))

    def systems_on(self, unit, day):
        """[the systems a unit was in some of the day, None for in none], the first one first."""
        begins, ends = midnight(day, self.zone[unit]), midnight(day + DAY, self.zone[unit])
        return list(dict.fromkeys(system for since, until, system in self.within[unit]
                                  if (since is None or since < ends) and (until is None or begins < until)))

    def moves(self, unit):
        """[day]: the days a unit was put into another system or taken out of one."""
        return [since.astimezone(self.zone[unit]).date() for since, _until, _system in self.within[unit] if since is not None]

    def daily(self, owner, zone):
        """{day: the lowest of the points' means of that day} of a unit's or a system's own points."""
        if owner not in self._daily:
            means = defaultdict(list)
            for samples in self.samples[owner].values() if owner in self.samples else ():
                days = defaultdict(list)
                for at, value in samples:
                    days[at.astimezone(zone).date()].append(value)
                for day, values in days.items():
                    means[day].append(sum(values, ZERO) / len(values))
            self._daily[owner] = {day: min(values) for day, values in means.items()}
        return self._daily[owner]


@dataclass
class Fish:
    """A batch in a unit: the book, over the stay that is going on."""
    count: int = 0
    grams: Decimal = ZERO
    since: object = None
    measured: object = None          # the day its average was last measured
    as_stocked: bool = False         # ... by its supplier, at the stocking
    came_in: int = 0
    dead: int = 0
    culled: int = 0
    lived: list = field(default_factory=list)          # [(the day, fish in, fish dead, fish taken as samples)] of the stay
    stay: object = None


@dataclass
class Point:
    kind: str                        # start, weighing, close
    day: object
    fish: int
    grams: Decimal
    removed: Decimal                 # grams out since the stay began, the lost among them, and grams in
    lost: Decimal
    added: Decimal


@dataclass(eq=False)
class Stay:
    unit: object
    batch: object
    since: object
    points: list = field(default_factory=list)
    feed: dict = field(default_factory=dict)       # day -> kg
    removed: Decimal = ZERO
    lost: Decimal = ZERO
    added: Decimal = ZERO
    been: dict = field(default_factory=dict)       # where its fish were before: Stay -> the last day


@dataclass
class Guess:
    """The growth model's estimate of a batch in a unit: `grams` as the pages show it, `capped` as a limit reads it, since the
    day the fish were `measured`; the feed that made it, and the days that say how good it is."""
    grams: Decimal
    measured: object
    capped: Decimal = None
    feed: Decimal = ZERO
    expected: Decimal = ZERO         # the growth that feed was to give
    blind: frozenset = frozenset()
    outside: frozenset = frozenset()
    held_back: frozenset = frozenset()

    def __post_init__(self):
        self.capped = self.grams if self.capped is None else self.capped

    def some(self, grams, capped, share):
        return Guess(grams, self.measured, capped, self.feed * share, self.expected * share, self.blind, self.outside,
                     self.held_back)

    def joined(self, other, older=True):
        self.grams, self.capped = self.grams + other.grams, self.capped + other.capped
        self.feed, self.expected = self.feed + other.feed, self.expected + other.expected
        self.blind, self.outside = self.blind | other.blind, self.outside | other.outside
        self.held_back |= other.held_back
        if older and other.measured and (not self.measured or other.measured < self.measured):
            self.measured = other.measured


@dataclass(frozen=True)
class Ration:
    """What fish of a weight are to be fed in a unit on a day. `pct` of their weight, None: no ration; `most`: what feed is
    counted as growth up to where the water is outside the table; `measured`: by the water's own temperature or a profile's,
    not one that stands in for it."""
    fcr: Decimal = None
    uneaten: Decimal = None
    meals: int = None
    pct: Decimal = None
    most: Decimal = None
    measured: bool = False
    modelled: bool = True            # False: cleaner fish at their work, without a table: nothing is missing

    @property
    def limit(self):
        return self.pct if self.pct is not None else self.most if self.most is not None else ZERO


@dataclass
class Figures:
    """A batch in a unit on a day: its estimate before and after the day's feed."""
    fish: int
    book: Fish
    start: tuple
    fed: Decimal = ZERO
    grown_on: Decimal = ZERO         # the feed counted as growth
    share: Fraction = Fraction(0)    # of the day's meals, had
    portions: Decimal = ZERO         # the ration those meals were
    fed_here: Decimal = ZERO
    guess: Guess = None
    begun: Ration = None             # what the day's feed is measured against: at the weight before it
    end: Ration = None

    @property
    def average(self):
        return self.guess.grams / self.fish

    @property
    def capped_average(self):
        return self.guess.capped / self.fish

    @property
    def ration(self):
        return self.guess.grams / 1000 * self.end.pct / 100 if self.end.pct is not None else None

    @property
    def due(self):
        """The day's ration: what its meals so far were of it, and the rest at the weight now."""
        if self.end.pct is None:
            return None
        rest = max(Fraction(0), 1 - self.share)
        return self.portions + self.ration * rest.numerator / rest.denominator

    @property
    def rest(self):
        """What is left of it to give here; less than a gram is nothing."""
        left = self.due - self.fed_here if self.due is not None else ZERO
        return left if left >= Decimal('0.001') else ZERO

    @property
    def factor(self):
        """What the book is multiplied by for a limit; None: no feed counted since the fish were measured."""
        return self.capped_average / (self.book.grams / self.book.count) if self.guess.feed > 0 else None


class Books:
    """Every day of the farm. `now`: the moment it is read at (today's ration is of the water now); `asked`: the days whose
    `figures` are kept, for every unit with fish; `growth`: False for the book alone, without the estimates."""

    def __init__(self, rows, now, asked=(), growth=True):
        self.rows, self.now, self.asked = rows, now, set(asked)
        self.fish, self.guess = {}, {}
        self.days, self.opening, self.closing = [], [], []           # the state at the start and the end of each day kept
        self.came = defaultdict(set)                                  # (unit, day) -> the batches fish came in of
        self.moves = defaultdict(list)                                # day -> [(from, to, batch)]
        self.stays = defaultdict(list)                                # (unit, batch) -> [Stay]
        self.split, self.orphans = {}, []
        self.line_grams, self.figures, self.wrong, self.states = {}, {}, None, []
        self.corrections = defaultdict(list)
        operations, meals = defaultdict(list), defaultdict(list)
        for op in rows.operations:
            operations[op.day].append(op)
        for meal in rows.meals:
            meals[meal.day].append(meal)
        self.growth = growth
        for day in sorted({*operations, *meals, *self.asked}):
            self._day(day, operations.get(day, ()), meals.get(day, ()))

    # ---- a day ----------------------------------------------------------------------------------------------------
    def _day(self, day, operations, meals):
        start = self._state()
        self.left, self.paths = {}, {}
        for op in operations:
            self._operation(op)
        end = self._state()
        self.days.append(day)
        self.opening.append(start)
        self.closing.append(end)
        fed = defaultdict(list)                       # (unit, batch) -> [(meal, kg)]
        fed_fish = {}
        for meal in sorted(meals, key=lambda each: (each.time is None, each.time or time.min, each.recorded)):
            eaters = next((found for state in (start, end) if (found := {
                key: held for key, held in state.items()
                if key[0] == meal.unit and (key[1] in self.rows.cleaner) == (meal.target == CLEANER)})), None)
            if eaters is None:
                self.orphans.append(meal.id)
                continue
            total = sum((grams for _count, grams, _stay in eaters.values()), ZERO)
            self.split[meal.id] = parts = {}
            for key, (count, grams, stay) in eaters.items():
                parts[key[1]] = kilos = meal.kg * grams / total
                stay.feed[day] = stay.feed.get(day, ZERO) + kilos
                fed_fish[key] = count
                fed[key].append((meal, kilos))
        if self.growth:
            self._grow(day, start, end, fed, fed_fish)

    def _state(self):
        return {key: (fish.count, fish.grams, fish.stay) for key, fish in self.fish.items() if fish.count}

    def _operation(self, op):
        weighs = {(line.unit, line.batch) for line in op.lines if line.kind == 'weighing'}
        moving, points = {}, {}
        for line in sorted(op.lines, key=lambda line: (0 if line.fish < 0 else 1 if line.kind == 'weighing' else 2, line.id)):
            key = (line.unit, line.batch)
            fish = self.fish.setdefault(key, Fish())
            if line.fish < 0:
                self._leaves(op, line, key, fish, moving, points, key in weighs)
            elif line.kind == 'weighing':
                if not fish.count:
                    return self._cannot('nothing to weigh', op)
                was = self.guess.get(key)
                fish.grams, fish.measured, fish.as_stocked = fish.count * line.weight, op.day, False
                self.corrections[key].append((op.day, was.grams / fish.count, was.measured, was.feed, was.expected))
                self.guess[key] = Guess(fish.grams, op.day)
                points[key] = 'weighing'
            else:
                self._comes(op, line, key, fish, moving, points)
            if self.wrong:
                return
        for key, kind in points.items():
            fish = self.fish[key]
            if kind != 'close' or not fish.count:
                stay = fish.stay
                stay.points.append(Point(kind, op.day, fish.count, fish.grams, stay.removed, stay.lost, stay.added))
        for line in op.lines:
            fish = self.fish[(line.unit, line.batch)]
            if fish.count and fish.grams <= 0:
                return self._cannot('no biomass', op)
            if fish.count and (op.emptied and line.kind == 'harvest' or op.kind == 'grading' and line.kind == 'transfer_out'
                               and (line.unit, line.batch) not in weighs):
                self._cannot('fish left that the record says are gone', op)
        if self.states is not None:
            self.states.append((op, {key: (fish.count, fish.grams) for key, fish in self.fish.items() if fish.count}))

    def _cannot(self, why, op):
        self.wrong = self.wrong or (why, op)

    def _leaves(self, op, line, key, fish, moving, points, weighed):
        count, before, book = -line.fish, fish.count, fish.grams
        if count > before:
            return self._cannot('short', op)
        guess = self.guess[key]
        if op.kind == 'grading' and line.weight is not None:       # as weighed; the fish not weighed keep their average
            grams = count * line.weight
            fish.grams = book - grams if weighed else book * (before - count) / before
        elif count == before:
            grams = book
        elif line.weight is None:
            grams = book * count / before
            fish.grams = book - grams
        else:
            grams = count * line.weight
            if grams >= book:
                return self._cannot('more than the book', op)
            fish.grams = book - grams
        fish.count -= count
        if not fish.count:
            fish.grams = ZERO
        self.line_grams[line.id] = grams
        stay = fish.stay
        gone = grams if line.weighed_kg is None else line.weighed_kg * 1000
        stay.removed += gone
        if line.kind in ('mortality', 'cull', 'adjustment') or op.wasted:
            stay.lost += gone
        if line.kind == 'mortality':
            fish.dead += count
            fish.lived.append((op.day, 0, count, 0))
        elif line.kind == 'cull':
            fish.culled += count
            fish.lived.append((op.day, 0, 0, count if line.reason == 'sampling' else 0))
        elif line.reason == 'count_correction':
            fish.came_in -= count
            fish.lived.append((op.day, -count, 0, 0))
        elif line.kind == 'harvest':
            points[key] = 'close'
        # the estimate: they leave with its own average, graded fish as weighed
        if line.weight is not None:
            out = capped = count * line.weight
        elif not fish.count:
            out, capped = guess.grams, guess.capped
        else:
            out, capped = guess.grams * count / before, guess.capped * count / before
        paths = self._go(line, key, count, before, out, capped)
        if line.kind == 'transfer_out':
            measured = (op.day, False) if op.kind == 'grading' else (fish.measured, fish.as_stocked)
            been = {*stay.been, (stay, op.day)}
            moving[line.pair] = (key, grams, measured, guess.some(out, capped, Decimal(count) / before), paths, been)
        guess.grams = guess.grams - out if fish.count else ZERO
        guess.capped = guess.capped - capped if fish.count else ZERO

    def _comes(self, op, line, key, fish, moving, points):
        count, here, source = line.fish, fish.count, moving.get(line.pair) if line.kind == 'transfer_in' else None
        if line.kind == 'transfer_in':
            grams = source[1]
        elif line.weight is not None:
            grams = count * line.weight
        elif here:
            grams = fish.grams * count / here
        else:
            return self._cannot('no average', op)
        self.line_grams[line.id] = grams
        self.came[(line.unit, op.day)].add(line.batch)
        if source:
            self.moves[op.day].append((source[0][0], line.unit, line.batch))
        if not here:
            fish.stay = Stay(line.unit, line.batch, op.day)
            self.stays[key].append(fish.stay)
            fish.since, fish.came_in, fish.dead, fish.culled, fish.lived = op.stocked_on or op.day, 0, 0, 0, []
            fish.measured, fish.as_stocked = (op.day, op.stocked_on is None) if line.kind == 'input' else source[2]
            if line.kind == 'input' or op.kind == 'grading':
                points[key] = 'start'
        else:
            fish.stay.added += grams
        fish.count, fish.grams, fish.came_in = here + count, fish.grams + grams, fish.came_in + count
        fish.lived.append((op.day, count, 0, 0))
        if source:
            for place, last in source[5]:
                fish.stay.been.setdefault((place, last), op.day)
            self._arrive(key, source[4])
        if source and op.kind != 'grading':
            guess = source[3]
        elif line.kind in ('input', 'transfer_in'):
            guess = Guess(grams, op.day)
        else:
            mine = self.guess[key]
            guess = mine.some(mine.grams * count / here, mine.capped * count / here, ZERO)
        if here:
            self.guess[key].joined(guess)
        else:
            self.guess[key] = guess

    # ---- whose a day's feed was, when fish left the unit that day ------------------------------------------------------
    # paths: (unit, batch) -> {the other units its fish were in that day: how many of them}, a move taking of each alike.
    def _go(self, line, key, count, before, grams, capped):
        leaves = line.kind in ('transfer_out', 'harvest', 'delivery')
        groups = self.paths.get(key, {})
        if not groups and not leaves:
            return None
        elsewhere = sum((fish for path, fish in groups.items() if path), ZERO)
        groups = {**groups, frozenset(): before - elsewhere}
        going = {path: fish * count / before for path, fish in groups.items()}
        self.paths[key] = {path: fish - going[path] for path, fish in groups.items()} if before > count else {}
        if not leaves:
            return None
        weight = self.left.setdefault(key, [ZERO, ZERO, ZERO, ZERO])          # fish, grams, capped, of them off the farm
        for index, value in enumerate((count, grams, capped)):
            weight[index] += value
        going = {path | {key[0]}: fish for path, fish in going.items()}
        if line.kind != 'transfer_out':
            for path, fish in going.items():
                for unit in path:
                    self.left.setdefault((unit, key[1]), [ZERO, ZERO, ZERO, ZERO])[3] += fish
        return going

    def _arrive(self, key, going):
        groups = self.paths.setdefault(key, {})
        for path, fish in going.items():
            path -= {key[0]}
            groups[path] = groups.get(path, ZERO) + fish

    def _grow(self, day, start, end, fed, fed_fish):
        """The day's feed made growth. The feed of a unit is first its own fish's, up to their ration, then of those that
        left it that day, as far as they have not had theirs where they are now, and what is above everybody's is shared by
        number. A batch that left a unit whole took its feed with it, and is settled first."""
        cleaner = self.rows.cleaner
        self.hungry = {key: Decimal(count) for key, (count, _grams, _stay) in end.items()}
        ate_here = {key: list(parts) for key, parts in fed.items() if key in end}
        self.had = defaultdict(Fraction)                  # the share of the day had where the fish were before
        self.elsewhere = defaultdict(list)
        before = {key: (self.guess[key].grams / count, self.guess[key].capped / count) for key, (count, *_rest) in end.items()}
        rations = {}

        def ration(key, weight):
            if (key, weight) not in rations:
                beside = {batch for unit, batch in end if unit == key[0]} or {batch for unit, batch in fed if unit == key[0]}
                rations[(key, weight)] = self._ration(key, day, weight, any(batch not in cleaner for batch in beside))
            return rations[(key, weight)]

        def order(keys):
            return sorted(keys, key=lambda key: (str(key[0]), str(key[1])))

        def still_eating(eaters, gone=ZERO, always=False):
            found = {key: min(fish, self.hungry[key]) for key, fish in eaters.items()}
            return dict(eaters) if always and not gone and not any(found.values()) else found

        def carried(key, parts, eaters, gone):
            """`parts`, eaten in the unit of `key` by fish now elsewhere (`eaters`) and by those that left the farm."""
            fish, grams, capped, _off = self.left[key]
            weight, held = grams / fish, capped / fish
            number, total = sum(eaters.values(), ZERO) + gone, sum((kilos for _meal, kilos in parts), ZERO)
            there = ration(key, weight)
            full = weight * number / 1000 * there.limit / 100 if there.fcr is not None else ZERO
            for to, count in eaters.items():
                if not count or not total:
                    continue
                share = count / number
                theirs = Guess(weight * count, None, held * count)
                figures = self._eat(theirs, count, [(meal, kilos * share) for meal, kilos in parts], day,
                                    lambda each: ration(key, each), Fraction(0 if self.hungry[to] else 1))
                mine = self.guess[to]
                mine.joined(Guess(theirs.grams - weight * count, None, theirs.capped - held * count, theirs.feed, theirs.expected,
                                  theirs.blind, theirs.outside, theirs.held_back), older=False)
                now = ration(to, weight)
                whole = full * share or (weight * count / 1000 * now.limit / 100 if now.fcr is not None else ZERO)
                had = min(Decimal(1), total * share / whole) if whole else ZERO
                self.hungry[to] = max(ZERO, self.hungry[to] - count * had)
                self.elsewhere[to].append((key[0], figures))
                self.had[to] = min(Fraction(1), self.had[to] + Fraction(count * had) / end[to][0])

        left = {key: ({to: fish for to in end if to[1] == key[1] and to[0] != key[0] and (fish := sum(
            (count for path, count in self.paths.get(to, {}).items() if key[0] in path), ZERO)) > 0}, self.left[key][3])
            for key in self.left}
        if any(fish for fish, *_rest in self.left.values()):
            for key in order(key for key in fed if key not in end):
                now, gone = left.get(key, ({}, ZERO))
                if now or gone > 0:
                    carried(key, fed[key], still_eating(now, gone, always=True), gone)
            own_first = {}
            had = {}
            for key in order(ate_here):
                had[key], count = self.had[key], end[key][0]
                grams = self.guess[key].grams
                own_first[key] = taken = self._within(grams / count, count, ate_here[key], lambda each, key=key: ration(key, each),
                                                      had[key])
                there = ration(key, grams / count)
                full = grams / count * count / 1000 * there.limit / 100 if there.fcr is not None else ZERO
                if taken is not None and full:
                    self.hungry[key] = max(ZERO, self.hungry[key] - count * sum(taken, ZERO) / full)
            for key in order(ate_here):
                now, gone = left.get(key, ({}, ZERO))
                if not now and not gone > 0:
                    continue
                count, taken, parts = end[key][0], own_first[key], ate_here[key]
                eaters = dict(now) if taken is None else still_eating(now)
                number = sum(eaters.values(), ZERO) + gone
                if not number:
                    continue
                if taken is None:                                          # no ration to go by: by number
                    own = [(meal, kilos * count / (count + number)) for meal, kilos in parts]
                else:
                    over = [(meal, kilos - mine) for (meal, kilos), mine in zip(parts, taken)]
                    fish, grams, _capped, _off = self.left[key]
                    theirs = self._within(grams / fish, number, over, lambda each, key=key: ration(key, each)) or [ZERO] * len(over)
                    own = [(meal, mine + (rest - other) * count / (count + number))
                           for (meal, rest), mine, other in zip(over, taken, theirs)]
                carried(key, [(meal, kilos - mine) for (meal, kilos), (_meal, mine) in zip(parts, own) if kilos > mine], eaters, gone)
                ate_here[key] = own
        else:
            had = {}
        for key, (count, _grams, _stay) in end.items():
            if key not in ate_here and day not in self.asked:
                continue
            figures = self._eat(self.guess[key], count, ate_here.get(key, ()), day, lambda each, key=key: ration(key, each),
                                had.get(key, self.had[key]))
            figures.fed_here, figures.book = figures.fed, Fish(**vars(self.fish[key]))
            figures.fish = count
            figures.given_to = fed_fish.get(key, (start if any(unit == key[0] and (batch in cleaner) == (key[1] in cleaner)
                                                               for unit, batch in start) else end).get(key, (0,))[0])
            if self.elsewhere[key]:
                figures.start, figures.begun = before[key], ration(key, before[key][0])
                figures.share = min(Fraction(1), figures.share + self.had[key] - had.get(key, self.had[key]))
                for _unit, there in self.elsewhere[key]:
                    figures.fed += there.fed
                    figures.grown_on += there.grown_on
            if day in self.asked:
                mine = figures.guess
                figures.guess = mine.some(mine.grams, mine.capped, 1)
                self.figures[(key[0], day, key[1])] = figures

    def _within(self, weight, count, parts, ration, had=Fraction(0)):
        """Of each meal, what `count` fish of `weight` eat of it up to their day's ration; None: no FCR to grow by."""
        grams, found, share, portions, taken = weight * count, [], had, ZERO, ZERO
        for meal, kilos in parts:
            rule = ration(grams / count)
            if rule.fcr is None:
                return None
            whole = grams / 1000 * rule.limit / 100
            rest = max(Fraction(0), 1 - share)
            eaten = min(kilos, max(ZERO, portions + whole * rest.numerator / rest.denominator - taken))
            part = min(Fraction(meal.meals or 1, rule.meals), rest)
            share, portions, taken = share + part, portions + whole * part.numerator / part.denominator, taken + eaten
            grams += self._growth(eaten * 1000, rule)
            found.append(eaten)
        return found

    @staticmethod
    def _growth(feed, rule):
        return feed * (100 - rule.uneaten) / 100 / rule.fcr

    def _eat(self, guess, count, parts, day, ration, had):
        """The meals `parts` given to `count` fish, one after the other, each at the weight they have by then."""
        figures = Figures(count, None, (guess.grams / count, guess.capped / count), share=had, guess=guess,
                          begun=ration(guess.grams / count))
        tallies = {'shown': [had, ZERO, ZERO], 'limit': [had, ZERO, ZERO]}     # the day's share, its ration, the feed counted

        def counted(tally, kilos, meals, limit, grams, rule):
            if limit is None:                              # nothing holds it back
                tallies[tally][2] += kilos
                return kilos
            share, portions, taken = tallies[tally]
            whole, rest = grams / 1000 * limit / 100, max(Fraction(0), 1 - share)
            eaten = min(kilos, max(ZERO, portions + whole * rest.numerator / rest.denominator - taken))
            part = min(Fraction(meals, rule.meals), rest)
            tallies[tally] = [share + part, portions + whole * part.numerator / part.denominator, taken + eaten]
            return eaten

        for meal, kilos in parts:
            rule, meals = ration(guess.grams / count), meal.meals or 1
            figures.fed += kilos
            if rule.fcr is None:
                if rule.modelled:
                    guess.blind |= {day}
                continue
            outside = rule.measured and rule.pct is None and rule.most is not None
            holds = rule.measured and (rule.pct is not None or rule.most is not None)
            eaten = counted('shown', kilos, meals, rule.limit if holds else None, guess.grams, rule)
            if outside:
                guess.outside |= {day}
            strict = rule if guess.capped == guess.grams else ration(guess.capped / count)
            if strict.fcr is not None:
                least = counted('limit', kilos, meals, strict.limit, guess.capped, strict)
                guess.capped += self._growth(least * 1000, strict)
                if least < eaten and not rule.measured:
                    guess.held_back |= {day}
            if rule.pct is not None:
                part = min(Fraction(meals, rule.meals), max(Fraction(0), 1 - figures.share))
                figures.portions += guess.grams / 1000 * rule.pct / 100 * part.numerator / part.denominator
                figures.share += part
            figures.grown_on += eaten
            guess.grams += self._growth(eaten * 1000, rule)
            guess.feed += kilos
            guess.expected += self._growth(kilos, rule)
        figures.end = ration(guess.grams / count)
        return figures

    # ---- the ration of a day ------------------------------------------------------------------------------------------
    def _in_force(self, table, key, day, species_of):
        """The row for this batch in this unit, else the unit's when it is for its species, else the whole batch's."""
        def row(unit, batch):
            return next((each for each in table if each.unit_id == unit and each.batch_id == batch and each.valid_from <= day
                         and (each.valid_until is None or day <= each.valid_until)), None)
        whole = row(key[0], None)
        if whole is not None and species_of(whole) != self.rows.batches[key[1]].species_id:
            whole = None
        return row(*key) or whole or row(None, key[1])

    def _ration(self, key, day, weight, beside):
        rows = self.rows
        given = self._in_force(rows.given_tables, key, day, lambda row: rows.protocols[row.protocol_id].species_id)
        if given is None:
            return Ration(modelled=not (key[1] in rows.cleaner and beside))
        protocol, bands = rows.protocols[given.protocol_id], rows.bands[given.protocol_id]
        mine = next((index for index, (band, _cells) in enumerate(bands)
                     if band.min_weight_g <= weight and (band.max_weight_g is None or weight < band.max_weight_g)), None)
        if mine is None:
            return Ration()

        def by_weight(rule, value):
            """A band's value sits at its middle (its lower weight when it has no upper one); between two of them, on the
            line that joins them."""
            if rule == 'step':
                return value(mine)
            at = [band.min_weight_g if band.max_weight_g is None else (band.min_weight_g + band.max_weight_g) / 2
                  for band, _cells in bands]
            above = next((index for index, each in enumerate(at) if weight <= each), None)
            if above is None or above == 0 or at[above] == weight:
                return value(len(at) - 1 if above is None else above)
            low, high = value(above - 1), value(above)
            return low + (high - low) * (weight - at[above - 1]) / (at[above] - at[above - 1])

        def fed(degrees):
            def of_band(index):
                cells = bands[index][1]
                for (cold, low), (warm, high) in zip(cells, cells[1:]):
                    if cold <= degrees <= warm:
                        return low if degrees == cold else high if degrees == warm else (
                            low + (high - low) * ((degrees - cold) / (warm - cold)))
            return by_weight(protocol.sfr_between, of_band)

        def own(name):
            return lambda index: next((value for value in (getattr(bands[index][0], name), getattr(protocol, name))
                                       if value is not None), ZERO)
        degrees, measured = self._degrees(key, day, weight)
        columns = [cell[0] for cell in bands[mine][1]]
        inside = columns[0] <= degrees <= columns[-1]
        return Ration(by_weight(protocol.fcr_between, own('expected_fcr')), by_weight(protocol.uneaten_between, own('uneaten_pct')),
                      bands[mine][0].meals_per_day, fed(degrees) if inside else None,
                      None if inside else fed(columns[0] if degrees < columns[0] else columns[-1]), measured)

    def _degrees(self, key, day, weight):
        """(the temperature a ration is read at, whether it is the water's or a profile's)."""
        rows, unit, zone = self.rows, self.rows.units[key[0]], self.rows.zone[key[0]]
        today = self.now.astimezone(zone).date()
        moment = self.now if day >= today else (midnight(day + DAY, zone).astimezone(UTC) - timedelta(microseconds=1))
        # a day gone by reads the system of then, and a point made inactive since (`gone`) as it stood
        places = [[(at, value) for at, value, gone in rows.water.get(owner, ()) if at <= moment and (gone is None or moment < gone)][-1:]
                  for owner in (unit.pk, rows.system_at(unit.pk, moment))]
        fresh = [found for place in places for found in place if moment - found[0] <= timedelta(hours=24)]
        found = fresh[0] if fresh else max((each for place in places for each in place), default=None, key=lambda each: each[0])
        if found is not None and moment - found[0] <= timedelta(hours=rows.settings.ration_temperature_max_age_hours):
            return found[1], True
        given = self._in_force(rows.given_profiles, key, day, lambda row: rows.profiles[row.profile_id].species_id)
        if given is not None:
            points, step = rows.points[given.profile_id], rows.profiles[given.profile_id].temperature_between == 'step'
            above = next((index for index, (at, _value) in enumerate(points) if weight <= at), None)
            if above is None or above == 0 or points[above][0] == weight:
                return points[-1 if above is None else above][1], True
            (low, cold), (high, warm) = points[above - 1], points[above]
            return (cold if step else cold + (warm - cold) * (weight - low) / (high - low)), True
        if found is not None:
            return found[1], True
        optimum = rows.batches[key[1]].species.optimum_temperature_c
        return optimum if optimum is not None else rows.settings.ration_default_temperature_c, False

    # ---- reading it -----------------------------------------------------------------------------------------------------
    def at_end(self, day):
        """{(unit, batch): (fish, grams, its stay)} at the end of `day`."""
        index = bisect_right(self.days, day)
        return self.closing[index - 1] if index else {}

    def last_meal(self, unit, batches, day, target=PRODUCTION):
        """(the moment, the record's id) the fish of these batches in `unit` at the end of `day` last ate: there since they
        came, and before that where they were, up to the day they left it. None: never."""
        places = []
        for key, (_fish, _grams, stay) in self.at_end(day).items():
            if key[0] == unit and key[1] in batches:
                places.append((unit, stay.since, day))
                places += [(place.unit, place.since, last) for (place, last), came in stay.been.items() if came <= day]
        found = []
        for meal in self.rows.meals:
            if meal.target == target and any(where == meal.unit and first <= meal.day <= last for where, first, last in places):
                zone = self.rows.zone[meal.unit]
                moment = (midnight(meal.day + DAY, zone) if meal.time is None else
                          max(datetime.combine(meal.day, meal.time, tzinfo=zone).replace(fold=fold).astimezone(UTC) for fold in (0, 1)))
                found.append((moment.astimezone(UTC), meal.recorded, meal.id))
        return (max(found)[0], max(found)[2]) if found else None


def survival(lived):
    """% of the fish that came in that did not die, of [(the day, fish in, dead, taken as samples)]: fish taken on a day are left out
    of it from the next one on, themselves and their part of the deaths up to then, as if they had come and gone beside it."""
    came = dead = Fraction(0)
    for day in sorted({day for day, *_rest in lived}):
        here = [sum(each) for each in zip(*(rest for on, *rest in lived if on == day))]
        came, dead = came + here[0], dead + here[1]
        if here[2] and (here[2] < came - dead or here[2] == came - dead and not dead):
            left = 1 - here[2] / (came - dead)
            came, dead = came * left, dead * left
    share = 100 * (1 - dead / came) if came else Fraction(100)
    return Decimal(share.numerator) / share.denominator


def conversion(stay):
    """(the feed, the growth, the growth less the fish lost) of a stay from its first measured point to its last, in kg; None
    without two. The feed of the first day counts and that of the last does not (the fish are weighed before they are fed),
    but for a harvest that emptied the unit, which came after the meal."""
    ends = [index for index, point in enumerate(stay.points) if index and point.kind != 'start']
    if not ends:
        return None
    first, last = stay.points[0], stay.points[ends[-1]]
    feed = sum((kilos for day, kilos in stay.feed.items()
                if first.day <= day and (day < last.day or last.kind == 'close' and day == last.day)), ZERO)
    gain = last.grams - first.grams + (last.removed - first.removed) - (last.added - first.added)
    return feed, gain / 1000, (gain - (last.lost - first.lost)) / 1000
