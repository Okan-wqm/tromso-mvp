"""The store's book without a database (inventory/fold.py), with worked numbers: first expired first out over
two lots, expired lots last, feeding beyond the book and what fixes it, departures before the feeding's
estimate, a count at its time in its day, a whole-location count, a transfer between sites."""
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from django.test import SimpleTestCase

from ..fold import Draw, Folded, Line, Lot, Op, Place, physical

D = Decimal


def nov(day):
    return date(2026, 11, day)


class Ledger:
    """Builds the fold's rows: operations in the order written, lines, lots and two sites' places."""

    def __init__(self):
        self.lines, self.counts, self.seq = [], [], 0
        self.places = {'WH': Place('WH', 'S1', 'WH-1'), 'SILO': Place('SILO', 'S1', 'SI-1'),
                       'FAR': Place('FAR', 'S2', 'FA-1')}
        self.lots = {'A': Lot('A', 'A-100', nov(20)), 'B': Lot('B', 'B-200', nov(10)), 'N': Lot('N', '', None)}

    def op(self, kind, day, location=None):
        self.seq += 1
        return Op(f'op{self.seq}', kind, day, self.seq, location)

    def line(self, op, kind, quantity, lot='A', location='WH'):
        self.lines.append(Line(len(self.lines) + 1, op, lot, location, kind, D(quantity)))

    def receive(self, day, quantity, lot='A', location='WH'):
        self.line(self.op('receipt', day), 'in', quantity, lot, location)

    def out(self, day, quantity, lot='A', location='WH', kind='write_off'):
        self.line(self.op(kind, day), 'out', -D(quantity), lot, location)

    def transfer(self, day, quantity, lot='A', source='WH', destination='SILO'):
        op = self.op('transfer', day)
        self.line(op, 'transfer_out', -D(quantity), lot, source)
        self.line(op, 'transfer_in', quantity, lot, destination)

    def count(self, day, location, found):
        op = self.op('count', day, location)
        self.counts.append(op)
        for lot, quantity in found.items():
            self.line(op, 'count', quantity, lot, location)
        return op

    def fold(self, feeding=None):
        return Folded(self.lines, self.counts, {key: D(value) for key, value in (feeding or {}).items()}, self.lots,
                      self.places)


class FoldTests(SimpleTestCase):
    def test_feeding_draws_first_expired_first_out_across_two_lots(self):
        ledger = Ledger()
        ledger.receive(nov(1), 500, 'A')          # expires 20 Nov
        ledger.receive(nov(1), 300, 'B')          # expires 10 Nov: drawn first
        fold = ledger.fold({('S1', nov(3)): 400})
        self.assertEqual([(draw.bucket, draw.kg) for draw in fold.draws], [(('WH', 'B'), 300), (('WH', 'A'), 100)])
        self.assertEqual(fold.on_hand(nov(3)), {('WH', 'A'): 400})
        self.assertEqual(fold.balance(('WH', 'A'), nov(2)), 500)     # the day before the feeding
        self.assertEqual(fold.uncovered, [])

    def test_expired_lots_come_last_and_are_reported(self):
        ledger = Ledger()
        ledger.receive(nov(1), 300, 'B')          # expires 10 Nov
        ledger.receive(nov(1), 100, 'A')          # expires 20 Nov
        fold = ledger.fold({('S1', nov(12)): 250})
        self.assertEqual([(draw.bucket[1], draw.kg, draw.expired) for draw in fold.draws],
                         [('A', 100, False), ('B', 150, True)])
        self.assertEqual(fold.on_hand(nov(12)), {('WH', 'B'): 150})

    def test_a_lot_without_an_expiry_is_drawn_after_those_with_one(self):
        ledger = Ledger()
        ledger.receive(nov(1), 100, 'N')
        ledger.receive(nov(2), 100, 'A')
        fold = ledger.fold({('S1', nov(3)): 150})
        self.assertEqual([(draw.bucket[1], draw.kg) for draw in fold.draws], [('A', 100), ('N', 50)])

    def test_feeding_beyond_the_book_is_uncovered_and_no_later_delivery_fills_it(self):
        ledger = Ledger()
        ledger.receive(nov(1), 1000)
        ledger.receive(nov(5), 500, 'B')          # after the shortfall: it does not cover it (owner decision Q-S1)
        fold = ledger.fold({('S1', nov(2)): 700, ('S1', nov(3)): 500})
        self.assertEqual(fold.uncovered, [('S1', nov(3), D(200))])
        self.assertEqual(fold.on_hand(nov(5)), {('WH', 'B'): 500})

    def test_the_missing_delivery_recorded_on_its_day_covers_the_feeding(self):
        ledger = Ledger()
        ledger.receive(nov(1), 1000)
        ledger.receive(nov(3), 400, 'B')          # the delivery that was missing, backdated to its day
        fold = ledger.fold({('S1', nov(2)): 700, ('S1', nov(3)): 500})
        self.assertEqual(fold.uncovered, [])
        # 2 Nov: 700 of A (B not there yet); 3 Nov: all 400 of B (10 Nov) first, then 100 of A.
        self.assertEqual(fold.on_hand(nov(3)), {('WH', 'A'): 200})

    def test_a_departure_keeps_what_it_needs_and_the_feeding_takes_only_the_rest(self):
        ledger = Ledger()
        ledger.receive(nov(1), 1000)
        ledger.transfer(nov(3), 500, destination='FAR')      # to the other site, recorded after the feeding's day
        self.assertIsNone(physical(ledger.lines))
        fold = ledger.fold({('S1', nov(2)): 800})
        self.assertEqual([draw.kg for draw in fold.draws], [500])
        self.assertEqual(fold.uncovered, [('S1', nov(2), D(300))])
        self.assertEqual(fold.balance(('WH', 'A'), nov(2)), 500)
        self.assertEqual(fold.balance(('WH', 'A'), nov(3)), 0)
        self.assertEqual(fold.balance(('FAR', 'A'), nov(3)), 500)

    def test_a_count_sets_the_end_of_its_day_and_its_variance_is_against_the_book_with_that_days_feeding(self):
        ledger = Ledger()
        ledger.receive(nov(1), 1000)
        count = ledger.count(nov(3), 'WH', {'A': 750})
        fold = ledger.fold({('S1', nov(2)): 200, ('S1', nov(3)): 30, ('S1', nov(4)): 50})
        variance = next(item for item in fold.variances if item.op == count)
        self.assertEqual((variance.book, variance.counted, variance.difference), (770, 750, -20))
        self.assertEqual(fold.balance(('WH', 'A'), nov(3)), 750)
        self.assertEqual(fold.balance(('WH', 'A'), nov(4)), 700)

    def test_a_count_counts_the_whole_location(self):
        ledger = Ledger()
        ledger.receive(nov(1), 300, 'A')
        ledger.receive(nov(1), 200, 'B')
        ledger.receive(nov(1), 100, 'B', location='SILO')
        ledger.count(nov(4), 'WH', {'A': 280})               # B was not found in WH: 0
        fold = ledger.fold()
        self.assertEqual(fold.on_hand(nov(4)), {('WH', 'A'): 280, ('SILO', 'B'): 100})
        self.assertEqual(sorted((item.bucket[1], item.difference) for item in fold.variances), [('A', -20), ('B', -200)])

    def test_a_departure_below_the_physical_book_is_found_also_later(self):
        ledger = Ledger()
        ledger.receive(nov(1), 100)
        ledger.out(nov(5), 80)
        ledger.out(nov(3), 30)       # entered later, dated before: 100 − 30 − 80 < 0 on 5 Nov
        shortfall = physical(ledger.lines)
        self.assertEqual((shortfall.line.op.day, shortfall.available), (nov(5), 70))

    def test_feeding_never_counts_in_the_physical_check(self):
        ledger = Ledger()
        ledger.receive(nov(1), 100)
        ledger.out(nov(3), 100)
        self.assertIsNone(physical(ledger.lines))
        fold = ledger.fold({('S1', nov(2)): 60})
        self.assertEqual(fold.uncovered, [('S1', nov(2), D(60))])    # the write-off needs all of it
        self.assertEqual(fold.on_hand(nov(3)), {})

    def test_a_site_draws_only_its_own_locations(self):
        ledger = Ledger()
        ledger.receive(nov(1), 400, location='FAR')
        ledger.transfer(nov(4), 100, source='FAR', destination='WH')
        fold = ledger.fold({('S1', nov(3)): 50, ('S1', nov(5)): 50})
        self.assertEqual(fold.uncovered, [('S1', nov(3), D(50))])
        self.assertEqual(fold.on_hand(nov(5)), {('FAR', 'A'): 300, ('WH', 'A'): 50})

    def test_lines_entered_after_a_same_day_count_come_after_it(self):
        # 5-G3 (REVIEW-04-05, F2): folded before the day's count, a transfer entered after it was undone by the count at
        # its source and kept at its destination: 400 kg made, the variance −30 read as +370.
        ledger = Ledger()
        ledger.receive(nov(1), 500)
        count = ledger.count(nov(4), 'WH', {'A': 470})
        ledger.transfer(nov(4), 400)
        self.assertIsNone(physical(ledger.lines, ledger.counts))
        fold = ledger.fold()
        variance = next(item for item in fold.variances if item.op == count)
        self.assertEqual((variance.book, variance.counted, variance.difference), (500, 470, -30))
        self.assertEqual(fold.on_hand(nov(4)), {('WH', 'A'): 70, ('SILO', 'A'): 400})

    def test_a_lot_a_count_found_may_leave_the_same_day(self):
        ledger = Ledger()
        ledger.receive(nov(1), 100, 'A')
        ledger.count(nov(4), 'WH', {'A': 100, 'B': 20})       # lot B, not in the book there, found
        ledger.out(nov(4), 20, 'B')                           # written off after the count, the same day
        self.assertIsNone(physical(ledger.lines, ledger.counts))
        self.assertEqual(ledger.fold().on_hand(nov(4)), {('WH', 'A'): 100})

    def test_lines_entered_before_a_same_day_count_are_in_its_book(self):
        ledger = Ledger()
        ledger.receive(nov(1), 500)
        ledger.out(nov(4), 100)
        count = ledger.count(nov(4), 'WH', {'A': 390})
        fold = ledger.fold()
        variance = next(item for item in fold.variances if item.op == count)
        self.assertEqual((variance.book, variance.difference), (400, -10))
        self.assertEqual(fold.on_hand(nov(4)), {('WH', 'A'): 390})

    def test_a_count_cuts_only_the_lines_of_its_own_location(self):
        # A count of the silo moves no line of the store: a write-off from WH-1 entered before it stays covered by a
        # delivery into WH-1 entered after it, the same day (arrivals before departures, as on a day with no count).
        ledger = Ledger()
        ledger.receive(nov(1), 100)
        ledger.receive(nov(1), 50, location='SILO')
        ledger.out(nov(4), 120)                                  # WH-1 holds 100 until the delivery below
        count = ledger.count(nov(4), 'SILO', {'A': 45})
        ledger.receive(nov(4), 30)                               # WH-1, entered after the silo's count
        self.assertIsNone(physical(ledger.lines, ledger.counts))
        fold = ledger.fold()
        self.assertEqual(fold.on_hand(nov(4)), {('WH', 'A'): 10, ('SILO', 'A'): 45})
        self.assertEqual([(item.bucket, item.difference) for item in fold.variances if item.op == count],
                         [(('SILO', 'A'), -5)])


class OldLedgerTests(SimpleTestCase):
    """The release never rewrites history (the coordinator's call on REVIEW-3 of core-fixes-3): rows written before
    inventory 0003, placed by 0004's `order_existing`, and feeding recorded before it (no time: before its day's counts),
    fold exactly as main read them (`legacy`): on random ledgers, every bucket's balance on every day, every count's
    variance, the feeding drawn and left uncovered, the first shortfall."""

    def test_random_old_ledgers_read_as_main_read_them(self):
        import random
        from datetime import datetime, timedelta
        from importlib import import_module
        from zoneinfo import ZoneInfo
        placing = import_module('inventory.migrations.0004_place_existing').order_existing
        zone, rng = ZoneInfo('Europe/Oslo'), random.Random(20261211)
        places = {'WH': Place('WH', 'S1', 'WH-1'), 'SILO': Place('SILO', 'S1', 'SI-1'), 'FAR': Place('FAR', 'S2', 'FA-1')}
        lots = {'A': Lot('A', 'A-1', nov(28)), 'B': Lot('B', 'B-1', nov(25))}
        for ledger in range(3000):
            ops, raw = [], []
            typed = datetime(2026, 11, 1, 8, tzinfo=zone)
            for number in range(rng.randint(1, 14)):
                day = nov(rng.randint(10, 15))
                kind = rng.choice(['receipt', 'receipt', 'issue', 'transfer', 'count'])
                typed += timedelta(minutes=rng.randint(0, 3000))
                ops.append((f'L{ledger}-{number}', day, kind, typed))
            placed = placing([(pk, day, kind == 'count', created) for pk, day, kind, created in ops], zone)
            lines, counts, line_id = [], [], 0
            for pk, day, kind, created in ops:
                at, entered = placed[pk]
                location = rng.choice(list(places))
                op = Op(pk, kind, day, (at, entered), location if kind == 'count' else None, created)
                raw.append(op)
                lot = rng.choice(list(lots))
                quantity = D(rng.randint(1, 60) * 10)
                if kind == 'count':
                    counts.append(op)
                    for counted in rng.sample(list(lots), rng.randint(0, 2)):
                        line_id += 1
                        lines.append(Line(line_id, op, counted, location, 'count', D(rng.randint(0, 60) * 10)))
                elif kind == 'receipt':
                    line_id += 1
                    lines.append(Line(line_id, op, lot, location, 'in', quantity))
                elif kind == 'issue':
                    line_id += 1
                    lines.append(Line(line_id, op, lot, location, 'out', -quantity))
                else:
                    target = rng.choice([place for place in places if place != location])
                    line_id += 2
                    lines += [Line(line_id - 1, op, lot, location, 'transfer_out', -quantity),
                              Line(line_id, op, lot, target, 'transfer_in', quantity)]
            feeding = [(site, nov(rng.randint(10, 16)), None, D(rng.randint(1, 30) * 10))
                       for site in rng.sample(['S1', 'S2'], rng.randint(0, 2))]
            new = Folded(lines, counts, feeding, lots, places)
            old = Folded(lines, counts, feeding, lots, places, legacy=True)
            with self.subTest(ledger=ledger):
                for bucket in set(new.segments) | set(old.segments):
                    self.assertEqual([new.balance(bucket, nov(day)) for day in range(9, 18)],
                                     [old.balance(bucket, nov(day)) for day in range(9, 18)])
                self.assertEqual(sorted((v.op.id, v.bucket, v.book, v.counted) for v in new.variances),
                                 sorted((v.op.id, v.bucket, v.book, v.counted) for v in old.variances))
                self.assertEqual(sorted(new.draws, key=str), sorted(old.draws, key=str))
                self.assertEqual(sorted(new.uncovered, key=str), sorted(old.uncovered, key=str))
                self.assertEqual(getattr(new.shortfall, 'line', None) and new.shortfall.line.id,
                                 getattr(old.shortfall, 'line', None) and old.shortfall.line.id)


class OldLedgerTwoZonesTests(SimpleTestCase):
    """R4-L1 of REVIEW-4: a farm of two zones. inventory 0004 stamps every old row of a day on one clock, the company's,
    so a transfer between the two sites stays before its destination's count, in main's order (it stamped each row on
    its own zone's midnight: FAR's count of the day fell before a transfer in, 430 for 50)."""

    def test_a_transfer_into_another_zone_stays_before_its_destinations_old_count(self):
        from datetime import datetime
        from importlib import import_module
        from zoneinfo import ZoneInfo
        placing = import_module('inventory.migrations.0004_place_existing').order_existing
        utc, oslo = ZoneInfo('UTC'), ZoneInfo('Europe/Oslo')
        places = {'WH': Place('WH', 'S1', 'WH-1'), 'FAR': Place('FAR', 'S2', 'FA-1')}
        lots = {'C': Lot('C', 'C-1', None)}
        day = nov(14)
        typed = [('delivery', datetime(2026, 11, 13, 9, tzinfo=utc)), ('transfer', datetime(2026, 11, 14, 9, tzinfo=utc)),
                 ('count', datetime(2026, 11, 14, 10, tzinfo=oslo))]
        rows = [(name, nov(13) if name == 'delivery' else day, name == 'count', created) for name, created in typed]
        placed = placing(rows, oslo)

        def op(name, location=None):
            at, entered = placed[name]
            return Op(name, name, nov(13) if name == 'delivery' else day, (at, entered), location, None)
        delivery, transfer, count = op('delivery'), op('transfer'), op('count', 'FAR')
        lines = [Line(1, delivery, 'C', 'WH', 'in', D(500)), Line(2, transfer, 'C', 'WH', 'transfer_out', D(-380)),
                 Line(3, transfer, 'C', 'FAR', 'transfer_in', D(380)), Line(4, count, 'C', 'FAR', 'count', D(50))]
        new = Folded(lines, [count], [], lots, places)
        old = Folded(lines, [count], [], lots, places, legacy=True)
        self.assertEqual((new.balance(('FAR', 'C'), day), [v.difference for v in new.variances]),
                         (old.balance(('FAR', 'C'), day), [v.difference for v in old.variances]))
        self.assertEqual(old.balance(('FAR', 'C'), day), 50)


class Plain(Folded):
    """The feeding draw written the plain way: every feeding sorts its site's buckets and adds up what was drawn before.
    The reading `Folded` must keep while it keeps running totals, one order a site and no spent bucket (INV-4)."""

    def __init__(self, *args, **kwargs):
        self.given = []                   # (bucket, segment, day, kg)
        super().__init__(*args, **kwargs)

    def _drawn_in(self, bucket, index, until):
        return sum((kg for drawn, segment, day, kg in self.given
                    if (drawn, segment) == (bucket, index) and day <= until), D(0))

    def _feed(self, site, day, kilos, at=None):
        def order(bucket):
            lot = self.lots[bucket[1]]
            return (lot.expiry is not None and lot.expiry < day, lot.expiry is None, lot.expiry or date.max,
                    self.first_arrival.get(lot.id, date.max), lot.number, self.places[bucket[0]].code)
        left = kilos
        for bucket in sorted((bucket for bucket in self.segments if self.places[bucket[0]].site == site), key=order):
            index, segment = self._segment(bucket, day, at=at)
            point = segment and segment.index(day)
            if point is None:
                continue
            take = min(segment.floor[point] - self._drawn_in(bucket, index, day), left)
            if take > 0:
                self.given.append((bucket, index, day, take))
                self.draws.append(Draw(day, site, bucket, take, order(bucket)[0]))
                left -= take
        if left > 0:
            self.uncovered.append((site, day, left))


class FastDrawTests(SimpleTestCase):
    """INV-4: a year of feeding was folded in the square of its records (the Counts tab took minutes); the fast draw gives
    every figure of the plain one, on random ledgers of two sites with counts, feedings with and without a time, expired
    lots, transfers and shortfalls."""

    def ledger(self, rng):
        start, days = datetime(2026, 11, 1, tzinfo=timezone.utc), rng.randint(3, 25)

        def moment():
            return start + timedelta(days=rng.randrange(days), hours=rng.choice((0, 6, 8, 10, 10, 18)))
        places = {f'P{n}': Place(f'P{n}', rng.choice(('S1', 'S2')), f'C{9 - n}') for n in range(rng.randint(1, 4))}
        lots = {f'L{n}': Lot(f'L{n}', rng.choice(('', f'N{n}')), rng.choice((None, nov(rng.randint(1, 28))))) for n in range(rng.randint(1, 5))}
        lines, counts = [], []
        for entered in range(rng.randint(1, 30)):
            at, kind = moment(), rng.choice(('in', 'in', 'out', 'transfer', 'count'))
            place, lot, kilos = rng.choice(list(places)), rng.choice(list(lots)), D(rng.randint(1, 400)) / rng.choice((1, 10))
            op = Op(entered, kind, at.date(), (at, entered), place if kind == 'count' else None, at, rng.random() < .1)
            moves = {'in': [(lot, place, 'in', kilos)], 'out': [(lot, place, 'out', -kilos)],
                     'transfer': [(lot, place, 'transfer_out', -kilos), (lot, rng.choice(list(places)), 'transfer_in', kilos)],
                     'count': [(found, place, 'count', rng.choice((D(0), kilos))) for found in rng.sample(list(lots), rng.randint(0, len(lots)))]}
            counts += [op] * (kind == 'count')
            lines += [Line(len(lines) + place_in, op, *move) for place_in, move in enumerate(moves[kind])]
        feeding = [(rng.choice(('S1', 'S2')), at.date(), rng.choice((None, (at, at))), D(rng.randint(1, 900)) / 10)
                   for at in (moment() for _ in range(rng.randint(0, 50)))]
        return lines, counts, feeding, lots, places

    def test_every_figure_of_the_plain_draw(self):
        rng = random.Random(20261226)
        drawn = 0
        for number in range(400):
            rows = self.ledger(rng)
            fast, plain = Folded(*rows), Plain(*rows)
            drawn += len(fast.draws)
            with self.subTest(ledger=number):
                self.assertEqual((fast.draws, fast.uncovered, fast.variances), (plain.draws, plain.uncovered, plain.variances))
                self.assertEqual([fast.on_hand(nov(day)) for day in range(1, 29)], [plain.on_hand(nov(day)) for day in range(1, 29)])
        self.assertGreater(drawn, 2000)                  # the ledgers do feed

    def test_a_feeding_sorts_nothing_and_adds_nothing_up_again(self):
        """Work kept in proportion to the records: a spent lot is never asked again, a site is put in order once."""
        ledger = Ledger()
        for number in range(200):
            ledger.lots[f'X{number}'] = Lot(f'X{number}', f'X-{number:03}', nov(28))
            ledger.receive(nov(1), 1, f'X{number}')
        asked = []

        class Counted(Folded):
            def _segment(self, bucket, *args, **kwargs):
                asked.append(bucket)
                return super()._segment(bucket, *args, **kwargs)
        fold = Counted(ledger.lines, [], [('S1', nov(2), None, D(1)) for _ in range(200)], ledger.lots, ledger.places)
        self.assertEqual((len(fold.draws), fold.uncovered), (200, []))
        self.assertLess(len(asked), 1000)                # was 200 x 200 / 2
