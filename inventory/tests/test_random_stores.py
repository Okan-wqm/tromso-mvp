"""The store's readers against its plain full reading (plain_store.py), on stores run at random for more than a year: two sites,
silos counted together, one by one, in part or never, emptied, deleted and made again with the same code, lots delivered twice, expired,
without a number, moved, written off, feedings with and without a time, a medicine taken for a trial's tank, records dated back, voided
and entered again. A reader that begins at a count, or adds up a day's feedings, must say what the whole history says, to the gram, from
any day on and whoever looks; and a write is refused when the whole history leaves something short, not otherwise.

    RANDOM_STORES=100-139 RANDOM_STORE_STEPS=400 scripts/test.sh inventory.tests.test_random_stores

runs stores 100 to 139 of 400 steps instead of the suite's few."""
import os
import random
import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase

from core import sealing, softdelete
from core.testing import CLOCK
from experiments.models import Experiment, ExperimentGroup, Replicate, ReplicateUnit
from experiments.tests.world import area_perms, person
from farm import withdrawal_gate
from farm.feeding import services as feeding_services
from farm.models import Feed, FeedingRecord, Medicine, ProductionDepartment, Site, Supplier, Treatment
from farm.tests.helpers import make_species, stock_fish
from farm.tests.test_random_farms import Differences, seeds
from farm.tests.test_stock import make_unit
from inventory import feed_plan, read, services
from inventory.models import ACKS, InventoryItem, InventoryOperation, StorageLocation

from .plain_store import PlainBook, left_by_departures, planned

D, DAY, ZERO = Decimal, timedelta(days=1), Decimal(0)
STARTED = date(2025, 3, 3)
STEPS = int(os.environ.get('RANDOM_STORE_STEPS') or 60)
EVERY = 14
GIVEN = tuple(seeds(os.environ.get('RANDOM_STORES')))
WINDOW = 31


class RandomStore:
    def __init__(self, seed, steps):
        self.rng, self.seed, self.steps, self.tally = random.Random(seed), seed, steps, Counter()
        self.now, self.gone, self.counted = datetime.combine(STARTED, time(9, 30), tzinfo=UTC), [], []
        self.moments = []                                # (place, day, time) of the counts
        self.judged = []                                 # (what was written, refused as short, short plainly)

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
        self.medicine = Medicine.objects.create(name='Bath', kind='lice', administration='bath', active_substance='azamethiphos',
                                                lice_report_code='AZAMETHIPHOS')
        self.pharmacy = Supplier.objects.create(name='Pharmacy', code='PH', supplies=['medicines'])
        self.cabinet = StorageLocation.objects.create(site=self.sites[0], name='Cabinet', code='MC-1', kind='medicine_cabinet')
        self.products = [*self.feeds, self.medicine]
        self.begin_trial(species)
        self.outsider = person('outsider', *area_perms(exclude_apps=('experiments',)))      # reads the store, never the trial
        return self

    def begin_trial(self, species):
        """A tank in confidential work, whose treatments take their medicine from the farm's cabinet."""
        self.tank, today = make_unit('T-X', self.units[0].production_department, max_density_kg_m3=D(300)), self.today(self.sites[0].pk)
        stock_fish(self.user, self.tank, 900, '150', days_ago=20, species=species)
        experiment = Experiment.objects.create(code='E-2025-001', name='Diet trial', site=self.sites[0], species=species, duration_days=900,
                                               starts_on=today, hypothesis='x', primary_endpoint='bfcr')
        replicate = Replicate.objects.create(group=ExperimentGroup.objects.create(experiment=experiment, name='Group'), number=1)
        ReplicateUnit.objects.create(replicate=replicate, unit=self.tank, from_on=today, until_on=today + DAY * 900)
        Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual', allocation_note='x')

    def today(self, site_id):
        return self.now.astimezone(self.zone[site_id]).date()

    def item(self, product):
        return InventoryItem.objects.filter(**{'medicine' if product == self.medicine else 'feed': product}).first()

    def book(self, product, also=None):
        return PlainBook(None if product == self.medicine else product, self.item(product), also)

    def moment(self, site_id, rng=None):
        """(a day in the window, often one something was counted on, a time of it that has been)."""
        rng, today = rng or self.rng, self.today(site_id)
        day = today - DAY * rng.choice([0, 0, rng.randint(0, 5), rng.randint(0, WINDOW)])
        counted = [each for where, each in self.counted[-6:] if where == site_id and today - each <= DAY * WINDOW]
        if counted and rng.random() < .35:
            day = rng.choice(counted)
        at = rng.choice([None, time(rng.randint(0, 23), rng.choice([0, 0, 15, 30]))])
        if at is not None and datetime.combine(day, at, tzinfo=self.zone[site_id]) > self.now:
            at = None
        return day, at

    def before_a_count(self, place, day_at):
        """A place and a moment of what leaves it: now and then just before a count of the last weeks, whose day it then shares."""
        rng = self.rng
        recent = [(each, day, at) for each, day, at in self.moments[-8:] if at.hour and each in (*self.places, self.cabinet)
                  and self.today(each.site_id) - day < DAY * WINDOW]
        if day_at is None and recent and rng.random() < .4:
            place, day, at = rng.choice(recent)
            return place, (day, time(rng.randint(0, at.hour - 1), 30))
        return place, day_at or self.moment(place.site_id)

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
        for most, what in ((.17, self.deliver), (.29, self.count), (.38, self.move), (.43, self.throw), (.52, self.void), (.58, self.again),
                           (.64, self.take), (.67, self.renew)):
            if chance < most:
                return what()
        return self.feed()

    def deliver(self, day_at=None, **again):
        rng, place = self.rng, self.rng.choice(self.places)
        day, at = day_at or self.moment(place.site_id)
        if rng.random() < .2:
            place, number = self.cabinet, rng.choice(['M1', 'M2', f'M{rng.randint(3, 9)}'])
            rows = [(self.medicine, number, day + DAY * rng.randint(20, 300), place, D(rng.randint(50, 900)) / 10, None, '')]
            return self.go('delivery', lambda: services.receive(self.user, supplier=self.pharmacy, day=day, lines=rows, at=at,
                                                                units={self.medicine: 'kg'}, acks=ACKS, **again))
        rows = [(rng.choice(self.feeds[:2]), rng.choice(['', 'A1', 'A2', 'B7', f'L{rng.randint(1, 99)}']),
                 rng.choice([None, day + DAY * rng.randint(5, 200)]), place, D(rng.randint(50, 9000)) / 10, None, '')]
        return self.go('delivery', lambda: services.receive(self.user, supplier=self.mill, day=day, lines=rows, at=at, **again))

    def count(self, day_at=None, places=None, empty=False, **again):
        """One silo, or every one of its site on a day; some without what the book has right, some lots found. `empty`: nothing left."""
        rng = self.rng
        first = rng.choice([each for each in [*self.places, self.cabinet] if each != self.never])
        together = rng.random() < .4
        places = places or ([each for each in [*self.places, self.cabinet] if each.site_id == first.site_id and each != self.never] if together else [first])
        day, at = day_at or self.moment(places[0].site_id)
        self.counted.append((places[0].site_id, day))
        for place in places:
            zone, moment = self.zone[place.site_id], None
            if at is None:
                moment = self.now.replace(second=0, microsecond=0) if day == self.today(place.site_id) else None
            if at is None and moment is None:
                at = time(12)
            moment = moment or datetime.combine(day, at, tzinfo=zone)
            self.moments.append((place, day, moment.astimezone(zone).time()))
            lines = []
            for product in (*self.feeds[:2], self.medicine):
                book = self.book(product, also=(place.pk, day, moment))
                for lot, (kilos, _counted) in sorted(book.found('also').items(), key=lambda row: str(row[0])):
                    lines.append((book.lots[lot], ZERO if empty else rng.choice([kilos, kilos, ZERO, (kilos * rng.randint(60, 120) / 100).quantize(D('0.001'))])))
            found = [(self.feeds[1], f'F{rng.randint(1, 30)}', None, D(rng.randint(1, 300)))] if rng.random() < .15 and not empty and place != self.cabinet else []
            self.go('count', lambda: services.count(self.user, location=place, day=day, lines=lines, found=found, at=at, **again))

    def renew(self):
        """A silo emptied, deleted and made again with the same code and name: two of one code in the book."""
        place = self.rng.choice(self.places)
        if self.rng.random() < .8:
            self.count((self.today(place.site_id), None), [place], empty=True)
        plan = softdelete.plan_delete(place)
        if plan.blockers:
            self.tally['deleted refused'] += 1
            return
        self.go('deleted', lambda: softdelete.execute(plan, self.user))
        again = StorageLocation.objects.create(site=place.site, name=place.name, code=place.code, kind=place.kind)
        self.places[self.places.index(place)] = again
        self.never = again if self.never == place else self.never

    def take(self, day_at=None, **again):
        """Medicine taken from the cabinet for a treatment of the trial's tank."""
        day, at = day_at or self.moment(self.cabinet.site_id)
        lot, kilos = self._kilos(self.cabinet, day)
        if lot is None:
            return
        if again:
            treatment = Treatment.objects.get(draws__operation=again['replaces'])
        else:
            with withdrawal_gate.opened('test fixture: a course straight in the database, the store is what is tested'):
                treatment = Treatment.objects.create(method='bath', medicine=self.medicine, medicine_source='store', reason='sea_lice',
                                                     start_date=day, end_date=day)
                treatment.units.set([self.tank])
        return self.go('taking', lambda: services.draw_for_treatment(
            self.user, treatment=treatment, location=self.cabinet, lot=lot, day=day, quantity=kilos, at=at,
            acks=(*ACKS, services.DOSE_ACK), **again))

    def judge(self, real):
        """The services' own check of a write, and what the whole history says of it."""
        def check(item_ids, day, new_op_id=None, removed_op_id=None):
            short = False
            for item in InventoryItem.objects.filter(pk__in=item_ids):
                after, before = left_by_departures(item), left_by_departures(item, new_op_id, removed_op_id)
                short |= any(kilos < min(before.get(line, ZERO), ZERO) for line, kilos in after.items())
            said = f'the {"void" if removed_op_id else "record"} of {day}'
            try:
                real(item_ids, day, new_op_id=new_op_id, removed_op_id=removed_op_id)
            except ValidationError as error:
                self.judged.append((said, 'is deleted and would hold stock' not in str(error), short))
                raise
            self.judged.append((said, False, short))
        return check

    def _kilos(self, place, day):
        """A lot the book has in a place, and some kilos of it."""
        products = [self.medicine] if place == self.cabinet else self.feeds[:2]
        held = [(book.lots[lot], kilos) for product in products for book in [self.book(product)]
                for (where, lot), kilos in sorted(book.on_hand(lambda _site: day).items(), key=lambda row: str(row[0])) if where == place.pk]
        if not held:
            return None, None
        lot, kilos = self.rng.choice(held)
        return lot, max(D('0.001'), (kilos * self.rng.choice([100, self.rng.randint(1, 110), self.rng.randint(1, 250)]) / 100).quantize(D('0.001')))

    def move(self, day_at=None, **again):
        source, (day, at) = self.before_a_count(self.rng.choice(self.places), day_at)
        if source == self.cabinet:
            return None
        target = self.rng.choice([each for each in self.places if each != source])
        lot, kilos = self._kilos(source, day)
        return lot and self.go('transfer', lambda: services.transfer(
            self.user, source=source, lot=lot, destination=target, day=day, quantity=kilos, at=at, **again))

    def throw(self, day_at=None, **again):
        place, (day, at) = self.before_a_count(self.rng.choice([*self.places, self.cabinet]), day_at)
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
        rng, pk = self.rng, self.gone.pop(-self.rng.randint(1, min(3, len(self.gone))))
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
            {'receipt': self.deliver, 'transfer': self.move, 'write_off': self.throw, 'issue': self.take}[stored.kind]((stored.date, at), replaces=stored)


class Comparison:
    def __init__(self, store, found, number):
        self.store, self.found = store, found
        self.rng = random.Random(f'asked {store.seed} {number}')     # its own dice: what is asked does not change what becomes of the store
        self.books = {product: store.book(product) for product in store.products}
        self.items = {product: store.item(product) for product in store.products}
        some = self.books[store.feeds[0]]
        self.code = {pk: f'{place.code} {str(pk)[:4]}' for pk, place in some.places.items()}
        self.code.update({pk: f'{lot.number or lot.expiry_date} {str(pk)[:4]}' for pk, lot in some.lots.items()})

    def everything(self):
        store, books = self.store, self.books
        self.holding()
        held = {feed: books[feed].on_hand(store.today) for feed in store.feeds}
        totals = defaultdict(lambda: ZERO)
        for feed, buckets in held.items():
            for (place, _lot), kilos in buckets.items():
                totals[(books[feed].places[place].site_id, feed.pk)] += kilos
        self.found.table('what a site has', read.site_stock(), dict(totals))
        self.ahead(held)
        self.overview(books, totals)
        for product, item in self.items.items():
            for site in store.sites if item is not None else ():
                got = {row.day: (row.arrived, row.left, row.fed, row.uncovered, row.expired_used, row.variance, row.closing)
                       for row in read.item_days(item, site)}
                want = books[product].days(site.pk)
                self.found.table(f'the days of {product.name} at {site.code}', {day: row for day, row in got.items() if any(row[:6])},
                                 {day: row for day, row in want.items() if any(row[:6])})
        self.counted()
        self.a_count_asked()
        for _once in range(3):
            self.from_a_day()
        with sealing.as_viewer(store.outsider):                 # the store is the farm's: its figures count what is hidden
            self.found.where += ', an outsider'
            self.holding()
            self.found.table('what a site has', read.site_stock(), dict(totals))
            self.ahead(held)
            self.counted()
            self.a_count_asked()
            self.from_a_day()

    def ahead(self, held):
        """The lots of each site as the feed plan reads them, and what it says of them for made-up days ahead: when they are eaten
        without those that expire first, and how much to order."""
        lots = defaultdict(lambda: defaultdict(lambda: ZERO))
        for feed, buckets in held.items():
            book = self.books[feed]
            for (place, lot), kilos in buckets.items():
                if kilos:
                    lots[(book.places[place].site_id, feed.pk)][lot] += kilos
        want = {(site, feed.pk): [(self.books[feed].lots[lot].expiry_date, kilos) for lot, kilos in lots[(site, feed.pk)].items()]
                for site, pk in list(lots) for feed in self.store.feeds if feed.pk == pk}
        order = lambda lot: (lot[0] is None, lot[0] or STARTED, lot[1])   # noqa: E731
        got = read.site_lots()
        self.found.table('the lots of a site', {key: sorted(found, key=order) for key, found in got.items()},
                         {key: sorted(found, key=order) for key, found in want.items()})
        rng = random.Random(f'ahead {self.store.seed} {self.found.where}')      # dice of its own, as `self.rng` is the others'
        for (site, feed), here in want.items():
            today = self.store.today(site)
            need = [D(rng.randint(0, 400)) / 10 for _day in range(rng.randint(1, 40))] + [D(1)]
            level, lead, cover = rng.choice((None, D(rng.randint(1, 300)))), rng.randint(0, 9), rng.randint(1, 45)
            line = feed_plan.Line(None, Feed(lead_time_days=lead), today, sum((kilos for _expiry, kilos in here), ZERO), True, level,
                                  tuple(feed_plan.Day(today + DAY * index, kilos, ZERO) for index, kilos in enumerate(need)),
                                  lots=tuple(got.get((site, feed), ())), cover_days=cover)
            said = line.to_order
            self.found.same(f'eaten and ordered, {need} a day, {level}, {lead}, {cover}', (line.usable_runs_out, said.kg, said.missing_kg),
                            planned(today, need, here, level, lead, cover))

    def holding(self):
        """What each place holds today, and at the end of a day of the window and of any day before."""
        store, rng = self.store, self.rng
        begun = (store.now.date() - STARTED).days
        for back in (0, 1, rng.randint(1, WINDOW), rng.randint(1, begun + 2)):
            def day(site, back=back):
                return store.today(site) - DAY * back
            if back and day(store.sites[0].pk) != day(store.sites[1].pk):
                continue                                    # a day asked is one day of every site
            rows = read.buckets(day=day(store.sites[0].pk) if back else None)
            self.found.table(f'what each place holds, {back} days ago', self.named({(row.location.pk, row.lot.pk): row.quantity for row in rows}),
                             self.named({key: kilos for book in self.books.values() for key, kilos in book.on_hand(day).items()}))

    def named(self, held):
        return {f'{self.code[place]} {self.code[lot]}': kilos for (place, lot), kilos in held.items()}

    def counted(self):
        counts = list(InventoryOperation.objects.filter(kind='count').order_by('entered'))
        for rows in (counts, counts[-2:], counts[:1], self.rng.sample(counts, min(1, len(counts)))):
            got = read.variances_of(rows)
            for count in rows:
                want = {lot: row for book in self.books.values() for lot, row in book.found(count.pk).items()}
                self.found.table(f'what a count of {count.date} found', {lot.pk: (book, counted) for lot, book, counted, _difference in got[count.pk]}, want)

    def from_a_day(self):
        """The books asked from a day on, another at each site, of every item or of some: each day's balances from the eve on, and all
        that happened since; the whole book now and then."""
        store, rng, found = self.store, self.rng, self.found
        stocked = {item.pk: product for product, item in self.items.items() if item is not None}
        since = None if rng.random() < .1 else {site.pk: store.today(site.pk) + DAY - DAY * rng.choice([
            0, rng.randint(1, WINDOW), rng.randint(1, (store.now.date() - STARTED).days + 3)]) for site in store.sites}
        some = None if rng.random() < .5 or not stocked else rng.sample(sorted(stocked, key=str), rng.randint(1, len(stocked)))
        got = read.folds_since(since, None if some is None else InventoryItem.objects.filter(pk__in=some))
        found.same('the items asked', set(got), set(stocked if some is None else some))
        for item, book in got.items():
            plain = self.books[stocked[item]]
            for site in store.sites:
                first, today = since[site.pk] if since else STARTED - DAY * 40, store.today(site.pk)
                said = f'{stocked[item].name} at {site.code} from {first} on'
                asked = {first - DAY, first, today, *(first + DAY * rng.randint(0, max((today - first).days, 0)) for _once in range(4))}
                here = [key for key in {*plain.stretches, *book.segments} if plain.places[key[0]].site_id == site.pk]
                for day in sorted(asked):
                    found.table(f'{said}: what is there on {day}', self.named({key: kilos for key in here if (kilos := book.balance(key, day))}),
                                self.named({key: kilos for key in here if key in plain.stretches and (kilos := plain.holds(key, day))}))
                drawn, short = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
                for draw in book.draws:
                    if draw.site == site.pk:
                        drawn[(draw.expired, draw.bucket, draw.day)] += draw.kg
                for where, day, kilos in book.uncovered:
                    if where == site.pk:
                        short[day] += kilos
                want = plain.what(first, site.pk)
                found.table(f'{said}: what was drawn', dict(drawn), want[0])
                found.table(f'{said}: what was short', dict(short), want[1])
                found.table(f'{said}: what the counts found', {
                    (each.op.id, each.bucket[1]): (each.book, each.counted) for each in book.variances
                    if plain.places[each.op.location].site_id == site.pk and (each.book or each.counted)}, want[2])

    def a_count_asked(self):
        """The book a count dialog begins from: just before a moment of a day in the window, and at a day's end."""
        store, found = self.store, self.found
        for place in (*store.places, store.cabinet):
            day, at = store.moment(place.site_id, self.rng)
            moment = datetime.combine(day, at or time(6), tzinfo=store.zone[place.site_id])
            books = [store.book(product, also=(place.pk, day, moment)) for product in store.products]
            found.table(f'the book of {place.code} before {moment}', {lot.pk: kilos for lot, kilos in read.book_at(place, day, moment)},
                        {lot: book for each in books for lot, (book, _counted) in each.found('also').items() if book})
            found.table(f'the book of {place.code} on {day}', {lot.pk: kilos for lot, kilos in read.book_at(place, day)},
                        {lot: kilos for each in self.books.values() for (where, lot), kilos in each.on_hand(lambda _site: day).items()
                         if where == place.pk})

    def overview(self, books, totals):
        store, found, got = self.store, self.found, read.overview()
        want, never = {}, {}
        for feed, book in ((feed, books[feed]) for feed in store.feeds):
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
            for row in got.site_items if row.item.feed_id}, {key: row for key, row in want.items() if any(row) or key in {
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
        with mock.patch(CLOCK, side_effect=lambda: store.now), mock.patch.object(
                uuid, 'os', SimpleNamespace(urandom=ids.randbytes)):
            store.build()
            for number in range(1, STEPS + 1):
                store.judged, found = [], Differences(f'store {seed}, step {number}')
                with mock.patch.object(services, '_check_timeline', store.judge(services._check_timeline)):
                    store.step()
                for said, refused, short in store.judged:
                    found.same(f'whether {said} is refused as short', refused, short)
                store.tally['judged short'] += sum(short for _said, _refused, short in store.judged)
                found.where += f', {store.now:%d.%m.%Y %H:%M}'
                if number % EVERY == 0 or number == STEPS:
                    Comparison(store, found, number).everything()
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
