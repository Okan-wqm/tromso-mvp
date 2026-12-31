"""The store's readers against its plain full reading (plain_store.py), on stores run at random for more than a year: two sites,
silos counted together, one by one, in part or never, lots delivered twice, expired, moved, written off, feedings with and without
a time, records dated back, voided and entered again. A reader that begins at a count, or adds up a day's feedings, must say what
the whole history says, to the gram.

    RANDOM_STORES=100-139 RANDOM_STORE_STEPS=400 scripts/test.sh inventory.tests.test_random_stores

runs stores 100 to 139 of 400 steps instead of the suite's few."""
import os
import random
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from time import perf_counter
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase

from core.testing import CLOCK
from farm.feeding import services as feeding_services
from farm.models import Feed, FeedingRecord, ProductionDepartment, Site, Supplier
from farm.tests.helpers import make_species, stock_fish
from farm.tests.test_random_farms import Differences, seeds
from farm.tests.test_stock import make_unit
from inventory import read, services
from inventory.models import InventoryItem, InventoryOperation, StorageLocation

from .plain_store import PlainBook

D, DAY, ZERO = Decimal, timedelta(days=1), Decimal(0)
STEPS = int(os.environ.get('RANDOM_STORE_STEPS') or 60)
EVERY = 14
GIVEN = tuple(seeds(os.environ.get('RANDOM_STORES')))
WINDOW = 31


class RandomStore:
    def __init__(self, seed, steps):
        self.rng, self.seed, self.steps, self.tally = random.Random(seed), seed, steps, Counter()
        self.now, self.gone, self.counted = datetime(2025, 3, 3, 9, 30, tzinfo=UTC), [], []

    def build(self):
        self.user = get_user_model().objects.create_superuser('store', 'store@example.com', 'x')
        self.sites = [Site.objects.create(name='Many silos', code='MS', timezone='Europe/Oslo'),
                      Site.objects.create(name='One store', code='OS', timezone='America/Santiago')]
        self.zone = {site.pk: ZoneInfo(site.timezone) for site in self.sites}
        self.mill = Supplier.objects.create(name='Feed mill', code='FM', supplies=['feed', 'transport'])
        self.places = [*(StorageLocation.objects.create(site=self.sites[0], name=f'Silo {n}', code=f'SI-{n}', kind='silo') for n in (1, 2, 3)),
                       StorageLocation.objects.create(site=self.sites[1], name='Store', code='ST-1', kind='warehouse')]
        self.never = self.places[2] if self.seed % 3 else None          # a silo nobody ever counts
        self.feeds = [Feed.objects.create(name=f'Pellet {n}', code=f'P-{n}', feed_type='grower', pellet_size_mm=D(n + 1))
                      for n in range(3)]                                 # the last is never delivered
        self.units, species = [], make_species(max_weight_ratio=None)
        for site in self.sites:
            hall = ProductionDepartment.objects.create(site=site, name='Hall', code=f'H-{site.code}')
            unit = make_unit(f'T-{site.code}', hall, max_density_kg_m3=D(300))
            stock_fish(self.user, unit, 9000, '1500', days_ago=20, species=species)
            self.units.append(unit)
        return self

    def today(self, site_id):
        return self.now.astimezone(self.zone[site_id]).date()

    def book(self, feed, also=None):
        return PlainBook(feed, InventoryItem.objects.filter(feed=feed).first(), also)

    def moment(self, site_id):
        """(a day in the window, a time of it that has been)."""
        rng, today = self.rng, self.today(site_id)
        day = today - DAY * rng.choice([0, 0, rng.randint(0, 5), rng.randint(0, WINDOW)])
        at = rng.choice([None, time(rng.randint(0, 23), rng.choice([0, 0, 15, 30]))])
        if at is not None and datetime.combine(day, at, tzinfo=self.zone[site_id]) > self.now:
            at = None
        return day, at

    def go(self, said, call):
        self.now += timedelta(milliseconds=1)                   # no two records are entered at the same moment
        try:
            with transaction.atomic():
                done = call()
        except ValidationError as refused:
            self.tally[f'{said} refused'] += 1
            return refused
        self.tally[f'{said} done'] += 1
        return done

    def step(self):
        rng = self.rng
        self.now += timedelta(hours=rng.uniform(0.1, 200))
        chance = rng.random()
        for most, what in ((.16, self.deliver), (.28, self.count), (.38, self.move), (.43, self.throw), (.52, self.void), (.58, self.again)):
            if chance < most:
                return what()
        return self.feed()

    def deliver(self, day_at=None, **again):
        rng, place = self.rng, self.rng.choice(self.places)
        day, at = day_at or self.moment(place.site_id)
        rows = [(rng.choice(self.feeds[:2]), rng.choice(['', 'A1', 'A2', 'B7', f'L{rng.randint(1, 99)}']),
                 rng.choice([None, day + DAY * rng.randint(5, 200)]), place, D(rng.randint(50, 9000)) / 10, None, '')]
        return self.go('delivery', lambda: services.receive(self.user, supplier=self.mill, day=day, lines=rows, at=at, **again))

    def count(self, day_at=None, places=None, **again):
        """One silo, or every one of its site on a day; some without what the book has right, some lots found."""
        rng = self.rng
        first = rng.choice([each for each in self.places if each != self.never])
        together = rng.random() < .4
        places = places or ([each for each in self.places if each.site_id == first.site_id and each != self.never] if together else [first])
        day, at = day_at or self.moment(places[0].site_id)
        self.counted.append((places[0].site_id, day))
        for place in places:
            zone, moment = self.zone[place.site_id], None
            if at is None:
                moment = self.now.replace(second=0, microsecond=0) if day == self.today(place.site_id) else None
            if at is None and moment is None:
                at = time(12)
            moment = moment or datetime.combine(day, at, tzinfo=zone)
            lines = []
            for feed in self.feeds[:2]:
                book = self.book(feed, also=(place.pk, day, moment))
                for lot, (kilos, _counted) in sorted(book.found('also').items(), key=lambda row: str(row[0])):
                    lines.append((book.lots[lot], rng.choice([kilos, kilos, ZERO, (kilos * rng.randint(60, 120) / 100).quantize(D('0.001'))])))
            found = [(self.feeds[1], f'F{rng.randint(1, 30)}', None, D(rng.randint(1, 300)))] if rng.random() < .15 else []
            self.go('count', lambda: services.count(self.user, location=place, day=day, lines=lines, found=found, at=at, **again))

    def _kilos(self, place, day):
        """A lot the book has in a place, and some kilos of it."""
        held = [(book.lots[lot], kilos) for feed in self.feeds[:2] for book in [self.book(feed)]
                for (where, lot), kilos in sorted(book.on_hand(lambda _site: day).items(), key=lambda row: str(row[0])) if where == place.pk]
        if not held:
            return None, None
        lot, kilos = self.rng.choice(held)
        return lot, max(D('0.001'), (kilos * self.rng.choice([100, self.rng.randint(1, 110)]) / 100).quantize(D('0.001')))

    def move(self, day_at=None, **again):
        source, target = self.rng.sample(self.places, 2)
        day, at = day_at or self.moment(source.site_id)
        lot, kilos = self._kilos(source, day)
        return lot and self.go('transfer', lambda: services.transfer(
            self.user, source=source, lot=lot, destination=target, day=day, quantity=kilos, at=at, **again))

    def throw(self, day_at=None, **again):
        place = self.rng.choice(self.places)
        day, at = day_at or self.moment(place.site_id)
        lot, kilos = self._kilos(place, day)
        return lot and self.go('write-off', lambda: services.write_off(
            self.user, location=place, lot=lot, day=day, quantity=kilos, reason='expired', at=at, **again))

    def feed(self):
        """A run of days fed, several meals a day; often about a day counted, before and after the count."""
        rng, unit = self.rng, self.rng.choice(self.units)
        site = unit.production_department.site_id
        day, _at = self.moment(site)
        counted = [each for where, each in self.counted[-6:] if where == site and self.today(site) - each < DAY * (WINDOW - 4)]
        if counted and rng.random() < .5:
            day = rng.choice(counted)
        feed = rng.choice([*self.feeds, *self.feeds[:2]])
        for back in reversed(range(rng.randint(1, 4))):
            for _meal in range(rng.choice([1, 1, 2, 3])):
                at, on = rng.choice([None, time(rng.randint(0, 23), rng.choice([0, 15, 30]))]), day - DAY * back
                self.go('feeding', lambda: feeding_services.record_feeding(
                    self.user, unit=unit, day=on, feed=feed, amount_kg=D(rng.randint(1, 60000)) / 1000, time=at, ack=True))

    def void(self):
        rng = self.rng
        begins = min(self.today(site.pk) for site in self.sites) - DAY * (WINDOW - 1)
        meals = list(FeedingRecord.objects.filter(date__gte=begins).order_by('created_at', 'pk'))
        found = [*InventoryOperation.objects.filter(date__gte=begins).order_by('entered'), *rng.sample(meals, min(5, len(meals)))]
        if found:
            record = rng.choice(found)
            meal = isinstance(record, FeedingRecord)
            done = self.go('void', lambda: (feeding_services.void_feeding if meal else services.void)(self.user, record, 'x'))
            if not isinstance(done, ValidationError):
                self.gone.append(record.pk)

    def again(self):
        """A voided record entered again in its place."""
        if not self.gone:
            return
        rng, pk = self.rng, self.gone.pop(self.rng.randrange(len(self.gone)))
        meal = FeedingRecord.all_objects.select_related('unit', 'feed').filter(pk=pk).first()
        if meal is not None:
            self.go('again', lambda: feeding_services.record_feeding(
                self.user, unit=meal.unit, day=meal.date, feed=meal.feed, amount_kg=D(rng.randint(1, 50000)) / 1000, time=meal.time,
                ack=True, replaces=meal))
            return
        stored = InventoryOperation.all_objects.get(pk=pk)
        place = stored.location or stored.lines.order_by('pk').first().location
        at = stored.ordered_at.astimezone(self.zone[place.site_id]).time()
        if stored.kind == 'count':
            self.count((stored.date, at), [place], replaces=stored)
        else:
            {'receipt': self.deliver, 'transfer': self.move, 'write_off': self.throw}[stored.kind]((stored.date, at), replaces=stored)


class Comparison:
    def __init__(self, store, found):
        self.store, self.found = store, found

    def everything(self):
        store, found = self.store, self.found
        books = {feed: store.book(feed) for feed in store.feeds}
        items = {feed.pk: InventoryItem.objects.filter(feed=feed).first() for feed in store.feeds}
        code = {place.pk: place.code for place in store.places}
        code.update({pk: f'{lot.number or lot.expiry_date}' for pk, lot in books[store.feeds[0]].lots.items()})

        def named(held):
            return {f'{code[place]} {code[lot]} {str(lot)[:4]}': kilos for (place, lot), kilos in held.items()}
        for back in (0, 1, store.rng.randint(1, WINDOW), store.rng.randint(1, WINDOW)):
            def day(site, back=back):
                return store.today(site) - DAY * back
            if back and day(store.sites[0].pk) != day(store.sites[1].pk):
                continue                                    # a day asked is one day of every site
            rows = read.buckets(day=day(store.sites[0].pk) if back else None)
            found.table(f'what each place holds, {back} days ago', named({(row.location.pk, row.lot.pk): row.quantity for row in rows}),
                        named({key: kilos for book in books.values() for key, kilos in book.on_hand(day).items()}))
        held = {feed: books[feed].on_hand(store.today) for feed in store.feeds}
        totals = defaultdict(lambda: ZERO)
        for feed, buckets in held.items():
            for (place, _lot), kilos in buckets.items():
                totals[(books[feed].places[place].site_id, feed.pk)] += kilos
        found.table('what a site has', read.site_stock(), dict(totals))
        self.overview(books, totals)
        for feed in store.feeds[:2]:
            if items[feed.pk] is None:
                continue
            for site in store.sites:
                got = {row.day: (row.arrived, row.left, row.fed, row.uncovered, row.expired_used, row.variance, row.closing)
                       for row in read.item_days(items[feed.pk], site)}
                want = books[feed].days(site.pk)
                found.table(f'the days of {feed.code} at {site.code}', {day: row for day, row in got.items() if any(row[:6])},
                            {day: row for day, row in want.items() if any(row[:6])})
        counts = list(InventoryOperation.objects.filter(kind='count').order_by('entered'))
        for rows in (counts, counts[-2:], counts[:1]):
            got = read.variances_of(rows)
            for count in rows:
                want = {lot: row for book in (books[feed] for feed in store.feeds[:2]) for lot, row in book.found(count.pk).items()}
                found.table(f'what a count of {count.date} found', {lot.pk: (book, counted) for lot, book, counted, _difference in got[count.pk]}, want)
        self.a_count_asked()

    def a_count_asked(self):
        """The book a count dialog begins from: just before a moment of a day in the window, and at a day's end."""
        store, found = self.store, self.found
        for place in store.places:
            day, at = store.moment(place.site_id)
            moment = datetime.combine(day, at or time(6), tzinfo=store.zone[place.site_id])
            books = [store.book(feed, also=(place.pk, day, moment)) for feed in store.feeds[:2]]
            found.table(f'the book of {place.code} before {moment}', {lot.pk: kilos for lot, kilos in read.book_at(place, day, moment)},
                        {lot: book for each in books for lot, (book, _counted) in each.found('also').items() if book})
            books = [store.book(feed) for feed in store.feeds[:2]]
            found.table(f'the book of {place.code} on {day}', {lot.pk: kilos for lot, kilos in read.book_at(place, day)},
                        {lot: kilos for each in books for (where, lot), kilos in each.on_hand(lambda _site: day).items() if where == place.pk})

    def overview(self, books, totals):
        store, found, got = self.store, self.found, read.overview()
        want, never = {}, {}
        for feed, book in books.items():
            for site in store.sites:
                today, key = store.today(site.pk), (site.pk, feed.pk)
                short = [(day, kilos) for day, where, kilos in book.short if where == site.pk and day >= today - DAY * WINDOW]
                row = (totals.get(key, ZERO), sum((kilos for _day, kilos in short), ZERO), min((day for day, _kilos in short), default=None),
                       sum((kilos for day, where, _bucket, kilos, expired in book.draws
                            if expired and where == site.pk and day >= today - DAY * WINDOW), ZERO),
                       sum((meal[3] for meal in book.meals if meal[2] == site.pk and today - DAY * 6 <= meal[0] <= today), ZERO))
                if book.lines or InventoryItem.objects.filter(feed=feed).exists():
                    want[key] = row
                elif row[1]:
                    never[key] = row[1:3]
        found.table('the overview', {
            (row.site.pk, row.item.feed_id): (row.on_hand, row.uncovered, row.uncovered_since, row.expired_used, row.fed_week)
            for row in got.site_items}, {key: row for key, row in want.items() if any(row) or key in {
                (row.site.pk, row.item.feed_id) for row in got.site_items}})
        found.table('fed and never delivered', {(row.site.pk, row.feed.pk): (row.kilos, row.since) for row in got.undelivered}, never)


class RandomStores:
    SEEDS, PART = (), 0

    def test_every_reader_says_what_the_whole_history_says(self):
        for seed in GIVEN[self.PART::2] if GIVEN else self.SEEDS:
            with self.subTest(store=seed), transaction.atomic():
                self.assertGreater(self.run_store(seed), STEPS)
                transaction.set_rollback(True)

    def run_store(self, seed):
        store, ids, compared, began = RandomStore(seed, STEPS), random.Random(f'ids {seed}'), 0, perf_counter()
        with mock.patch(CLOCK, side_effect=lambda: store.now), mock.patch(
                'uuid.uuid4', side_effect=lambda: uuid.UUID(int=ids.getrandbits(128), version=4)):
            store.build()
            for number in range(1, STEPS + 1):
                store.step()
                if number % EVERY == 0 or number == STEPS:
                    found = Differences(f'store {seed}, step {number}, {store.now:%d.%m.%Y %H:%M}')
                    Comparison(store, found).everything()
                    compared += found.compared
                    if found:
                        self.fail(f'Store {seed} (RANDOM_STORES={seed} RANDOM_STORE_STEPS={STEPS}): {len(found)} differences\n'
                                  + '\n'.join(found[:12]))
        if GIVEN:
            print(f'store {seed}: {STEPS} steps to {store.now:%d.%m.%Y}, {compared} figures, {perf_counter() - began:.0f} s, '
                  f'{dict(sorted(store.tally.items()))}')
        return compared


class StoresOne(RandomStores, TestCase):
    SEEDS = (1,)


class StoresTwo(RandomStores, TestCase):
    SEEDS = (2,)
    PART = 1
