"""The store is read from the counts its figures begin at, not from the farm's first day (the ten-year speed work): every
figure is the whole book's, on random stores (voids, entries out of order, two locations of a site, counted together, one
at a time or never, old counts, transfers between sites, feed given between two counts of one morning), and years of
feeding before a count of the whole site are not read at all."""
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from farm import withdrawal_gate
from farm.models import Feed, FeedingRecord, ProductionDepartment
from farm.models.site import zone_of
from farm.tests.test_stock import make_unit

from .. import read
from ..fold import NotRead, made_short
from ..models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation
from .helpers import StoreTestCase
from .whole import differences

D = Decimal


class RandomStore(StoreTestCase):
    DAYS = 45

    def setUp(self):
        super().setUp()
        self.starter = Feed.objects.create(name='Starter 2', code='ST-2', feed_type='grower', pellet_size_mm=D(2))
        self.places = {self.bergen: [self.store, self.silo], self.tromso: [self.far]}
        shore = ProductionDepartment.objects.create(site=self.tromso, name='Shore', code='SH')
        self.units = {self.bergen: make_unit('T-01', self.hall), self.tromso: make_unit('T-02', shore)}
        self.items = [InventoryItem.objects.create(feed=feed, unit='kg') for feed in (self.feed, self.starter)]

    def lots(self, chance):
        return [InventoryLot.objects.create(item=item, number=f'L{n}', expiry_date=chance.choice(
            [None, self.day(chance.randint(-60, 40))])) for item in self.items for n in range(3)]

    def moment(self, site, days_ago, clock):
        return datetime.combine(self.day(days_ago), clock, tzinfo=zone_of(site))

    def operation(self, kind, site, days_ago, clock, rows, *, location=None, voided=False, old=False):
        """An operation straight in the tables: its place in the day and its lines [(lot, location, kind, quantity)]."""
        operation = InventoryOperation.objects.create(
            kind=kind, date=self.day(days_ago), location=location, ordered_at=self.moment(site, days_ago, clock),
            supplier=self.mill if kind == 'receipt' else None, reason='damaged' if kind == 'write_off' else '',
            is_deleted=voided, void_reason='wrong' if voided else '', legacy=old, created_by=self.user)
        InventoryOperation.objects.filter(pk=operation.pk).update(created_at=operation.ordered_at + timedelta(seconds=30))
        InventoryLine.objects.bulk_create([InventoryLine(
            operation=operation, lot=lot, location=place, kind=line, quantity=quantity,
            pair=1 if line.startswith('transfer') else None) for lot, place, line, quantity in rows])
        return operation

    def feed_given(self, rows):
        """Feedings straight in the tables: [(site, feed, days ago, clock or None, kilos)]."""
        with withdrawal_gate.opened('test fixture: feedings straight in the database'):
            FeedingRecord.objects.bulk_create([FeedingRecord(
                unit=self.units[site], feed=feed, date=self.day(days_ago), time=clock, amount_kg=kilos, created_by=self.user)
                for site, feed, days_ago, clock, kilos in rows])
        with connection.cursor() as cursor:      # recorded on its day: a feeding without a time has its minute
            cursor.execute("UPDATE feeding_records SET created_at = (date + time '09:10') AT TIME ZONE 'UTC'")

    def random_store(self, chance, habit):
        """`habit`: how its sites count, 'together' (all of a site one morning), 'one by one', 'never' or 'anyhow'."""
        lots = self.lots(chance)

        def clock():
            return time(chance.randint(5, 20), chance.choice([0, 15, 30, 45]))
        fed = []
        for ago in range(self.DAYS, -1, -1):
            for site, places in self.places.items():
                for _n in range(chance.choice([0, 0, 1, 1, 2])):
                    lot, place = chance.choice(lots), chance.choice(places)
                    kilos, voided = D(chance.randint(1, 4000)) / 10, chance.random() < .15
                    kind = chance.choice(['receipt', 'receipt', 'write_off', 'transfer'])
                    if kind == 'receipt':
                        rows = [(lot, place, 'in', kilos)]
                    elif kind == 'write_off':
                        rows = [(lot, place, 'out', -kilos / 4)]
                    else:
                        to = chance.choice([each for some in self.places.values() for each in some if each != place])
                        rows = [(lot, place, 'transfer_out', -kilos / 4), (lot, to, 'transfer_in', kilos / 4)]
                    self.operation(kind, site, ago, clock(), rows, voided=voided)
                if habit == 'together':
                    counted = places if ago % 9 == 4 else []
                elif habit == 'one by one':
                    counted = [places[ago // 5 % len(places)]] if ago % 5 == 0 else []
                else:
                    counted = [place for place in places if habit == 'anyhow' and chance.random() < .12]
                for n, place in enumerate(counted):
                    found = [(lot, place, 'count', D(chance.randint(0, 1500)) / 10) for lot in lots if chance.random() < .6]
                    self.operation('count', site, ago, time(10, 15 * n) if chance.random() < .7 else clock(), found,
                                   location=place, voided=chance.random() < .1, old=chance.random() < .1)
                fed += [(site, chance.choice([self.feed, self.starter]), ago,
                         chance.choice([None, time(10, 5), clock(), clock()]), D(chance.randint(1, 900)) / 10)
                        for _n in range(chance.randint(0, 4))]
        self.feed_given(fed)


class SameFiguresTests(RandomStore):
    def test_every_figure_is_the_whole_books(self):
        for number, habit in enumerate(['together', 'one by one', 'never', 'anyhow'] * 6):
            chance = random.Random(4100 + number)
            with self.subTest(store=number, habit=habit), transaction.atomic():
                self.random_store(chance, habit)
                asked = [None, read.ended()] + [
                    {site.pk: self.day(chance.randint(0, self.DAYS)) for site in self.places} for _n in range(3)]
                wrong = {str(first): differences(first)[:5] for first in asked}
                transaction.set_rollback(True)
                self.assertEqual(wrong, dict.fromkeys(wrong, []))


class SameRefusalsTests(RandomStore):
    """A write is judged on the lines from the last counts before its day: the first departure it leaves short, and what was
    there, are the ones the whole ledger names (`fold.made_short`), for a write and for a void."""

    def test_the_first_departure_left_short_is_the_whole_ledgers(self):
        ids, judged = [item.pk for item in self.items], 0
        for number, habit in enumerate(['together', 'one by one', 'anyhow'] * 3):
            chance = random.Random(77 + number)
            with self.subTest(store=number, habit=habit), transaction.atomic():
                self.random_store(chance, habit)
                operations = chance.sample(list(InventoryOperation.objects.all()), 25)
                wrong = []
                for operation in operations:
                    said = []
                    for day in (None, operation.date):
                        lines, counts = read.physical_lines(ids, day=day)
                        without = ({item: [line for line in found if line.op.id != operation.pk] for item, found in lines.items()},
                                   [op for op in counts if op.id != operation.pk])
                        said.append([(short.line.id, short.available) if short else None for item in ids for short in (
                            made_short(lines.get(item, []), counts, without[0].get(item, []), without[1]),
                            made_short(without[0].get(item, []), without[1], lines.get(item, []), counts))])
                    judged += any(said[0])
                    if said[0] != said[1]:
                        wrong.append((operation.kind, operation.date, said))
                transaction.set_rollback(True)
                self.assertEqual(wrong, [])
        self.assertGreater(judged, 20)


class YearsBeforeTests(RandomStore):
    """What a page reads of a store counted whole once a month does not grow with the years before the count."""

    def rows(self, work):
        """How many rows the statements of `work` brought."""
        found = 0
        with CaptureQueriesContext(connection) as queries:
            work()
        for query in queries.captured_queries:
            with connection.cursor() as cursor:
                cursor.execute(query['sql'])
                found += len(cursor.fetchall()) if cursor.description else 0
        return found

    def month(self, ago):
        """A month of the store that ended `ago` days ago: a delivery, feedings each day, and the count of both locations."""
        lot = InventoryLot.objects.create(item=self.items[0], number=f'M{ago}', expiry_date=self.day(ago - 90))
        self.operation('receipt', self.bergen, ago + 27, time(8), [(lot, self.silo, 'in', D(500))])
        self.feed_given([(self.bergen, self.feed, ago + n, time(hour), D('2.5')) for n in range(1, 27) for hour in (9, 12, 15)])
        for place, held in ((self.store, []), (self.silo, [(lot, self.silo, 'count', D(300))])):
            self.operation('count', self.bergen, ago, time(7), held, location=place)

    def test_a_year_before_the_last_count_adds_no_row(self):
        self.month(45)
        works = {'overview': read.overview, 'stock': read.buckets, 'the variances of the last count': lambda: (
            read.variances_of(list(InventoryOperation.objects.filter(kind='count', date=self.day(45)))))}
        self.month(75)
        before = {name: self.rows(work) for name, work in works.items()}
        for months in range(4, 10):
            self.month(15 + 30 * months)
        self.assertEqual({name: self.rows(work) for name, work in works.items()}, before)
        self.assertEqual(differences(read.ended()), [])

    def test_a_silo_never_counted_and_empty_hides_no_count(self):
        """A location all of whose stock was moved out is known without a count: the feeding still begins at the others'."""
        old = InventoryLot.objects.create(item=self.items[0], number='OLD', expiry_date=None)
        self.operation('receipt', self.bergen, 200, time(8), [(old, self.store, 'in', D(100))])
        self.operation('transfer', self.bergen, 190, time(8), [(old, self.store, 'transfer_out', D(-100)),
                                                                (old, self.far, 'transfer_in', D(100))])
        lot = InventoryLot.objects.create(item=self.items[0], number='NEW', expiry_date=None)
        self.operation('receipt', self.bergen, 150, time(8), [(lot, self.silo, 'in', D(5000))])
        self.feed_given([(self.bergen, self.feed, ago, time(9), D(3)) for ago in range(149, 0, -1)])
        self.operation('count', self.bergen, 40, time(7), [(lot, self.silo, 'count', D(4000))], location=self.silo)
        book = read.folds_since(read.ended(), [self.items[0]])[self.items[0].pk]
        self.assertEqual(book.balance((self.silo.pk, lot.pk), self.today), D(4000) - 40 * 3)
        self.assertEqual({day for days, _totals in book.drawn[(self.silo.pk, lot.pk)].values() for day in days},
                         {self.day(ago) for ago in range(40, 0, -1)})

    def test_a_day_the_book_was_not_read_to_is_refused_not_answered(self):
        self.month(45)
        self.month(15)
        book = read.folds_since(read.ended(), [self.items[0]])[self.items[0].pk]
        bucket = next(iter(book.segments))
        self.assertEqual(book.balance(bucket, self.today), D(300))
        with self.assertRaises(NotRead):
            book.balance(bucket, self.day(1))
