"""The readers of the stock, the feeding and the withdrawals against the plain full reading, on farms run at random for years
(random_farm.py makes them, plain_farm.py and plain_holds.py read them): every figure a page, a log or a refusal is made of, to
the last digit. The readers read what the days asked need; the plain reading reads everything since the first day. Where they
part, one of them is wrong.

    RANDOM_FARMS=100-139 RANDOM_FARM_STEPS=250 scripts/test.sh farm.tests.test_random_farms

runs farms 100 to 139 of 250 steps instead of the suite's few. A failure names its farm (the seed), the step and the figure;
the same seed and steps are the same farm again."""
import os
import random
from collections import defaultdict
from contextlib import nullcontext
from datetime import date, timedelta
from decimal import Context, Decimal
from time import perf_counter

from django.db import transaction
from django.test import TestCase

from core import sealing
from farm.feeding import read as feeding_read
from farm.health import withdrawal
from farm.models import FeedingRecord, Tank, Treatment
from farm.models.feeding import FeedTarget
from farm.stock import read

from .plain_farm import CLEANER, PRODUCTION, Books, Rows, conversion, survival
from .plain_holds import asked
from .random_farm import RandomFarm

DAY, ZERO = timedelta(days=1), Decimal(0)
STEPS = int(os.environ.get('RANDOM_FARM_STEPS') or 30)
EVERY = 9                        # steps between two comparisons of everything


def seeds(text):
    """'3,8,100-103' as numbers."""
    for part in filter(None, (text or '').split(',')):
        first, _dash, last = part.partition('-')
        yield from range(int(first), int(last or first) + 1)


GIVEN = tuple(seeds(os.environ.get('RANDOM_FARMS')))


class Differences(list):
    """What the readers and the plain reading say otherwise."""

    def __init__(self, where):
        super().__init__()
        self.where, self.compared = where, 0

    def same(self, what, got, want):
        self.compared += 1
        if got != want:
            self.append(f'{self.where}: {what}\n    the reader {got}\n    plainly    {want}')

    def table(self, what, got, want):
        """Two {key: value}s, each key on its own."""
        self.same(f'{what}, which', set(got), set(want))
        for key in got.keys() & want.keys():
            self.same(f'{what} {key}', got[key], want[key])


class Comparison:
    """Everything the readers say of a farm at one moment, beside its plain reading."""

    def __init__(self, farm, found):
        self.farm, self.found, self.units = farm, found, farm.units
        self.today = {unit.pk: farm.today(unit) for unit in farm.units}
        # dice of its own: what is asked of a farm does not change what becomes of it
        self.rng = rng = random.Random(f'asked {farm.seed} {farm.number}')
        first = min(self.today.values())
        self.past = sorted({first - DAY * back for back in (1, rng.randint(1, 31), rng.randint(1, 200), rng.randint(1, farm.days))})
        self.week = {first - DAY * back for back in range(8)}
        self.books = farm.books({*self.past, *self.today.values(), *self.week})
        self.names = {**{unit.pk: unit.code for unit in farm.units}, **{pk: batch.code for pk, batch in self.books.rows.batches.items()}}

    def name(self, *key):
        return ' '.join(str(self.names.get(part, part)) for part in key)

    def everything(self):
        self.stock()
        self.presence()
        self.feed()
        self.estimates()
        self.conversion()
        self.withdrawals()
        self.outside()
        return self.found

    # ---- the stock --------------------------------------------------------------------------------------------------
    def stock(self):
        fish = {self.name(*key): (each.count, each.grams, each.since, each.measured, each.as_stocked, each.came_in, each.dead, each.culled,
                                  *rounded([survival(each.lived)]))
                for key, each in self.books.fish.items() if each.count}
        self.found.table('the stock now', {
            self.name(unit, share.batch.pk): (share.count, share.grams, share.since, share.last_weighed, share.as_stocked, share.fish_in,
                                              share.deaths, share.culls, *rounded([share.survival]))
            for unit, stock in read.stock_of(self.units).items() for share in stock.shares}, fish)
        totals = defaultdict(int)
        for (unit, _batch), each in self.books.fish.items():
            totals[unit] += each.count
        counts = read.unit_counts([unit.pk for unit in self.units])
        self.found.table('the fish of a unit', {unit: count for unit, count in counts.items() if count},
                         {unit: count for unit, count in totals.items() if count})
        lives, lived = defaultdict(lambda: [0, 0]), defaultdict(list)
        for op in self.books.rows.operations:
            for line in op.lines:
                lives[line.batch][0] += line.fish if line.kind == 'input' or line.reason == 'count_correction' else 0
                lives[line.batch][1] -= line.fish if line.kind == 'mortality' else 0
                lived[line.batch].append((op.day, line.fish if line.kind == 'input' or line.reason == 'count_correction' else 0,
                                          -line.fish if line.kind == 'mortality' else 0,
                                          -line.fish if (line.kind, line.reason) == ('cull', 'sampling') else 0))
        self.found.table('a batch’s life', {
            self.name(share.batch.pk): [share.batch_life.stocked, share.batch_life.deaths, *rounded([share.batch_survival])]
            for stock in read.stock_of(self.units).values() for share in stock.shares},
            {self.name(batch): [*lives[batch], *rounded([survival(lived[batch])])]
             for (_unit, batch), each in self.books.fish.items() if each.count})
        for day in self.past:
            plain = {self.name(*key): (count, grams) for key, (count, grams, _stay) in self.books.at_end(day).items()}
            self.found.table(f'the stock on {day}', {
                self.name(unit, share.batch.pk): (share.count, share.grams)
                for unit, stock in read.stock_on(self.units, day).items() for share in stock.shares}, plain)
            for key in list(self.books.at_end(day))[:3]:
                share = read.share_on(*key, day)
                self.found.same(f'the share {self.name(*key)} on {day}', (share.count, share.grams), plain[self.name(*key)])
            one = self.rng.choice(self.units)
            self.found.table(f'the stock of one unit on {day}', {
                self.name(unit, share.batch.pk): (share.count, share.grams)
                for unit, stock in read.stock_on([one], day).items() for share in stock.shares},
                {name: each for name, each in plain.items() if name.startswith(f'{one.code} ')})
        self.moved(self.past[0], self.past[-1], self.units)
        self.moved(self.past[-1], max(self.today.values()), self.rng.sample(self.units, 2))

    def moved(self, first, last, units):
        ids = {unit.pk for unit in units}
        plain = {line.id: (op.day, self.name(line.unit, line.batch), line.kind, line.fish, self.books.line_grams.get(line.id))
                 for op in self.books.rows.operations if first <= op.day <= last for line in op.lines if line.unit in ids}
        self.found.table(f'what moved from {first} to {last}', {
            line.line_id: (line.date, self.name(line.unit_id, line.batch_id), line.kind, line.count,
                           line.grams if line.kind != 'weighing' else None)
            for line in read.movements(units, first, last)}, plain)

    # ---- who was where -----------------------------------------------------------------------------------------------
    def presence(self):
        ids = [unit.pk for unit in self.units]
        by_unit, by_batch = read.Presence.of_units(ids), read.Presence.of_batches(list(self.books.rows.batches), moves=True)
        ever = defaultdict(set)
        for (unit, _day), batches in self.books.came.items():
            ever[unit] |= batches
        for unit in self.units:
            self.found.same(f'the batches ever in {unit.code}', set(read.batches_ever_in([unit.pk])), ever[unit.pk])
        for day in (*self.past, *set(self.today.values())):
            start, end = self.books.at_end(day - DAY), self.books.at_end(day)
            for each, whose in ((by_unit, 'units'), (by_batch, 'batches')):
                self.found.same(f'who was there on {day}, by the {whose}',
                                {(unit, batch) for unit in ids for batch in each.batches_in(unit, day)}, {*start, *end})
                self.found.same(f'who was there at any moment of {day}, by the {whose}',
                                {(unit, batch) for unit in ids for batch in each.batches_during(unit, day)},
                                {*start, *((unit, batch) for unit in ids for batch in self.books.came.get((unit, day), ()))})
        # the same, asked from a day on
        since, some = self.rng.choice(self.past), self.rng.sample(ids, 3)
        want = {key for key in self.books.at_end(since - DAY) if key[0] in some} | {
            (unit, batch) for (unit, day), batches in self.books.came.items() if unit in some and day >= since for batch in batches}
        self.found.same(f'who was there from {since} on', read.there_since(some, since), want)
        self.found.same(f'whose lines a write of {since} folds', read.batches_since(some, since), {batch for _unit, batch in want})
        later = read.Presence.of_units(some, since=since)
        for day in (since, self.rng.choice([day for day in self.past if day >= since]), max(self.today.values())):
            self.found.same(f'who was there at any moment of {day}, read from {since} on',
                            {(unit, batch) for unit in some for batch in later.batches_during(unit, day)}, {
                                *(key for key in self.books.at_end(day - DAY) if key[0] in some),
                                *((unit, batch) for unit in some for batch in self.books.came.get((unit, day), ()))})
        # and asked of the days of a window only, the lines outside it summed
        first, last = sorted(self.rng.sample(self.past, 2))
        for more in ({}, {'since': first}):
            window = read.Presence.of_units(some, first, last, **more)
            for day in {first, last, first + DAY * self.rng.randint(0, (last - first).days)}:
                self.found.same(f'who was there at any moment of {day}, read from {first} to {last} {more}',
                                {(unit, batch) for unit in some for batch in window.batches_during(unit, day)}, {
                                    *(key for key in self.books.at_end(day - DAY) if key[0] in some),
                                    *((unit, batch) for unit in some for batch in self.books.came.get((unit, day), ()))})
        days = defaultdict(list)
        for op in self.books.rows.operations:
            for line in op.lines:
                days[(line.unit, line.batch)].append(op.day)
        there = self.books.at_end(max(self.today.values()) + DAY)
        spans = read.Spans()
        spans.batches(self.books.rows.batches)
        self.found.table('the spans', {(unit, batch): span for batch, units in spans.of_batch.items() for unit, span in units.items()}, {
            key: (min(every), None if key in there else max(every)) for key, every in days.items()})

    # ---- the feed ---------------------------------------------------------------------------------------------------
    def feed(self):
        rows, rng = self.books.rows, self.rng
        self.found.same('feedings without fish', self.books.orphans, [])
        records = list(FeedingRecord.objects.order_by('created_at', 'pk'))
        for some in (records, rng.sample(records, min(4, len(records)))):
            self.found.table('the split of a feeding', feeding_read.split_of(some), {each.pk: self.books.split[each.pk] for each in some})
        first, last = self.past[-2], self.past[-1]
        plain = defaultdict(lambda: ZERO)
        for meal in sorted(rows.meals, key=lambda each: (each.day, each.id)):
            if first <= meal.day <= last:
                for batch, kilos in self.books.split[meal.id].items():
                    plain[(meal.unit, batch, meal.feed)] += kilos
        got = feeding_read.fed(self.units, first, last)
        # a sum of parts, in whatever order the records come: its last digits are the order's
        self.found.table(f'fed from {first} to {last}', {key: near(kilos) for key, kilos in got.items()},
                         {key: near(kilos) for key, kilos in plain.items()})
        stock = read.stock_of(self.units)
        self.found.table('last fed', {
            unit: fed and (fed.moment, fed.record.pk) for unit, fed in feeding_read.last_fed_in(stock).items()},
            {unit.pk: self.last_fed(unit.pk, self.today[unit.pk]) for unit in self.units if unit.pk in stock})
        for day in self.past:
            wanted = [(unit, day, frozenset(batch for where, batch in self.books.at_end(day) if where == unit.pk
                                            and batch not in rows.cleaner), None) for unit in self.units]
            wanted = [each for each in wanted if each[2]]
            self.found.table(f'last fed on {day}', {
                unit: fed and (fed.moment, fed.record.pk) for unit, fed in feeding_read.last_fed_of(wanted).items()},
                {unit.pk: self.books.last_meal(unit.pk, batches, day) for unit, day, batches, _since in wanted})

    def last_fed(self, unit, day):
        fish = {batch for where, batch in self.books.at_end(day) if where == unit}
        production = {batch for batch in fish if batch not in self.books.rows.cleaner}
        return self.books.last_meal(unit, production or fish, day, PRODUCTION if production else CLEANER)

    # ---- the estimates ----------------------------------------------------------------------------------------------
    def day_of(self, share):
        return {'fish': share.fish, 'at the start': share.start_g, 'now': share.end_g, 'grams': share.grams,
                'for a limit at the start': share.capped_start_g, 'for a limit': share.capped_end_g, 'measured': share.measured_on,
                'days without a table': share.blind_days, 'days outside it': share.outside_days, 'days held back': share.capped_days,
                'fed': share.fed_kg, 'counted as growth': share.credited_kg, 'fed since measured': share.fed_since_kg,
                'fish fed': share.start_fish, 'share of the day had': share.given, 'ration': share.ration_kg,
                'the factor for a limit': share.capped_factor}

    def day_plainly(self, figures):
        guess = figures.guess
        return {'fish': figures.fish, 'at the start': figures.start[0], 'now': figures.average, 'grams': guess.grams,
                'for a limit at the start': figures.start[1], 'for a limit': figures.capped_average, 'measured': guess.measured,
                'days without a table': len(guess.blind), 'days outside it': len(guess.outside), 'days held back': len(guess.held_back),
                'fed': figures.fed, 'counted as growth': figures.grown_on, 'fed since measured': guess.feed,
                'fish fed': figures.given_to, 'share of the day had': figures.share, 'ration': figures.ration,
                'the factor for a limit': figures.factor}

    def estimates(self):
        today = [(unit.pk, self.today[unit.pk]) for unit in self.units]
        past = [(unit.pk, day) for unit in self.units for day in self.past]
        for what, walk, days in (('estimated', feeding_read.estimated, today), ('estimated', feeding_read.estimated, past),
                                 ('estimated', feeding_read.estimated, [self.rng.choice(past)]),
                                 ('projected', feeding_read.project, [*today, *past])):
            found = walk(sorted({unit for unit, _day in days}, key=str), days)
            for unit, day in days:
                shares = {share.batch_id: self.day_of(share) for share in getattr(found.days.get((unit, day)), 'shares', ())}
                plain = {batch: self.day_plainly(each) for (where, on, batch), each in self.books.figures.items() if (where, on) == (unit, day)}
                self.found.same(f'the batches {what} in {self.name(unit)} on {day}', set(shares), set(plain))
                for batch in shares.keys() & plain.keys():
                    self.found.table(f'{what} {self.name(unit, batch)} on {day}', shares[batch], plain[batch])
        ids = [unit.pk for unit in self.units]
        lives = feeding_read.project(ids, [(unit, self.today[unit]) for unit in ids], since=min(self.books.days))
        corrections = defaultdict(list)
        for unit in ids:
            for each in lives.corrections(unit):
                corrections[(unit, each.batch_id)].append(each)
        self.found.table('the corrections of the weighings', {
            self.name(*key): [(each.day, each.estimated_g) for each in found] for key, found in corrections.items() if found},
            {self.name(*key): [(day, average) for day, average, *_rest in found] for key, found in self.books.corrections.items()
             if found and key[0] in {unit.pk for unit in self.units}})
        # one unit on one day, read no further back than it needs: every unit today, and some days before
        for unit, day in [*today, *self.rng.sample(past, 3)]:
            for more in ({}, {'measured_from': True}):
                found = feeding_read.project([unit], [(unit, day)], **more)
                shares = {share.batch_id: self.day_of(share) for share in getattr(found.days.get((unit, day)), 'shares', ())}
                self.found.table(f'projected alone {self.name(unit)} on {day} {more}', shares, {
                    batch: self.day_plainly(each) for (where, on, batch), each in self.books.figures.items() if (where, on) == (unit, day)})
        self.estimated_before(self.farm.user)
        for unit, stock in feeding_read.with_estimates(read.stock_of(self.units)).items():
            kilos, book = ZERO, ZERO
            for share in stock.shares:
                if not share.cleaner:
                    figures = self.books.figures[(unit, self.today[unit], share.batch.pk)]
                    grams = self.books.fish[(unit, share.batch.pk)].grams
                    kilos += grams * figures.factor if figures.factor is not None else grams
                    book += grams
            self.found.same(f'what {self.name(unit)} holds', (stock.estimate.biomass_kg, stock.estimate.book_kg), (kilos / 1000, book / 1000))
        for day in self.past:
            books = {unit: book for unit, book in feeding_read.books_on([unit.pk for unit in self.units], day).items()
                     if book.of(FeedTarget.PRODUCTION).has_fish}
            start, end = self.books.at_end(day - DAY), self.books.at_end(day)
            for unit, book in books.items():
                eaters = next((found for state in (start, end) if (found := {
                    batch: grams for (where, batch), (_fish, grams, _stay) in state.items()
                    if where == unit and batch not in self.books.rows.cleaner})), {})
                self.found.table(f'the fish a feeding of {day} in {self.name(unit)} is for', dict(book.of(FeedTarget.PRODUCTION).weights), eaters)
                limit = feeding_read.threshold_of(Tank.objects.get(pk=unit), day, book.of(FeedTarget.PRODUCTION)).biomass_kg
                want = ZERO
                for batch, grams in eaters.items():
                    figures = self.books.figures.get((unit, day, batch))
                    want += grams / 1000 if figures is None else figures.start[1] * figures.given_to / 1000
                self.found.same(f'what a feeding of {day} in {self.name(unit)} is measured against', limit, want)

        self.drawer()

    def drawer(self):
        """What a unit's drawer asks: its ration today, its week, and what the weighings it lists corrected; and every unit's
        ration as the alarms ask it."""
        stock = read.stock_of(self.units)
        for unit, day in feeding_read.rations_today(stock).items():
            self.found.table(f'the ration today in {self.name(unit)}', {share.batch_id: self.day_of(share) for share in day.shares}, {
                batch: self.day_plainly(each) for (where, on, batch), each in self.books.figures.items() if (where, on) == (unit, self.today[unit])})
        if not stock:
            return
        unit = self.rng.choice([each for each in self.units if each.pk in stock])
        since = self.today[unit.pk] - DAY * self.rng.choice([0, 1, 5, 20, 90, 400])
        item = feeding_read.figures({unit.pk: stock[unit.pk]}, details=[unit], ration=True, corrected_from=since)[unit.pk]
        self.found.table(f'the ration in the drawer of {unit.code}', {share.batch_id: self.day_of(share) for share in item.ration.shares}, {
            batch: self.day_plainly(each) for (where, on, batch), each in self.books.figures.items() if (where, on) == (unit.pk, self.today[unit.pk])})
        self.found.same(f'the corrections in {unit.code} since {since}', sorted(
            (each.day, self.name(each.batch_id), each.estimated_g) for each in item.corrections if each.day >= since), sorted(
            (day, self.name(batch), average) for (where, batch), found in self.books.corrections.items() if where == unit.pk
            for day, average, *_rest in found if day >= since))
        production, kilos = any(not share.cleaner for share in stock[unit.pk].shares), ZERO
        for back in range(7):
            day = self.today[unit.pk] - DAY * back
            kilos += next((sum(found, ZERO) for state in (self.books.at_end(day - DAY), self.books.at_end(day)) if (found := [
                grams / 1000 for (where, batch), (_fish, grams, _stay) in state.items()
                if where == unit.pk and (batch in self.books.rows.cleaner) != production])), ZERO)
        self.found.same(f'the fish of a week in {unit.code}', rounded((item.week.biomass_days_kg,)), rounded((kilos,)))

    # ---- the feed conversion ----------------------------------------------------------------------------------------
    def conversion(self):
        stock = read.stock_of(self.units)
        for unit, item in feeding_read.figures(stock, details=[each for each in self.units if each.pk in stock]).items():
            shares, windows = [], []
            for share in item.shares:
                plain = conversion(self.books.fish[(unit, share.batch.pk)].stay)
                window = share.window and (share.window.feed_kg, share.window.gain_kg, share.window.economic_gain_kg)
                self.found.same(f'the feed conversion of {self.name(unit, share.batch.pk)}', rounded(window), rounded(plain))
                shares.append((share.cleaner, plain))
            windows = [each for cleaner, each in shares if each and not cleaner] or (
                [each for _cleaner, each in shares if each] if all(cleaner for cleaner, _each in shares) else [])
            feed, gain, economic = (sum((each[index] for each in windows), ZERO) for index in range(3))
            self.found.same(f'the feed conversion of {self.name(unit)}', rounded((item.conversion.biological, item.conversion.economic)),
                            rounded((feed / gain if feed > 0 and gain > 0 else None, feed / economic if feed > 0 and economic > 0 else None)))
            last = self.last_fed(unit, self.today[unit])
            meal = next((each for each in self.books.rows.meals if last and each.id == last[1]), None)
            self.found.same(f'the day {self.name(unit)} was last fed', item.last_fed, meal and meal.day)
            now = {batch for where, batch in self.books.at_end(self.today[unit]) if where == unit}
            production = any(batch not in self.books.rows.cleaner for batch in now)
            week = [self.today[unit] - DAY * back for back in range(7)]
            kilos = sum((each.kg for each in self.books.rows.meals if each.unit == unit and each.day in week
                         and each.target == (PRODUCTION if production else CLEANER)), ZERO)
            self.found.same(f'the week fed in {self.name(unit)}', item.week.kg, kilos)

    def estimated_before(self, user):
        """The estimates a page takes from the walk it made for its rations, as its person (the company overview: its count, then
        its sites), are those of a walk of their own, as the system."""
        with sealing.as_viewer(user):
            alone = feeding_read.with_estimates(read.stock_of(self.units))
        with sealing.as_viewer(user):
            counted = read.stock_of(self.units)
            feeding_read.with_estimates(counted, days=feeding_read.rations_today(counted))
            after = feeding_read.with_estimates(read.stock_of(self.units))
        self.found.table(f'{user}: the estimates of the walk before', *(
            {self.name(unit): stock.estimate for unit, stock in each.items()} for each in (after, alone)))

    # ---- as a person who may not read a trial ----------------------------------------------------------------------------
    def outside(self):
        """The same farm to who may not read a running trial: every unit but its tank. The fish weigh what the stock has them weigh,
        whoever looks, the feed of the trial in them; the ration is what the tables they may read say at that weight. When fish last ate
        is as stored too, for the fast is of it, and marked, without its day, when it was in the trial's tank (FED-LATE-2); a feed
        conversion is of the feed given in the fish's own tank, so none of the trial's is in another's."""
        if self.farm.trial is None or self.farm.now.astimezone(self.farm.zone[self.farm.trial[0]]).date() < self.farm.trial[1]:
            return
        closed, first = self.farm.trial
        full, today = self.books, [(unit.pk, self.today[unit.pk]) for unit in self.units]
        rows = Rows()
        # a table or a profile the tank was given is hidden with its days: the whole batch's too, when it was given there
        rows.given_tables, rows.given_profiles = ([row for row in given if not (
            row.unit_id == closed and (row.valid_until is None or row.valid_until >= first))] for given in (rows.given_tables, rows.given_profiles))
        theirs = Books(rows, self.farm.now, set(self.today.values()))
        unread = {meal.id for meal in full.rows.meals if meal.unit == closed and meal.day >= first}

        def told(unit, day, batch):
            """The day of a batch in the full books, and its ration by the rows they may read."""
            figures = full.figures[(unit, day, batch)]
            beside = {other for where, other in full.at_end(day) if where == unit}
            share = theirs._ration((unit, batch), day, figures.average, any(other not in rows.cleaner for other in beside)).pct
            return {**self.day_plainly(figures), 'ration': None if share is None else figures.guess.grams / 1000 * share / 100}
        self.estimated_before(self.farm.outsider)
        with sealing.as_viewer(self.farm.outsider):
            stock = read.stock_of(self.units)
            self.found.table('an outsider: the stock', {
                self.name(unit, share.batch.pk): (share.count, share.grams) for unit, held in stock.items() for share in held.shares}, {
                self.name(*key): (each.count, each.grams) for key, each in full.fish.items() if each.count and key[0] != closed})
            self.found.table('an outsider: last fed', {
                unit: fed and (fed.moment, fed.record.pk, fed.hidden) for unit, fed in feeding_read.last_fed_in(stock).items()},
                {unit: fed and (*fed, fed[1] in unread) for unit in stock for fed in [self.last_fed(unit, self.today[unit])]})
            found = feeding_read.project([unit for unit, _day in today], today)
            for unit, day in today:
                if unit == closed:
                    continue
                for share in getattr(found.days.get((unit, day)), 'shares', ()):
                    self.found.table(f'an outsider: projected {self.name(unit, share.batch_id)}', self.day_of(share),
                                     told(unit, day, share.batch_id))
            figures = feeding_read.figures(stock)
            self.found.table('an outsider: the day last fed', {unit: (item.last_fed, item.last_fed_hidden) for unit, item in figures.items()}, {
                unit: (next((meal.day for meal in full.rows.meals if fed and meal.id == fed[1] and meal.id not in unread), None),
                       bool(fed) and fed[1] in unread) for unit in stock for fed in [self.last_fed(unit, self.today[unit])]})
            self.found.table('an outsider: the feed conversion', {
                self.name(unit, share.batch.pk): rounded(share.window and (share.window.feed_kg, share.window.gain_kg, share.window.economic_gain_kg))
                for unit, item in figures.items() for share in item.shares}, {
                self.name(unit, share.batch.pk): rounded(conversion(self.books.fish[(unit, share.batch.pk)].stay))
                for unit, held in stock.items() for share in held.shares})
            held = {unit: {(withdrawal.source_key(hold.source), hold.batch_id, hold.until) for hold in holds}
                    for unit, holds in withdrawal.of_units(self.units).items()}
        self.found.table('an outsider: the withdrawals', held, {
            unit: {(withdrawal.source_key(hold.source), hold.batch_id, hold.until) for hold in holds}
            for unit, holds in withdrawal.of_units(self.units).items()})

    # ---- the withdrawals --------------------------------------------------------------------------------------------
    @staticmethod
    def end(hold):
        return (hold.until, hold.ends, hold.estimated, hold.remaining_degree_days if hold.until is not None else None)

    def withdrawals(self):
        plain = {day: self.farm.holds(self.books, day) for day in set(self.today.values())}
        for day in (None, *self.past[-2:]):
            together, alone = withdrawal.of_units(self.units, day), self.rng.sample(self.units, 3)
            for unit, got in [*((each, together) for each in self.units), *((each, withdrawal.of_units([each], day)) for each in alone)]:
                holds, today = plain[self.today[unit.pk]], self.today[unit.pk]
                want = holds.of_unit(unit.pk, day or today)
                said = {(withdrawal.source_key(hold.source), hold.batch_id): hold for hold in got.get(unit.pk, ())}
                self.found.same(f'the withdrawals of {unit.code} on {day or today}', set(said), set(want))
                for key in said.keys() & want.keys():
                    self.hold(f'the withdrawal of {unit.code} on {day or today}: {self.name(*key)}', said[key], want[key], holds.lots)
        self.inside(plain)
        self.courses(plain)

    def hold(self, what, hold, lots, everyone):
        """A Hold beside the lots that hold the fish as long (more than one: any of them)."""
        said = (hold.withdrawal.batch_id, hold.until, hold.ends, hold.estimated, hold.shared, hold.since, hold.left)
        plain = {(lot.cause.batch, lot.cause.until, lot.cause.ends, lot.cause.about, lot.shared, lot.since, lot.left): lot for lot in lots}
        if said not in plain:
            return self.found.same(what, said, plain.keys() if len(plain) > 1 else next(iter(plain)))
        cause = plain[said].cause
        self.found.same(f'{what}, still to come', hold.remaining_degree_days, cause.left)
        self.found.same(f'{what}, by its days', hold.worked_out, cause.days_end)
        self.found.same(f'{what}, given in', set(hold.exposed_in), {unit for units in cause.reached.values() for unit in units})
        if hold.shared:
            beside = {(self.names[lot.unit], self.names[lot.batch]) for lot in everyone
                      if lot.cause.source == cause.source and lot.cause.batch == cause.batch}
            self.found.same(f'{what}, beside whom', (hold.via_unit, hold.via_batch) in beside, True)

    def inside(self, plain):
        want = {}
        for op in self.books.rows.operations:
            for line in op.lines:
                if line.kind in ('harvest', 'delivery'):
                    holds = plain[self.today[line.unit]]
                    want.update({key: until for key, until in holds.inside().items() if key[:2] == (op.id, line.batch)})
        self.found.table('the harvests inside a withdrawal', {
            (found.line.operation_id, found.line.batch_id, withdrawal.source_key(found.withdrawal.source), found.withdrawal.batch_id):
            found.until for found in withdrawal.harvests_inside()}, want)

    def courses(self, plain):
        """The Treatments list: whom each course reached or holds, until when, and where they are."""
        listed = list(Treatment.objects.prefetch_related('units').order_by('created_at', 'pk'))
        together, alone = withdrawal.of_treatments(listed), self.rng.sample(listed, min(4, len(listed)))
        for treatment, got in [*((each, together) for each in listed), *((each, withdrawal.of_treatments([each])) for each in alone)]:
            source, given = f'treatment:{treatment.pk}', {unit.pk for unit in treatment.units.all()}
            if treatment.medicine_id is None and treatment.before_batch_id is None:
                continue
            if not given:                       # every unit of it deleted
                self.found.same(f'the course {treatment.start_date} of deleted units', got[treatment.pk], [])
                continue
            want, reached = {}, set()
            for today, holds in plain.items():
                parts = defaultdict(list)
                for lot in holds.lots:
                    if lot.cause.source == source and self.today[lot.unit] == today and lot.there(today) and holds.met(
                            lot.unit, lot.batch, today):
                        parts[lot.batch].append(lot)
                for batch, lots in parts.items():
                    best = max(lots, key=lambda lot: lot.rank)
                    want[(batch, today)] = (best.cause.until, best.cause.about, any(lot.on(today) for lot in lots),
                                            all(lot.shared for lot in lots), tuple(sorted({self.names[lot.unit] for lot in lots})))
                reached |= {cause.batch for cause in holds.causes if cause.source == source}
            gone = min(self.today[unit] for unit in given)
            for batch in reached - {batch for batch, _today in want}:
                cause = next(cause for cause in plain[gone].causes if (cause.source, cause.batch) == (source, batch))
                want[(batch, gone)] = (cause.until, cause.about, False, False, ())
            self.found.table(f'the course {treatment.start_date} in {self.name(*given)}', {
                (row.batch.pk, row.today): (row.withdrawal.until, row.withdrawal.estimated, row.held, row.shared, row.where)
                for row in got[treatment.pk]}, want)


def near(kilos):
    return kilos.quantize(Decimal('1e-18'))


def rounded(figures):
    """To twenty digits: what is shown rounded and goes nowhere else (the last digits are the order of a sum)."""
    return figures and tuple(None if each is None else Context(prec=20).plus(each) for each in figures)


class RandomFarms:
    """The farms of a class, one after the other, each on an empty database again."""
    SEEDS = ()
    PART = 0

    def farms(self):
        return GIVEN[self.PART::3] if GIVEN else self.SEEDS

    def test_every_reader_says_what_the_plain_reading_says(self):
        for seed in self.farms():
            with self.subTest(farm=seed), transaction.atomic():
                self.assertGreater(self.run_farm(seed), STEPS)
                transaction.set_rollback(True)

    def run_farm(self, seed):
        farm, compared, began = RandomFarm(seed, STEPS, days=11 * STEPS), 0, perf_counter()
        with farm.running():
            farm.build()
            for number in range(1, STEPS + 1):
                found = Differences(f'farm {seed}, step {number}')
                self.a_step(farm, found)
                if number % EVERY == 0 or number == STEPS:
                    # as a page reads, its stock lines once (farm/stock/middleware.py), and as a write reads, each time anew
                    with read.read_once() if number // EVERY % 2 else nullcontext():
                        Comparison(farm, found).everything()
                compared += found.compared
                if found:
                    self.fail(f'Farm {seed} (RANDOM_FARMS={seed} RANDOM_FARM_STEPS={STEPS}): {len(found)} differences\n'
                              + '\n'.join(found[:12]))
        if GIVEN:
            print(f'farm {seed}: {STEPS} steps to {farm.now:%d.%m.%Y}, {compared} figures, {perf_counter() - began:.0f} s, '
                  f'{dict(sorted(farm.tally.items()))}')
        return compared

    def a_step(self, farm, found):
        """Something done, and what it was refused for or asked against the rules read plainly."""
        for step in farm.step():
            found.where = f'{found.where.split(",")[0]}, step {farm.number}, {farm.now:%d.%m.%Y %H:%M} | {step.said}'
            if step.refusal != 'maybe':
                found.same(f'whether it is refused ({step.refusal or "nothing against it"}; {step.error})', step.done is None,
                           step.refusal is not None)
            if step.alone is not None:
                found.table('a round beside the same records one by one', step.together, step.alone)
            if step.done is None:
                continue
            if step.before is not None:
                self.asked_of_the_withdrawals(farm, step, found)
            if step.floors is not None:
                self.floors_carried(farm, step, found)
            if step.stock:
                self.asked_of_the_room(farm, step, found)
            elif step.records:
                for record in step.records:
                    self.asked_of_the_feed(farm, record, record.high_rate_ack, found)
            elif step.said.startswith('feeding'):
                self.asked_of_the_feed(farm, step.done, 'high_rate_ack' in step.asked, found)

    def asked_of_the_withdrawals(self, farm, step, found):
        """What the guard asked: the harvests a write brought inside a withdrawal, the fish it freed or combined."""
        before, after = step.before, farm.holds(farm.books(growth=False), step.before.today)
        codes = {unit.pk: unit.code for unit in farm.units}
        known = {cause.source for cause in before.causes} | set(before.rows.batches)

        def said(key):                            # a course or a batch the write makes has another id each time it is tried
            return key if key in known else 'new'

        def named(harvested):
            ends = defaultdict(set)
            for (op, batch, source, whose), until in harvested.items():
                ends[op, said(batch), said(source), said(whose)].add(until)
            return dict(ends)

        def lots(found):
            return {(codes[unit], said(batch)): until for (unit, batch), until in found.items()}
        self.locked_what_it_changed(before, after, step, found)
        want = asked(before, after, step.own, step.stock)
        change = step.changed[-1] if step.changed else None
        found.table('the harvests it brings inside a withdrawal', named({
            (each.line.operation_id, each.line.batch_id, withdrawal.source_key(each.withdrawal.source), each.withdrawal.batch_id):
            each.until for each in change.harvested} if change else {}), named(want['harvested']))
        found.table('the fish it frees', lots({(each.unit.pk, each.batch.pk): 'free' if each.freed else each.until_after
                                               for each in change.released} if change else {}), lots(want['released']))
        found.table('the fish it puts together with held fish', lots({
            (each.unit.pk, each.batch.pk): each.until for each in change.combined} if change else {}), lots(want['combined']))
        if step.said.startswith('harvest'):
            unit, rows = step.units[0], before.rows
            line = next(line for op in after.rows.operations if op.id == step.own for line in op.lines if line.kind == 'harvest')
            holds = farm.holds(before.books, farm.today(unit)).of_unit(unit.pk, step.day)
            found.same('whether it is refused for food', 'purpose' in step.asked, any(
                batch not in rows.cleaner or line.batch in rows.cleaner for _source, batch in holds))

    @staticmethod
    def locked_what_it_changed(before, after, step, found):
        """Whether every batch with fish on the farm whose withdrawals the write changed was locked by it, wherever its fish are: a
        harvest of them at the same moment waits for it, and one of the two is asked about."""
        def held(holds):
            ends = defaultdict(set)
            for lot in holds.lots:
                ends[lot.batch].add((lot.cause.source, lot.cause.batch, lot.cause.until))
            return ends
        was, now = held(before), held(after)
        there = {batch for holds in (before, after) for _unit, batch in holds.books.at_end(date.max - DAY)} & set(before.rows.batches)
        codes = {batch.pk: batch.code for batch in before.rows.batches.values()}
        found.same('whose withdrawals it changed and did not lock', {codes[batch]: sorted(map(str, was[batch] ^ now[batch])) for batch in there
                                                                     if was[batch] != now[batch] and batch not in step.locked}, {})

    def floors_carried(self, farm, step, found):
        """The live floors of a treatment entered again in its place go with it, for the batches the new one reaches."""
        source, holds = f'treatment:{step.done.pk}', farm.holds(farm.books(growth=False), step.before.today)
        reached = {cause.batch for cause in holds.causes if cause.source == source} | {
            lot.batch for lot in holds.lots if lot.cause.source == source}
        found.same('the floors carried over', set(step.done.floors.values_list('batch_id', 'not_before')),
                   {(batch, day) for batch, day in step.floors if batch in reached})

    def asked_of_the_room(self, farm, step, found):
        """Whether it asks about more fish than a unit may hold: at its own moment in the units production fish came into, and
        at every later moment in a unit over its limit now that was not without it; at that day's estimate."""
        units = {unit.pk: unit.max_biomass_kg for unit in Tank.objects.filter(pk__in=[unit.pk for unit in step.units])}
        void = step.said.startswith('void')
        plain = farm.books(growth=False)
        ops = [op for op, _state in plain.states if op.day >= step.day]
        now = farm.books({step.day, *(op.day for op in ops)})
        without = farm.books(growth=False, **({'voided': [step.record]} if void else {'without': [step.done.pk]}))
        if not void and not any(line.fish > 0 for op in now.rows.operations if op.id == step.done.pk for line in op.lines):
            return found.same('whether it asks about the room', 'over_capacity_ack' in step.asked, False)
        met = {line.batch for books in (now, without) for op, _state in books.states for line in op.lines if line.unit in units}
        own = (step.day, step.order)

        def state(books, moment):
            held = {}
            for op, fish in books.states:
                if (op.day, op.order) > moment:
                    break
                held = fish
            return held

        def holds(books, moment, unit):
            return sum((grams * ((figures := now.figures.get((unit, moment[0], batch))) and figures.factor or 1)
                        for (where, batch), (_count, grams) in state(books, moment).items()
                        if where == unit and batch not in now.rows.cleaner), ZERO) / 1000
        moments = {(step.day, ()), own, *((op.day, op.order) for op in ops if any(line.batch in met for line in op.lines))}
        over = [(moment, unit) for moment in moments for unit, most in units.items() if holds(now, moment, unit) > most and (
            unit in step.into if moment == own else holds(without, moment, unit) <= most)]
        found.same(f'whether it asks about the room ({over})', 'over_capacity_ack' in step.asked, bool(over))

    def asked_of_the_feed(self, farm, record, asked, found):
        """Whether the day's feed is asked about: above the limit of the fish's estimate at the start of the day, or above the
        farm's multiple of its whole ration where the table gives every batch of them one."""
        books = farm.books([record.date])
        cleaner, target = books.rows.cleaner, record.target
        kilos = sum((meal.kg for meal in books.rows.meals if (meal.unit, meal.day, meal.target) == (record.unit_id, record.date, target)), ZERO)
        there = sum((figures.start[1] * figures.given_to if figures else ZERO for (unit, day, batch), figures in books.figures.items()
                     if (unit, day) == (record.unit_id, record.date) and (batch in cleaner) == (target == CLEANER)), ZERO) / 1000
        start = {batch: grams for (unit, batch), (_fish, grams, _stay) in books.at_end(record.date - DAY).items()
                 if unit == record.unit_id and (batch in cleaner) == (target == CLEANER)}
        there += sum((grams for batch, grams in start.items() if (record.unit_id, record.date, batch) not in books.figures), ZERO) / 1000
        ate = [figures for (unit, day, batch), figures in books.figures.items()
               if (unit, day) == (record.unit_id, record.date) and (batch in cleaner) == (target == CLEANER) and figures.given_to]
        rations = [figures.begun.pct for figures in ate]
        ration = sum((figures.start[1] * figures.given_to * figures.begun.pct / 100000 for figures in ate), ZERO) if (
            ate and None not in rations and all((record.unit_id, record.date, batch) in books.figures for batch in start)) else None
        settings = books.rows.settings
        found.same(f'whether the feed is asked about ({kilos} kg for {there} kg, a ration of {ration})', asked,
                   100 * kilos / there > settings.feeding_ack_percent or ration is not None and kilos > ration * settings.ration_ack_factor)


class FarmsOne(RandomFarms, TestCase):
    SEEDS = (1,)


class FarmsTwo(RandomFarms, TestCase):
    SEEDS = (2,)
    PART = 1


class FarmsThree(RandomFarms, TestCase):
    SEEDS = (3,)
    PART = 2
