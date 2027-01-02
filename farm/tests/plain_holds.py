"""The medicine withdrawals read the plain way (plain_farm.py says why): every course ever given, with every fish that was
ever on the farm, day by day from the course's first day until its last lot has left or its withdrawal ends. No course is
left out because it is old, no batch because it "cannot have met" the held fish, no sample because it is long ago."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from functools import cached_property

from core import sealing
from farm import models as m

DAY = timedelta(days=1)
ZERO = Decimal(0)


class Courses:
    """The live treatments, the medicines' rows and the live floors, each table read whole."""

    def __init__(self):
        with sealing.system('test: the plain reading of every row'):
            units = defaultdict(dict)                          # treatment -> {unit: its first day there}
            begun = dict(m.Treatment._base_manager.values_list('pk', 'start_date'))
            # a unit deleted since is as if the course had never been given there: what the program does (its deletion waits for
            # the fish held today, `held_reached`; what was over by then is forgotten with it, and a rule made longer finds it no more)
            gone = set(m.Tank._base_manager.filter(is_deleted=True).values_list('pk', flat=True))
            for treatment, unit in m.Treatment.units.through._base_manager.values_list('treatment_id', 'tank_id'):
                if unit not in gone:
                    units[treatment][unit] = begun[treatment]
            # a move of its fish in the middle of it: said to go on where they came to, given there from that day; said to stop, it
            # was given for so many days to them
            self.stopped = defaultdict(list)
            for move in m.TreatmentMove._base_manager.select_related('operation', 'treatment'):
                day, course = move.operation.date, move.treatment
                if move.operation.is_deleted or not course.start_date <= day < course.end_date:
                    continue
                if not move.goes_on:
                    self.stopped[course.pk].append((day - course.start_date).days + 1)
                elif move.unit_id not in gone:
                    units[course.pk][move.unit_id] = min(day, units[course.pk].get(move.unit_id, day))
            self.treatments = [(each, units[each.pk]) for each in m.Treatment._base_manager.filter(is_deleted=False)
                               if each.medicine_id or each.before_batch_id]
            self.rows = defaultdict(dict)                      # medicine -> {species or None: its row}
            for row in m.MedicineWithdrawal._base_manager.all():
                self.rows[row.medicine_id][row.species_id] = row
            self.floors = defaultdict(list)                    # (treatment, batch) -> [the day, None: until lifted]
            for floor in m.WithdrawalFloor._base_manager.filter(lifted_at__isnull=True):
                self.floors[(floor.treatment_id, floor.batch_id)].append(floor.not_before)
            self.medicated = set(m.Feed._base_manager.filter(feed_type='medicated').values_list('pk', flat=True))
        assert not m.ClosingBaseline._base_manager.exists(), 'a catch-up of probe days: the plain reading does not know it'


@dataclass(frozen=True)
class Cause:
    """The withdrawal of one batch from one course, or from one medicated feeding no course covers. `until`: the first day
    its fish may be food, None: unknown; `ends`: the first day it holds nobody, None: no such day is known."""
    source: str                      # 'treatment:<id>', 'feeding:<id>'
    batch: object
    start: object
    until: object
    ends: object
    about: bool                      # worked out with days to come
    left: Decimal                    # the degree-days still to come, where they decide
    days_end: object                 # the end the days give, when a floor holds a later one
    units: frozenset                 # where it was given
    reached: dict = field(compare=False, hash=False, default_factory=dict)          # {day: units its fish met it in}

    def holds(self, first, last=None):
        return (last or first) >= self.start and (self.ends is None or first < self.ends)


@dataclass(frozen=True)
class Lot:
    """The fish of a batch in a unit a withdrawal holds, from the day they were held there to the day the last left (None:
    they are there). `shared`: for having been beside held fish, not for having met the course (nor come from who had)."""
    cause: Cause
    unit: object
    batch: object
    since: object
    left: object
    shared: bool

    @property
    def own(self):
        return not self.shared and self.batch == self.cause.batch

    @property
    def rank(self):
        """The latest end first, an unknown one before any; of two alike the exposed fish's own."""
        return self.cause.until is None, self.cause.until or self.cause.start, self.own, not self.shared

    def there(self, day):
        return self.since <= day and (self.left is None or day <= self.left)

    def on(self, day):
        return self.there(day) and self.cause.holds(day)


def later(first, second):
    """Whether an end is after another (None: unknown, after every day)."""
    return second is not None and (first is None or first > second)


class Holds:
    """Every withdrawal there ever was, read on `today`. `books`: the farm's `Books`; `now`: the moment."""

    def __init__(self, books, courses, today):
        self.books, self.rows, self.courses, self.today = books, books.rows, courses, today
        self._means, self._caps, self._during = {}, {}, {}
        self.causes = [*self._of_courses(), *self._of_feedings()]
        self.lots = [lot for cause in self.causes for lot in self._spread(cause)]

    # ---- where the fish were -------------------------------------------------------------------------------------------
    def _fish(self, unit, batch, day):
        return self.books.at_end(day).get((unit, batch), (0,))[0]

    def during(self, day):
        """{unit: the batches with fish in it at any moment of the day}."""
        if day not in self._during:
            found = defaultdict(set)
            for unit, batch in self.books.at_end(day - DAY):
                found[unit].add(batch)
            for (unit, came), batches in self.books.came.items():
                if came == day:
                    found[unit] |= set(batches)
            self._during[day] = found
        return self._during[day]

    def met(self, unit, batch, day):
        """Whether fish of the batch were in the unit at any moment of the day."""
        return batch in self.during(day).get(unit, ())

    def _units_of(self, batch, day):
        """The units a batch was in at the start or the end of a day."""
        return {unit for state in (self.books.at_end(day - DAY), self.books.at_end(day)) for unit, other in state if other == batch}

    @cached_property
    def came(self):
        """{batch: the day it came}."""
        found = {}
        for (_unit, day), batches in self.books.came.items():
            for batch in batches:
                found[batch] = min(day, found.get(batch, day))
        return found

    def there(self, units):
        """The day it is where a course was given, when that is ahead of the reader's."""
        return max([self.today, *(self.books.now.astimezone(self.rows.zone[unit]).date() for unit in units)])

    # ---- the water of a batch --------------------------------------------------------------------------------------------
    def _read(self, unit, day, began=False):
        """(the lowest daily mean of the unit's own points, with none that day of the system's it was in: of a day it was moved
        the lower of the two; None: not measured; whether a part of the day it was where nothing was measured). `began`: of the
        system it was in as the day began alone."""
        if day > self.today:
            return None, False
        if (unit, day, began) not in self._means:
            rows, zone = self.rows, self.rows.zone[unit]
            found = [rows.daily(unit, zone).get(day)]
            if found == [None]:
                systems = rows.systems_on(unit, day)
                found = [None if system is None else rows.daily(system, zone).get(day) for system in (systems[:1] if began else systems)]
            measured = [value for value in found if value is not None]
            self._means[(unit, day, began)] = min(measured, default=None), 0 < len(measured) < len(found)
        return self._means[(unit, day, began)]

    def _measured(self, unit, day):
        return self._read(unit, day)[0]

    def _water(self, batch, day):
        return min((value for unit in self._units_of(batch, day) if (value := self._measured(unit, day)) is not None), default=None)

    def _cap(self, whose, value, day, floor, moves=(), began=None):
        """The coldest of the days measured in the week before the days without a measurement `day` is one of, and of the
        first day measured after them, in the same water: they end at the next of `moves` (the days of a move to another system),
        of which only what was measured as the day `began` is of theirs. Without `began` nothing after them counts."""
        if (whose, day, floor) not in self._caps:
            first, last, moved = day, day, min((each for each in moves if each > day), default=None)
            while first - DAY >= floor and value(first - DAY) is None:
                first -= DAY
            while last < self.today and last + DAY != moved and value(last + DAY) is None:
                last += DAY
            week = self.rows.settings.assumption_cap_days
            around = [value(first - back * DAY) for back in range(1, week + 1) if first - back * DAY >= floor]
            if last < self.today and began is not None:
                around.append(began(last + DAY) if last + DAY == moved else value(last + DAY))
            self._caps[(whose, day, floor)] = min((found for found in around if found is not None), default=None)
        return self._caps[(whose, day, floor)]

    def _cap_of_batch(self, batch, day, floor):
        """Of the batch: in all the units it was in, and the days one of them was moved while it was there."""
        ever = {unit for (unit, _day), batches in self.books.came.items() if batch in batches}
        return self._cap(batch, lambda each: self._water(batch, each), day, floor,
                         {each for unit in ever for each in self.rows.moves(unit) if unit in self._units_of(batch, each)},
                         lambda each: min((value for unit in self._units_of(batch, each)
                                           if (value := self._read(unit, each, began=True)[0]) is not None), default=None))

    def _caps_of_unit(self, unit, day, floor):
        """Of a unit's own water, and, once it was moved, of the system it is in, measured before the unit came there too."""
        zone, moves = self.rows.zone[unit], self.rows.moves(unit)
        yield self._cap(unit, lambda each: self._measured(unit, each), day, floor, moves, lambda each: self._read(unit, each, began=True)[0])
        if any(each <= day for each in moves):
            for system in self.rows.systems_on(unit, day):
                if system is not None:
                    yield self._cap(system, lambda each, system=system: self.rows.daily(system, zone).get(each), day, floor)

    def _unmeasured(self, batch, day, floor, units, beside=None):
        """What a day counts for in units nothing was measured in: the species' assumed temperature, never above what was
        measured around the gap: of the batch, and of each of the units; 0 °C without an assumed one."""
        assumed = self.rows.batches[batch].species.withdrawal_temperature_c
        if assumed is None:
            return ZERO
        caps = [self._cap_of_batch(batch, day, floor), beside, *(cap for unit in units for cap in self._caps_of_unit(unit, day, floor))]
        return min([assumed, *(cap for cap in caps if cap is not None)])

    def _counts(self, batch, day, floor):
        """The temperature a day counts at; None: it is not over and nothing was measured yet."""
        measured, units = self._water(batch, day), self._units_of(batch, day)
        if measured is None:
            return None if day >= self.today else self._unmeasured(batch, day, floor, units)
        dry = [unit for unit in units if self._measured(unit, day) is None or self._read(unit, day)[1]]      # or a part of its day
        return min(measured, self._unmeasured(batch, day, floor, dry, measured)) if dry else measured

    def _to_come(self, batch, floor):
        """What a day to come is taken to be: the mean of the last seven days measured in the last thirty."""
        days = [day for back in range(30) if self._water(batch, day := self.today - back * DAY) is not None][:7]
        if days:
            return sum((self._counts(batch, day, floor) for day in days), ZERO) / len(days)
        if self.rows.batches[batch].species.withdrawal_temperature_c is None:
            return None
        return self._unmeasured(batch, self.today, floor, self._units_of(batch, self.today))

    def degree_days(self, batch, start, needed):
        """(the first day after the sum is reached, None: never; whether days to come are in it; what was still to come)."""
        if needed <= 0:
            return start, False, None
        floor, total, day = start - 365 * DAY, ZERO, start
        while total < needed:
            value = self._counts(batch, day, floor)
            if value is None:
                break
            total += max(value, ZERO)
            day += DAY
        if total >= needed:
            return day, False, needed - total
        rest = self._to_come(batch, floor)
        if rest is None or rest <= 0:
            return None, True, needed - total
        return day + int(((needed - total) / rest).to_integral_value(rounding=ROUND_CEILING)) * DAY, True, needed - total

    # ---- the withdrawals -----------------------------------------------------------------------------------------------
    def _of_courses(self):
        for treatment, units in self.courses.treatments:
            if not units:
                continue
            reached = defaultdict(lambda: defaultdict(set))                          # batch -> {day: units}
            if treatment.before_batch_id is not None:
                batch, day = treatment.before_batch_id, self.came.get(treatment.before_batch_id)
                for unit in units:
                    if day is not None and batch in self.books.came.get((unit, day), ()):
                        reached[batch][day].add(unit)
            else:
                last = min(treatment.end_date, self.there(units))
                for unit, first in units.items():
                    for batch in self.came:
                        for day in (first + index * DAY for index in range((last - first).days + 1)):
                            if self.met(unit, batch, day) and (day == first
                                                                or batch in self.books.came.get((unit, day), ())):
                                reached[batch][day].add(unit)
            for batch, days in reached.items():
                yield self.of_course(treatment, units, batch, days)

    def of_course(self, treatment, units, batch, days):
        end, species = treatment.end_date, self.rows.batches[batch].species_id
        rows = self.courses.rows.get(treatment.medicine_id, {})
        row, until, about, left = rows.get(species) or rows.get(None), None, False, None
        counted = end if treatment.before_batch_id is None else max(end, self.came[batch])
        floors = self.courses.floors.get((treatment.pk, batch), ())
        floor = None if not floors else (None,) if None in floors else (max(floors),)
        said_degree_days, said_days = treatment.withdrawal_degree_days, treatment.withdrawal_days        # what the vet wrote
        if row is None and said_degree_days is None and said_days is None:   # nobody has said how long: unknown, for a time
            ends = self._gives_up(batch, end, counted)
            if ends is not None and floor and (floor[0] is None or floor[0] > ends):
                ends = floor[0]
            return Cause(f'treatment:{treatment.pk}', batch, treatment.start_date, None, ends, False, None, None,
                         frozenset(units), days)

        settings = self.rows.settings
        otherwise = row is not None and self._otherwise(row, treatment)      # a larger dose, or another length, than the text's

        def used(value):
            if value is not None and otherwise:
                value = (Decimal(value) * settings.off_text_withdrawal_factor).to_integral_value(rounding=ROUND_CEILING)
            return value if value is None or not row.safety_margin_pct else (
                Decimal(value) * (1 + row.safety_margin_pct / 100)).to_integral_value(rounding=ROUND_CEILING)
        days_needed, needed = (None, None) if row is None else (used(row.days), used(row.degree_days))
        if otherwise and not days_needed and not needed:
            needed = Decimal(settings.off_text_withdrawal_degree_days)
        if (row is None or row.basis == 'vet') and settings.minimum_withdrawal_degree_days:
            needed = max(needed or ZERO, Decimal(settings.minimum_withdrawal_degree_days))
        if said_degree_days is not None:
            needed = said_degree_days if needed is None else max(needed, said_degree_days)
        if said_days is not None:
            days_needed = said_days if days_needed is None else max(days_needed, said_days)
        by_days = None if days_needed is None else end + (int(days_needed) + 1) * DAY
        until = by_days
        if needed is not None:
            reached, projected, rest = self.degree_days(batch, counted + DAY, needed)
            if reached is None or by_days is None or by_days <= reached:
                until, about, left = reached, projected, rest if projected else None
        days_end = until
        if floor and until is not None and (floor[0] is None or floor[0] > until):
            until = floor[0]
        return Cause(f'treatment:{treatment.pk}', batch, treatment.start_date, until, until, about, left, days_end,
                     frozenset(units), days)

    def _otherwise(self, row, treatment):
        if row.basis == 'vet' or treatment.before_batch_id is not None:
            return False
        if row.dose_value is not None and treatment.dose_unit == row.dose_unit and treatment.dose_value > row.dose_value:
            return True
        minutes = treatment.method in ('bath', 'dip')
        longs = [treatment.bath_minutes if minutes else (treatment.end_date - treatment.start_date).days + 1,
                 *([] if minutes else self.courses.stopped[treatment.pk])]
        return any(long is not None and (row.length_min is not None and long < row.length_min
                                         or row.length_max is not None and long > row.length_max) for long in longs)

    def _gives_up(self, batch, last, counted):
        """The day an end nobody can know holds no longer: the platform's days, and never before the least degree-days."""
        settings = self.rows.settings
        day = last + (settings.unknown_withdrawal_days + 1) * DAY
        if settings.minimum_withdrawal_degree_days:
            reached = self.degree_days(batch, counted + DAY, Decimal(settings.minimum_withdrawal_degree_days))[0]
            return None if reached is None else max(day, reached)
        return day

    def _of_feedings(self):
        for meal in self.rows.meals:
            if meal.feed in self.courses.medicated and not any(
                    treatment.method == 'in_feed' and treatment.before_batch_id is None and meal.unit in units
                    and units[meal.unit] <= meal.day <= treatment.end_date for treatment, units in self.courses.treatments):
                for batch in self.books.split.get(meal.id, ()):
                    yield Cause(f'feeding:{meal.id}', batch, meal.day, None, self._gives_up(batch, meal.day, meal.day), True, None,
                                None, frozenset({meal.unit}), {meal.day: {meal.unit}})

    # ---- whom it holds ------------------------------------------------------------------------------------------------
    def _spread(self, cause):
        """The lots a withdrawal holds: the fish that met the course, those moved on from a held lot, and whoever was in a
        unit with held fish on a day (never for cleaner fish's sake); on a day in whatever order it happened."""
        held, last = {}, max(cause.reached)
        days = sorted({day for day in (*cause.reached, *self.books.days) if day >= min(cause.reached)})
        for day in days:
            if cause.ends is not None and day >= cause.ends or day > last and not held:
                break
            for unit in cause.reached.get(day, ()):
                held.setdefault((unit, cause.batch), (day, False))
            grown = True
            while grown:
                size = len(held)
                grew = True
                while grew:                                         # first the moves, as far as they go
                    before = len(held)
                    for source, target, batch in self.books.moves.get(day, ()):
                        if (source, batch) in held:
                            held.setdefault((target, batch), (day, held[(source, batch)][1]))
                    grew = len(held) > before
                for unit, holder in list(held):
                    if holder not in self.rows.cleaner:
                        for batch in self.during(day).get(unit, ()):
                            held.setdefault((unit, batch), (day, True))
                grown = len(held) > size
            for lot in list(held):
                if not self._fish(*lot, day):
                    since, shared = held.pop(lot)
                    yield Lot(cause, *lot, since, day, shared)
        for lot, (since, shared) in held.items():
            yield Lot(cause, *lot, since, None, shared)

    # ---- reading it -----------------------------------------------------------------------------------------------------
    def of_unit(self, unit, day):
        """{(cause's source, batch): the lots that hold it longest} of a unit on a day. A batch held only for being beside
        the exposed production fish of a cause there, no longer than they are, is not said again."""
        best = defaultdict(list)
        for lot in self.lots:
            if lot.unit == unit and lot.on(day):
                best[(lot.cause.source, lot.batch)].append(lot)
        best = {key: [lot for lot in lots if lot.rank == max(each.rank for each in lots)] for key, lots in best.items()}
        return {(source, batch): lots for (source, batch), lots in best.items() if lots[0].own or not any(
            others[0].own and other not in self.rows.cleaner and not later(lots[0].cause.until, others[0].cause.until)
            for (theirs, other), others in best.items() if theirs == source)}

    def inside(self):
        """{(the operation, the batch taken, the source, the batch it is of): its end} of every harvest and live delivery of
        fish a withdrawal held that day."""
        return {(op.id, line.batch, lot.cause.source, lot.cause.batch): lot.cause.until
                for op in self.rows.operations for line in op.lines if line.kind in ('harvest', 'delivery')
                for lot in self.lots if (lot.unit, lot.batch) == (line.unit, line.batch) and lot.on(op.day)}

    def brought(self, lot):
        """Whether the fish came to the farm with this withdrawal."""
        return any(lot.cause.source == f'treatment:{treatment.pk}' and treatment.before_batch_id == lot.batch
                   for treatment, _units in self.courses.treatments)

    def now_held(self):
        """{(unit, batch): the lots held now}, on a day that can be another than the units' own: what has begun where it was
        given has begun."""
        found = defaultdict(list)
        for lot in self.lots:
            if (lot.left is None or lot.left >= self.today) and lot.cause.holds(self.today, self.there(lot.cause.units)):
                found[(lot.unit, lot.batch)].append(lot)
        return found


def asked(before, after, own=None, stock=False):
    """What a write is asked about: `before` and `after` it, two `Holds` of one day. `own`: the harvest it records itself,
    which has its own question. {'harvested': {(operation, batch, source, whose): the end}, 'released': {(unit, batch): the
    end now, 'free' when none}, 'combined': {(unit, batch): the end}}, the last for a stock operation (`stock`)."""
    was, now = before.inside(), after.inside()
    harvested = {key: until for key, until in now.items() if key[0] != own and (key not in was or later(until, was[key]))}

    def latest(lots):
        return None if any(lot.cause.until is None for lot in lots) else max(lot.cause.until for lot in lots)

    def moves(rows):
        return {(op.id, line.pair, line.batch): (line.unit, next(other.unit for other in op.lines
                                                                if other.kind == 'transfer_in' and other.pair == line.pair))
                for op in rows.operations for line in op.lines if line.kind == 'transfer_out'}
    before_moves, after_moves, came_from = moves(before.rows), moves(after.rows), defaultdict(set)
    for (_op, _pair, batch), (source, target) in ((key, after_moves[key]) for key in after_moves.keys() - before_moves.keys()):
        came_from[(target, batch)].add((source, batch))
    for (_op, _pair, batch), (source, target) in ((key, before_moves[key]) for key in before_moves.keys() - after_moves.keys()):
        came_from[(source, batch)].add((target, batch))
    held, holds = before.now_held(), after.now_held()
    fish, stocked = (set(each.books.at_end(each.there(each.rows.units) + DAY)) for each in (before, after))
    released = {}
    for lot in {*held, *came_from}:
        prior = [each for other in (lot, *came_from.get(lot, ())) for each in held.get(other, ())]
        if prior and lot in stocked:
            if lot not in holds:
                released[lot] = 'free'
            elif later(latest(prior), latest(holds[lot])):
                released[lot] = latest(holds[lot])
    combined = {}
    for lot in holds if stock else ():
        if lot not in stocked:
            continue
        arrived, waits = came_from.get(lot, set()), []
        for group in ({lot} if lot in fish or not arrived else set()) | arrived:
            prior = held.get(group, ())
            known = {(each.cause.source, each.cause.batch) for each in prior}
            new = [each for each in holds[lot] if (each.cause.source, each.cause.batch) not in known
                   and not (each.own and after.brought(each))]
            if new and (not prior or later(latest(new), latest(prior))):
                waits.append(latest(new))
        if waits:
            combined[lot] = None if None in waits else max(waits)
    return {'harvested': harvested, 'released': released, 'combined': combined}
