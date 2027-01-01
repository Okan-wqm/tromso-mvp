"""The store's book read the plain way: every line, every count and every feeding since the first day, one after the other, by
the shortest path from the rules (inventory/fold.py says them; README: Store). The oracle of test_random_stores.py: it asks none
of the product's folds or readers, and begins nowhere but at the beginning. Slow, and meant to be."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import ceil
from zoneinfo import ZoneInfo

from django.db.models import Q

from core import sealing
from farm.models import FeedingRecord, Site
from inventory.models import InventoryLine, InventoryLot, InventoryOperation, StorageLocation

ZERO = Decimal(0)
ARRIVALS = ('in', 'transfer_in')


@dataclass(eq=False)
class Stretch:
    """What the lines alone leave of a lot in a location between two counts: {day: the kilos after its moves}, and what
    feeding took of it. `count`: the count that began it (None: there was none before)."""
    count: object = None
    found: Decimal = ZERO                            # the book before the count that ended it, the feeding not yet taken off
    ended: object = None
    after: dict = field(default_factory=dict)
    fed: list = field(default_factory=list)          # [(day, kg)]

    def on(self, day):
        """The kilos on a day, None before its first line."""
        days = [each for each in self.after if each <= day]
        return self.after[max(days)] if days else None

    def least(self, day):
        """The least it holds from a day on: a departure recorded later keeps its kilos."""
        last = max(each for each in self.after if each <= day)
        return min(kilos for each, kilos in self.after.items() if each >= last)

    def taken(self, day):
        return sum((kilos for each, kilos in self.fed if each <= day), ZERO)


class PlainBook:
    """The book of one feed (`item`: its InventoryItem, None: it was never delivered). `also`: a count that is not written:
    (its location, day, moment)."""

    def __init__(self, feed, item, also=None):
        with sealing.system('test: the plain reading of every row'):
            self._read(feed, item, also)
        self.stretches = {bucket: self._cut(*bucket) for bucket in sorted({(line.location_id, line.lot_id) for line in self.lines}, key=str)}
        self.came = {}                                     # lot -> the first day it came in, or was found
        for line in self.lines:
            if line.kind in (*ARRIVALS, 'count'):
                self.came[line.lot_id] = min(line.operation.date, self.came.get(line.lot_id, date.max))
        self.draws, self.short = [], []                    # (day, site, bucket, kg, expired), (day, site, kg)
        for day, at, site, kilos in self.meals:
            self._feed(day, at, site, kilos)

    def _read(self, feed, item, also):
        self.places = {place.pk: place for place in StorageLocation._base_manager.all()}
        self.lots = {lot.pk: lot for lot in InventoryLot._base_manager.all()}
        self.lines = [] if item is None else list(InventoryLine._base_manager.filter(
            lot__item=item, operation__is_deleted=False).select_related('operation'))
        self.listed = {(line.operation_id, line.lot_id): line.quantity for line in self.lines if line.kind == 'count'}
        self.counts = [(op.date, (op.ordered_at, op.entered), op.placed_by or op.created_at, op.location_id, op.pk)
                       for op in InventoryOperation._base_manager.filter(is_deleted=False, kind='count')]
        if also is not None:
            location, day, moment = also
            self.counts.append((day, (moment, float('inf')), datetime.max.replace(tzinfo=moment.tzinfo), location, 'also'))
        self.counts.sort(key=lambda count: count[:2])
        zones = {site.pk: ZoneInfo(site.timezone) for site in Site._base_manager.all()}
        self.meals = []
        for meal in FeedingRecord._base_manager.filter(feed=feed, is_deleted=False).select_related('unit__production_department'):
            site, entered = meal.unit.production_department.site_id, meal.placed_by or meal.created_at
            if meal.time is not None:                      # a time said is a minute of its day; none: when it was entered, the
                at = datetime.combine(meal.date, meal.time.replace(second=0, microsecond=0), tzinfo=zones[site])      # same day
            elif entered.astimezone(zones[site]).date() == meal.date:
                at = entered.replace(second=0, microsecond=0)
            else:
                at = datetime.combine(meal.date, time(0), tzinfo=zones[site])
            self.meals.append((meal.date, (at, entered), site, meal.amount_kg))
        self.meals.sort(key=lambda meal: (meal[0], meal[1], str(meal[2])))

    def _cut(self, location, lot):
        """The stretches of a lot in a location: its lines, each between the counts of the location before and after it."""
        mine = [line for line in self.lines if (line.location_id, line.lot_id) == (location, lot)]
        found, before = [Stretch()], None
        for count in [*(each for each in self.counts if each[3] == location), None]:
            here = found[-1]
            kilos = max(here.after.items())[1] if here.after else ZERO
            for line in sorted((line for line in mine if line.kind != 'count'), key=lambda line: (line.operation.date, line.pk)):
                at = (line.operation.date, (line.operation.ordered_at, line.operation.entered))
                if (before is None or before[:2] < at) and (count is None or at < count[:2]):
                    kilos += line.quantity
                    here.after[line.operation.date] = kilos
            if count is not None:
                here.found, here.ended = kilos, count
                found.append(Stretch(count, after={count[0]: self.listed.get((count[4], lot), ZERO)}))
            before = count
        return found

    def _feed(self, day, at, site, kilos):
        """The feed of a day out of the site's lots: first expired first out, the expired last; from each no more than a later
        departure leaves it. What none has is short."""
        def order(bucket):
            lot = self.lots[bucket[1]]
            return (lot.expiry_date is not None and lot.expiry_date < day, lot.expiry_date is None, lot.expiry_date or date.max,
                    self.came.get(lot.pk, date.max), lot.number, self.places[bucket[0]].code, str(bucket[0]))   # of one code: one is deleted
        for bucket in sorted((each for each in self.stretches if self.places[each[0]].site_id == site), key=order):
            stretch = [each for each in self.stretches[bucket] if each.count is None or each.count[0] < day
                       or each.count[0] == day and (each.count[1][0], each.count[2]) < at][-1]
            if stretch.on(day) is None:
                continue
            take = min(stretch.least(day) - stretch.taken(date.max), kilos)
            if take > 0:
                stretch.fed.append((day, take))
                self.draws.append((day, site, bucket, take, order(bucket)[0]))
                kilos -= take
        if kilos > 0:
            self.short.append((day, site, kilos))

    def what(self, day, site):
        """All that happened at a site from a day on: {of an expired lot or not, bucket, day: the kilos drawn}, {day: the kilos short},
        {(count, lot): (the book before it, what it counted)}."""
        drawn, short, found = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO), {}
        for on, where, bucket, kilos, expired in self.draws:
            if where == site and on >= day:
                drawn[(expired, bucket, on)] += kilos
        for on, where, kilos in self.short:
            if where == site and on >= day:
                short[on] += kilos
        for on, _seq, _entered, location, pk in self.counts:
            if on >= day and self.places[location].site_id == site:
                found.update({(pk, lot): row for lot, row in self.found(pk).items()})
        return dict(drawn), dict(short), found

    # ---- reading it ----------------------------------------------------------------------------------------------------
    def holds(self, bucket, day):
        """The kilos of a lot in a location at the end of a day, after its counts."""
        stretch = [each for each in self.stretches[bucket] if each.count is None or each.count[0] <= day][-1]
        return (stretch.on(day) or ZERO) - stretch.taken(day)

    def on_hand(self, day):
        """{(location, lot): kg} of what holds something at the end of a day (`day`: of each location's site)."""
        held = {bucket: self.holds(bucket, day(self.places[bucket[0]].site_id)) for bucket in self.stretches}
        return {bucket: kilos for bucket, kilos in held.items() if kilos}

    def found(self, count):
        """{lot: (the book just before a count, what it counted)}, of the lots either has."""
        rows = {}
        for (_location, lot), stretches in self.stretches.items():
            for here in stretches:
                if here.ended is not None and here.ended[4] == count:
                    book, counted = here.found - here.taken(date.max), self.listed.get((count, lot), ZERO)
                    if book or counted:
                        rows[lot] = (book, counted)
        return rows

    def days(self, site):
        """{day: (arrived, left, fed, uncovered, of an expired lot, the counts' variance, the closing)}."""
        here = {pk for pk, place in self.places.items() if place.site_id == site}
        rows = defaultdict(lambda: [ZERO] * 6)
        for line in self.lines:
            if line.location_id in here and line.kind != 'count':
                rows[line.operation.date][0 if line.kind in ARRIVALS else 1] += abs(line.quantity)
        for day, where, _bucket, kilos, expired in self.draws:
            if where == site:
                rows[day][2] += kilos
                rows[day][4] += kilos if expired else ZERO
        for day, where, kilos in self.short:
            if where == site:
                rows[day][3] += kilos
        for day, _seq, _entered, location, pk in self.counts:
            for book, counted in (self.found(pk) if location in here else {}).values():
                rows[day][5] += counted - book
        return {day: (*row, sum((self.holds(bucket, day) for bucket in self.stretches if bucket[0] in here), ZERO))
                for day, row in rows.items()}


def left_by_departures(item, without=None, also=None):
    """{line id: the kilos a departure leaves of its lot in its location, by the lines alone}: of the live operations, `without` one
    of them, or with a voided one (`also`). Within a day what arrives between two counts comes before what leaves."""
    with sealing.system('test: the plain reading of every row'):
        live = Q(is_deleted=False) | Q(pk=also)
        operations = {op.pk: op for op in InventoryOperation._base_manager.filter(live).exclude(pk=without)}
        lines = [line for line in InventoryLine._base_manager.filter(lot__item=item) if line.operation_id in operations]
    left = {}
    for location, lot in {(line.location_id, line.lot_id) for line in lines}:
        mine = [line for line in lines if (line.location_id, line.lot_id) == (location, lot)]
        listed = {line.operation_id: line.quantity for line in mine if line.kind == 'count'}
        at = {pk: (op.date, op.ordered_at, op.entered) for pk, op in operations.items()}
        counts, kilos = sorted((at[pk], pk) for pk, op in operations.items() if op.kind == 'count' and op.location_id == location), ZERO
        for index in range(len(counts) + 1):
            begins, ends = counts[index - 1][0] if index else None, counts[index][0] if index < len(counts) else None
            for line in sorted((line for line in mine if line.kind != 'count' and (begins is None or begins < at[line.operation_id])
                                and (ends is None or at[line.operation_id] < ends)),
                               key=lambda line: (at[line.operation_id][0], line.kind not in ARRIVALS, at[line.operation_id], line.pk)):
                kilos += line.quantity
                if line.kind not in ARRIVALS:
                    left[line.pk] = kilos
            if index < len(counts):
                kilos = listed.get(counts[index][1], ZERO)
    return left


def planned(today, need, lots, level, lead, cover):
    """What the feed plan says ahead of lots on hand ([(expiry day or None, kilos)]) and of what is eaten from today on (`need`, a
    list of kilos), read the other way round than the plan does: lot after lot, the one that expires first first, each filling the
    earliest days still empty up to its expiry. (the first day something is missing; the kilos to order so that `cover` days from
    the arrival after `lead` days are fed and `level` is there after them; the kilos missing before it arrives.)"""
    arrives, last = today + timedelta(days=lead), today + timedelta(days=lead + cover - 1)

    def eaten(until):
        empty, left = {day: kilos for index, kilos in enumerate(need) if (day := today + timedelta(days=index)) <= until}, ZERO
        for expiry, kilos in sorted(lots, key=lambda lot: lot[0] or date.max):
            for day in sorted(empty):
                if expiry is None or day <= expiry:
                    given = min(kilos, empty[day])
                    kilos, empty[day] = kilos - given, empty[day] - given
            if expiry is None or expiry > until:
                left += kilos
        return {day: kilos for day, kilos in empty.items() if kilos}, left

    missing, left = eaten(last)
    early = sum(kilos for day, kilos in missing.items() if day < arrives)
    short = sum(missing.values()) - early + max((level or ZERO) - left, ZERO)
    return min(eaten(today + timedelta(days=len(need)))[0], default=None), ceil(short), early
