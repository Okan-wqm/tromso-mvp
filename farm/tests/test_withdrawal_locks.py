"""A move that carries a withdrawal to another batch and a harvest of that batch take turns (review of S-03, F-2 and
F-7). With the lots, a move of held fish into T-02 holds the fish of T-02 wherever they went afterwards, so it changes
the withdrawal of a batch that is harvested from T-03 at that very moment. Before, the move locked its own batch and
units and the harvest its own: no lock in common, both committed, neither saw the other, and the harvest went to food
inside a withdrawal with no warning, no acknowledgement and no critical line.

Both writes now lock every batch whose withdrawal they can change (farm.stock.services.lock_fish), the batches in one
statement in primary-key order before any unit: checked here with two REAL transactions on two connections, in both
orders, and by the lock statements each write sends. The second class is the schedule in which that lock comes from
the reach alone (verification V-9), with the two mutants that show the race when it is cut out."""
import threading
import time as clock
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from .. import withdrawal_gate
from ..health import services as health_services, withdrawal
from ..health.withdrawal import WithdrawalChanged
from ..models import (
    HandlingAcknowledgement, Medicine, MedicineWithdrawal, ProbeDay, ProductionDepartment, Site, StockMovement, System,
)
from ..models.site import zone_of
from ..stock import read as stock_read, services as stock_services
from ..stock.dates import local_today
from ..water import services as water_services
from .helpers import brought, going_on, make_facility, point_of
from .test_stock import make_species, make_unit, stock_fish


def outcome(value):
    """What a write did, for an assertion's message: the kind of the operation it recorded, or how it was refused."""
    if isinstance(value, WithdrawalChanged):
        found = value.change
        return (f'asked {value.message_dict}: harvested {len(found.harvested)}, released {len(found.released)}, '
                f'combined {[(each.batch.code, each.unit.code) for each in found.combined]}')
    if isinstance(value, ValidationError):
        return f'refused {value.message_dict}'
    if isinstance(value, Exception):
        return f'failed {type(value).__name__}: {value}'
    return value.kind


def bath_of(user, unit, day, **rule):
    """A bath against lice given in `unit` on `day`, of a medicine with one withdrawal row for every species (`rule`)."""
    bath = Medicine.objects.create(name='Salmosan vet.', kind='lice', administration='bath',
                                   active_substance='azamethiphos', lice_report_code='AZAMETHIPHOS')
    with withdrawal_gate.opened('test fixture: a withdrawal row straight in the database'):
        MedicineWithdrawal.objects.create(medicine=bath, species=None, safety_margin_pct=0, note='', **rule)
    return health_services.record_treatment(user, units=[unit], method='bath', reason='sea_lice', start_date=day,
                                            end_date=day, medicine=bath, **brought())


class TwoWritesAtOnce(TransactionTestCase):
    """Two writes in two real transactions on two connections, the second begun while the first holds its locks."""
    serialized_rollback = True      # the rows migrations write come back for later tests

    def day(self, days_ago):
        return self.today - timedelta(days=days_ago)

    def question_of(self, job):
        """The tick of a write's own question (None: it asks nothing), read beforehand; nothing is written."""
        with transaction.atomic():
            try:
                job()
            except WithdrawalChanged as asked:
                return asked.change.fingerprint
            transaction.set_rollback(True)
        return None

    def one_after_the_other(self, first, second):
        """Runs `first` in a thread up to its first reading of the withdrawals (inside its transaction, its locks
        taken), starts `second` in another, sees whether it WAITS FOR A LOCK, lets the first finish, and returns what
        each did: {'first': result or error, 'second': ..., 'waited': whether the second was blocked on a lock}.

        `waited` is read from the database (`blocked`): a session with a lock asked for and not granted. A write that
        is merely slow is not waiting (verification V-9: the thread still being alive after three seconds counted as
        waiting, also where the two writes had no lock in common). Waiting alone proves nothing (a write can wait
        after it has read): each test asserts what the later write saw."""
        reached, go, done = threading.Event(), threading.Event(), {}
        read = withdrawal.snapshot

        def paused(*args, **kwargs):
            if threading.current_thread().name == 'first' and not reached.is_set():
                reached.set()
                go.wait(30)
            return read(*args, **kwargs)

        def run(name, job):
            try:
                done[name] = job()
            except Exception as error:      # noqa: BLE001 - the outcome is what the test is about
                done[name] = error
            finally:
                connections.close_all()

        with mock.patch.object(withdrawal, 'snapshot', paused):
            one = threading.Thread(target=run, args=('first', first), name='first')
            two = threading.Thread(target=run, args=('second', second), name='second')
            one.start()
            self.assertTrue(reached.wait(30), 'the first write never reached its guard')
            two.start()
            done['waited'] = self.blocked(two)
            go.set()
            one.join(60)
            two.join(60)
        return done

    def blocked(self, thread, seconds=60):
        """Whether the write running in `thread` comes to wait for a lock another session holds: True as soon as the
        database shows a lock asked for and not granted; False when the thread ends without ever waiting (or never
        waits within `seconds`)."""
        deadline = clock.monotonic() + seconds
        while clock.monotonic() < deadline:
            with connection.cursor() as cursor:
                # pg_locks is the whole server's: under --parallel the other workers' databases are on it, and their
                # lock tests wait too (such a wait lets the first write go early: the later write may then see the
                # earlier one, as the downstream mutant once did). Only a session of THIS database counts; a row wait
                # is a wait for a transaction id, a lock with no database, so the session's database is asked.
                cursor.execute('SELECT count(*) FROM pg_locks AS asked JOIN pg_stat_activity AS activity '
                               'ON activity.pid = asked.pid WHERE NOT asked.granted AND asked.pid <> pg_backend_pid() '
                               'AND activity.datname = current_database()')
                if cursor.fetchone()[0]:
                    return True
            if not thread.is_alive():
                return False
            clock.sleep(0.05)
        return False


class TakeTurnsTests(TwoWritesAtOnce):
    """T-01: A, bathed 6 days ago (harvest from 2 days ahead). T-02: B, never treated; 500 of B went on to T-03, on
    another site, two days ago. The move: 500 of A into T-02, dated 3 days ago, which holds B in T-02 and in T-03. The
    harvest: B out of T-03, today. The two writes share no unit and no place: the batch the move's reach adds (B) is
    the only lock they have in common, so the "waited" each test asserts is the batch lock's (H2-8 of REVIEW-2 of
    core-fixes-3: on one site every stock write's site lock made them wait whatever the batches;
    `test_the_pair_shares_no_lock_but_the_harvested_batch`). B is in T-02, a unit of the move, so the move locks it with
    or without `_reach`: TwoHopsTests is the schedule where only the reach brings the shared batch in."""
    went_on = 500, 2                # the fish of B that went on to T-03, and how many days ago

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        hall = ProductionDepartment.objects.create(site=site, name='Hall A', code='HA')
        self.sea = ProductionDepartment.objects.create(
            site=Site.objects.create(name='Tromso', code='TR', timezone='UTC'), name='Sea', code='SE')
        self.t1, self.t2 = (make_unit(code, hall) for code in ('T-01', 'T-02'))
        self.t3 = make_unit('T-03', self.sea)
        self.today = local_today(self.t1)
        salmon = make_species()
        self.a = stock_fish(self.user, self.t1, 2000, '125', 10, species=salmon)
        self.b = stock_fish(self.user, self.t2, 3000, '125', 9, species=salmon)
        self.facility = make_facility()
        bath_of(self.user, self.t1, self.day(6), days=7)
        count, days_ago = self.went_on
        stock_services.record_transfer(self.user, source=self.t2, batch=self.b, day=self.day(days_ago),
                                       legs=[(self.t3, count)], reason='density')

    def move(self, **fields):
        return stock_services.record_transfer(self.user, source=self.t1, batch=self.a, day=self.day(3),
                                              legs=[(self.t2, 500)], reason='density', **fields)

    def harvest(self, **fields):
        fields.setdefault('purpose', 'destruction')           # held fish go only not for food (11-G4)
        return stock_services.record_harvest(self.user, unit=self.t3, batch=self.b, day=self.today, count=100,
                                             measured_weight_kg=Decimal('13'), facility=self.facility, **fields)

    def locks(self, job):
        """(the first statement that locks batches, whether it comes before any lock of a unit) of a write."""
        with CaptureQueriesContext(connection) as queries:
            try:
                job()
            except (ValidationError, WithdrawalChanged):
                pass
        found = [query['sql'] for query in queries.captured_queries if 'FOR UPDATE' in query['sql']]
        batches = next(index for index, sql in enumerate(found) if 'FROM "batches"' in sql)
        units = next(index for index, sql in enumerate(found) if 'FROM "tanks"' in sql)
        return found[batches], batches < units

    def answered(self):
        """The tick of the move's own question: it combines held fish with B."""
        return self.question_of(self.move)

    def test_the_harvest_waits_for_the_move_and_then_sees_the_withdrawal_it_brought(self):
        seen = self.answered()
        done = self.one_after_the_other(lambda: self.move(withdrawal_ack=seen), self.harvest)
        self.assertTrue(done['waited'], 'the harvest did not wait for the move: no lock in common')
        self.assertEqual(done['first'].kind, 'transfer')
        self.assertIsInstance(done['second'], ValidationError)
        self.assertEqual(done['second'].message_dict,
                         {'handling_ack': ['Tick the box to go on despite these warnings.']})
        self.assertFalse(StockMovement.objects.filter(kind='harvest').exists())

    def test_the_move_waits_for_the_harvest_and_is_then_asked_about_it(self):
        seen = self.answered()                                 # of the warnings before the harvest existed
        done = self.one_after_the_other(self.harvest, lambda: self.move(withdrawal_ack=seen))
        self.assertTrue(done['waited'], 'the move did not wait for the harvest: no lock in common')
        self.assertEqual(done['first'].kind, 'harvest')
        self.assertIsInstance(done['second'], WithdrawalChanged)
        self.assertEqual([found.operation_id for found in done['second'].change.harvested], [done['first'].pk])
        self.assertFalse(StockMovement.objects.filter(kind='transfer_in', unit=self.t2).exists())
        self.assertFalse(HandlingAcknowledgement.objects.exists())

    def test_both_lock_the_harvested_batch_first_in_one_statement_before_any_unit(self):
        """The order that keeps two such writes from a deadlock: each takes its batches in ONE statement, in
        primary-key order, and only then its units."""
        for job in (self.move, self.harvest):
            statement, first = self.locks(job)
            self.assertIn(self.b.pk.hex, statement.replace('-', ''))
            self.assertIn('ORDER BY', statement)
            self.assertTrue(first)

    def locked_rows(self, job):
        """{(table, id without dashes)} of the rows a write locks (its FOR UPDATE and FOR NO KEY UPDATE statements), the
        write rolled back."""
        import re
        with CaptureQueriesContext(connection) as queries, transaction.atomic():
            try:
                job()
            except (ValidationError, WithdrawalChanged):
                pass
            transaction.set_rollback(True)
        found = set()
        for query in queries.captured_queries:
            if ' FOR UPDATE' in query['sql'] or ' FOR NO KEY UPDATE' in query['sql']:
                table = re.search(r'FROM "(\w+)"', query['sql']).group(1)
                found |= {(table, value.replace('-', '')) for value in re.findall(r"'([0-9a-f-]{32,36})'", query['sql'])}
        return found

    def test_the_pair_shares_no_lock_but_the_harvested_batch(self):
        """H2-8 (REVIEW-2 of core-fixes-3): what the tests above see the later write wait for can only be the batch: the
        move and the harvest lock no unit, no department and no site in common (on one site, every stock write's lock
        of its site made them wait whatever the batches)."""
        seen = self.answered()
        common = self.locked_rows(lambda: self.move(withdrawal_ack=seen)) & self.locked_rows(self.harvest)
        self.assertEqual({table for table, _row in common}, {'batches'}, common)
        self.assertIn(('batches', self.harvested().pk.hex), common)

    def harvested(self):
        return self.b


class LeftThatDayTests(TakeTurnsTests):
    """All of B went on to T-03 on the very day the move is dated: T-02 has had none of it since, and its last line there is of
    that day. The move holds it all the same (a unit shared for a day), so the two still take turns: what a write reads of
    its units begins with its day, that day counted (read.there_since)."""
    went_on = 3000, 3


class TwoHopsTests(TakeTurnsTests):
    """The verifier's schedule (V-9): as above, and C in T-04; 200 of the B fish of T-03 went on to T-04 yesterday and
    300 of C went on to T-05 today. The harvest: C out of T-05, today. C was never in a unit of the move (T-01, T-02)
    nor in T-03, so the only lock the two writes have in common is the one `_reach` adds (read.Spans.downstream): with it
    cut out, the tests of this class fail, and the last two show what happens then. T-05 is on the other site, as
    T-03 is (H2-8)."""

    def setUp(self):
        super().setUp()
        self.t4, self.t5 = make_unit('T-04', self.t1.production_department), make_unit('T-05', self.sea)
        self.c = stock_fish(self.user, self.t4, 3000, '125', 9, species=self.a.species)
        stock_services.record_transfer(self.user, source=self.t3, batch=self.b, day=self.day(1),
                                       legs=[(self.t4, 200)], reason='density')
        stock_services.record_transfer(self.user, source=self.t4, batch=self.c, day=self.today,
                                       legs=[(self.t5, 300)], reason='density')

    def harvest(self, **fields):
        fields.setdefault('purpose', 'destruction')           # held fish go only not for food (11-G4)
        return stock_services.record_harvest(self.user, unit=self.t5, batch=self.c, day=self.today, count=100,
                                             measured_weight_kg=Decimal('13'), facility=self.facility, **fields)

    def harvested(self):
        return self.c

    def test_the_harvested_batch_was_never_in_a_unit_of_the_move(self):
        presence = stock_read.Presence.of_batches({self.c.pk})
        self.assertEqual(set(presence.units[self.c.pk]), {self.t4.pk, self.t5.pk})

    def test_both_lock_the_harvested_batch_first_in_one_statement_before_any_unit(self):
        for job in (self.move, self.harvest):
            statement, first = self.locks(job)
            self.assertIn(self.c.pk.hex, statement.replace('-', ''))
            self.assertTrue(first)

    def unseen(self, cut):
        """The harvest first, then the move, with a part of the reach cut out: what each did, and the harvests left
        inside a withdrawal with no acknowledgement."""
        seen = self.answered()
        with cut:
            done = self.one_after_the_other(self.harvest, lambda: self.move(withdrawal_ack=seen))
        return done, [found.operation_id for found in withdrawal.harvests_inside()]

    def test_without_the_reach_the_two_writes_do_not_wait_and_the_harvest_goes_unseen(self):
        """What the lock is for, shown by taking it away: the tests above cannot pass without `_reach`. (The move
        still comes to wait at its very end: the acknowledgement row it stores names the harvested batch, a foreign
        key the harvest's lock holds. By then it has read, and seen no harvest: a wait is no proof, what the later
        write SAW is.)"""
        done, inside = self.unseen(mock.patch.object(
            stock_services, '_reach', lambda unit_ids, batch_ids, first: set(batch_ids)))
        self.assertEqual((outcome(done['first']), outcome(done['second'])), ('harvest', 'transfer'))
        self.assertEqual(inside, [done['first'].pk])                   # inside a withdrawal, and nobody was asked
        self.assertFalse(HandlingAcknowledgement.objects.filter(operation=done['first']).exists())

    def test_without_the_batches_downstream_neither(self):
        done, inside = self.unseen(mock.patch.object(stock_read.Spans, 'downstream', lambda spans, unit_ids, first=None: set()))
        self.assertEqual((outcome(done['first']), outcome(done['second'])), ('harvest', 'transfer'))
        self.assertEqual(inside, [done['first'].pk])


class OverAndHeldAgainTests(TwoWritesAtOnce):
    """Two farms at random, 1.1.2027: a withdrawal that was over when a sample was saved, held again by it. T-01: A, bathed 25
    days ago, 30 degree-days; nobody measured the water, so its days count at the 6 °C assumed for salmon, and the
    withdrawal was over after five of them. B was stocked in beside A 24 days ago, while it was held, and went to T-03, on
    another site, 20 days ago. Today T-01 is measured for the first time, at 0.4 °C: the days before count no more than
    that, so the withdrawal is not over, and B is held by it in T-03. The sample and a harvest of B today share no lock
    but B's. `LUMPFISH`: cleaner fish in T-01 since before the bath, whose own withdrawal (no assumed temperature: 0 °C a
    day) is never over and holds no salmon."""
    LUMPFISH = True

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        here, there = (ProductionDepartment.objects.create(
            site=Site.objects.create(name=name, code=code, type='sea_cage', timezone='UTC', latitude=60,
                                      longitude=5), name=f'Sea {code}', code=f'H{code}')
            for name, code in (('Bergen', 'BG'), ('Tromso', 'TR')))
        self.t1, self.t3 = make_unit('T-01', here), make_unit('T-03', there)
        self.today = local_today(self.t1)
        salmon = make_species(withdrawal_temperature_c=Decimal('6'))
        self.a = stock_fish(self.user, self.t1, 2000, '125', 30, species=salmon)
        if self.LUMPFISH:
            stock_fish(self.user, self.t1, 100, '30', 30, species=make_species(
                'LUM', 'Lumpfish', 'Cyclopterus lumpus', cleaner_fish_type='lumpfish'))
        bath_of(self.user, self.t1, self.day(25), degree_days=30)
        self.b = stock_fish(self.user, self.t1, 1000, '125', 24, species=salmon)
        stock_services.record_transfer(self.user, source=self.t1, batch=self.b, day=self.day(20),
                                       legs=[(self.t3, 1000)], reason='density')
        self.facility = make_facility()
        self.assertEqual(self.holding(self.a, self.t3), [])

    def holding(self, batch, unit):
        """The withdrawals of `batch` that hold fish in `unit` today."""
        return [hold for hold in withdrawal.of_units([unit]).get(unit.pk, []) if hold.withdrawal.batch_id == batch.pk]

    def sample(self, **fields):
        return water_services.record(self.user, point=point_of(self.t1), source='manual', measured_at=timezone.now(),
                                     values={'temperature_c': Decimal('0.4')}, **fields)

    def harvest(self, **fields):
        return stock_services.record_harvest(self.user, unit=self.t3, batch=self.b, day=self.today, count=100,
                                             measured_weight_kg=Decimal('13'), facility=self.facility, **fields)

    def test_the_harvest_for_food_waits_for_the_sample_and_is_then_refused(self):
        seen = self.question_of(self.sample)           # the lumpfish's withdrawal gets an end by it: asked
        done = self.one_after_the_other(lambda: self.sample(withdrawal_ack=seen), self.harvest)
        self.assertTrue(done['waited'], 'the harvest did not wait for the sample: no lock in common')
        self.assertEqual(done['first'].temperature_c, Decimal('0.4'))
        self.assertIsInstance(done['second'], ValidationError, outcome(done['second']))
        self.assertFalse(StockMovement.objects.filter(kind='harvest').exists())
        self.assertEqual(len(self.holding(self.a, self.t3)), 1)

    def test_the_sample_waits_for_the_harvest_and_is_then_asked_about_it(self):
        done = self.one_after_the_other(self.harvest, self.sample)
        self.assertTrue(done['waited'], 'the sample did not wait for the harvest: no lock in common')
        self.assertEqual(outcome(done['first']), 'harvest')
        self.assertIsInstance(done['second'], WithdrawalChanged)
        self.assertEqual([found.operation_id for found in done['second'].change.harvested], [done['first'].pk])


class OverAndHeldAgainWithoutLumpfishTests(OverAndHeldAgainTests):
    """The same without cleaner fish in the tank: nothing of it is in force when the sample is saved."""
    LUMPFISH = False


class WhatAWriteLocksTests(TestCase):
    """TakeTurnsTests' farm, in one transaction: the batches a write locks, read from the lock statements it sends (each
    write rolled back). Not the race itself (TakeTurnsTests): which batches are in the one statement taken first."""
    went_on = TakeTurnsTests.went_on
    setUp = TakeTurnsTests.setUp
    day = TwoWritesAtOnce.day
    move = TakeTurnsTests.move

    def first_batch_lock(self, job):
        """(the first statement of the write that locks batches, without dashes; whether it comes before any lock of
        a unit). The write is rolled back, whatever it did."""
        with CaptureQueriesContext(connection) as queries, transaction.atomic():
            try:
                job()
            except (ValidationError, WithdrawalChanged):
                pass
            transaction.set_rollback(True)
        found = [query['sql'] for query in queries.captured_queries if 'FOR UPDATE' in query['sql']]
        batches = next(index for index, sql in enumerate(found) if 'FROM "batches"' in sql)
        units = next(index for index, sql in enumerate(found) if 'FROM "tanks"' in sql)
        return found[batches].replace('-', ''), batches < units

    def test_a_write_dated_today_about_the_treated_tank_locks_the_fish_its_withdrawal_holds_elsewhere(self):
        """Verification V-9, `held_with`: after the move, A's withdrawal holds B in T-02 and in T-03; yesterday the
        500 A went on from T-02 to T-04, so no fish of A is beside B today. A water sample in T-01 today can change A's
        end (a degree-day medicine) and so B's: it must lock B, which a harvest of B locks. B was never in T-01 and the
        fish of T-01 share no unit with B from today on (read.Spans.downstream), so only `held_with` brings B in: with it
        cut out, B is not locked, and the sample and a harvest of B no longer take turns."""
        going_on(self.move)
        t4 = make_unit('T-04', self.t1.production_department)
        stock_services.record_transfer(self.user, source=self.t2, batch=self.a, day=self.day(1), legs=[(t4, 500)],
                                       reason='density')
        site = self.t1.production_department.site

        def sample():
            return water_services.record(self.user, point=point_of(self.t1), source='manual',
                                         measured_at=datetime.combine(self.today, time(9), tzinfo=zone_of(site)),
                                         values={'temperature_c': Decimal('8')})
        statement, _first = self.first_batch_lock(sample)
        self.assertIn(self.b.pk.hex, statement)
        with mock.patch.object(withdrawal, 'held_with', lambda *args, **kwargs: set()):
            statement, _first = self.first_batch_lock(sample)
        self.assertIn(self.a.pk.hex, statement)
        self.assertNotIn(self.b.pk.hex, statement)

    def test_a_grading_locks_like_every_other_write(self):
        """Verification W-3: a grading locked its own batch and its units first, then (in `_commit`) the batches it
        can reach: the reverse of every other write's order, so a grading and a harvest of B crossing could deadlock.
        Now it takes its batches, B among them, in one statement before any unit, as a transfer does."""
        def grade():
            return stock_services.record_grading(self.user, source=self.t1, batch=self.a, day=self.day(3),
                                                 outputs=[(self.t2, 500, Decimal('130'), 'large')],
                                                 remainder_avg_weight_g=Decimal('120'))
        for job in (grade, self.move):
            statement, first = self.first_batch_lock(job)
            self.assertIn(self.b.pk.hex, statement)
            self.assertIn('ORDER BY', statement)
            self.assertTrue(first)

    def test_what_is_locked_is_what_the_whole_history_would_lock(self):
        """What a write locks is found from its day on (read.there_since): for every day a record can have, and every unit,
        the same fish as with every line there ever was read."""
        c = stock_fish(self.user, self.t2, 100, '125', 0, species=self.a.species)
        going_on(self.move)
        t4 = make_unit('T-04', self.t1.production_department)
        stock_services.record_transfer(self.user, source=self.t2, batch=self.b, day=self.day(1), legs=[(t4, 2500)],
                                       reason='density')
        there_since, names = stock_read.there_since, {self.a.pk: 'A', self.b.pk: 'B', c.pk: 'C'}

        def locked(unit, day):
            taken = []
            with transaction.atomic(), mock.patch.object(
                    stock_services, 'locked', lambda model, pks, no_key=False: taken.append((model.__name__, set(pks))) or {}):
                _units, here = stock_services.lock_fish([unit.pk], day)
            return [sorted(names[pk] for pk in pks) for model, pks in taken if model == 'Batch'], sorted(map(names.get, here))
        seen = set()
        for unit in (self.t1, self.t2, self.t3, t4):
            for day in (None, *map(self.day, (12, 10, 9, 6, 3, 2, 1, 0))):
                with self.subTest(unit=unit.code, day=day):
                    found = locked(unit, day)
                    with mock.patch.object(stock_read, 'there_since', lambda unit_ids, day: there_since(unit_ids, date.min)):
                        self.assertEqual(found, locked(unit, day))
                    seen.add(str(found))
        self.assertGreater(len(seen), 3, seen)                       # they do differ from day to day


class GoneTestCase(TestCase):
    """A, bathed in T-01 25 days ago, 132 degree-days, and moved to T-02 20 days ago; nobody measured the water, so its days
    count at the 6 °C assumed for salmon and its withdrawal was over two days ago."""
    day = TwoWritesAtOnce.day
    first_batch_lock = WhatAWriteLocksTests.first_batch_lock

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall', code='HA')
        self.t1, self.t2 = make_unit('T-01', hall), make_unit('T-02', hall)
        self.today = local_today(self.t1)
        self.a = stock_fish(self.user, self.t1, 2000, '125', 30, species=make_species(withdrawal_temperature_c=Decimal('6')))
        bath_of(self.user, self.t1, self.day(25), degree_days=132)
        stock_services.record_transfer(self.user, source=self.t1, batch=self.a, day=self.day(20),
                                       legs=[(self.t2, 2000)], reason='density')
        self.assertEqual(self.holding(), [])

    def holding(self):
        return withdrawal.of_units([self.t2]).get(self.t2.pk, [])

    def sample(self, value='0.4', days_ago=0, **fields):
        at = timezone.now() - timedelta(days=days_ago)
        return water_services.record(self.user, point=point_of(self.t1), source='manual', measured_at=at,
                                     values={'temperature_c': Decimal(value)}, **fields)

    def harvest(self):
        return stock_services.record_harvest(self.user, unit=self.t2, batch=self.a, day=self.today, count=100,
                                             measured_weight_kg=Decimal('13'), facility=make_facility())


class GoneBeforeTheSampleTests(GoneTestCase):
    """A first cold sample in T-01 today, a tank A has left, counts for A's days there too (no day before it counts for
    more: farm/water/degree_days.py `unit_cap`), and A is held again. The guard was not told of fish that had left, and a
    harvest of A came inside the withdrawal with nobody asked (found 1.1.2027)."""
    def test_the_sample_asks_about_the_harvest_of_the_fish_that_left_the_tank(self):
        harvest = self.harvest()
        with self.assertRaises(WithdrawalChanged) as asked:
            self.sample()
        self.assertEqual([found.operation_id for found in asked.exception.change.harvested], [harvest.pk])

    def test_the_sample_locks_them(self):
        statement, first = self.first_batch_lock(self.sample)
        self.assertIn(self.a.pk.hex, statement)
        self.assertTrue(first)

    def test_its_void_asks_about_the_fish_it_held(self):
        cold = self.sample()
        self.assertEqual(len(self.holding()), 1)
        with self.assertRaises(WithdrawalChanged) as asked:
            water_services.void(self.user, cold, 'the wrong tank')
        self.assertEqual([found.withdrawal.batch_id for found in asked.exception.change.released], [self.a.pk])

    def test_fish_are_reached_back_to_the_last_day_measured_there(self):
        point = point_of(self.t1)
        self.assertEqual(water_services.were_there([(point, None)], self.today), {self.a.pk})
        self.sample('6', days_ago=10)                                 # A had left: what comes after it is not A's
        self.assertEqual(water_services.were_there([(point, None)], self.today), set())
        self.assertEqual(water_services.were_there([(point, None)], self.day(10)), {self.a.pk})
        self.harvest()
        self.sample()
        self.assertEqual(self.holding(), [])

    def test_a_loops_sensors_reach_the_fish_of_its_units(self):
        loop = System.objects.create(name='RAS 1', code='R1', site=self.site, production_department=self.t1.production_department)
        with withdrawal_gate.opened('test fixture: a unit put in a loop'):
            self.t1.system = loop
            self.t1.save()
        self.assertEqual(water_services.were_there([(None, loop)], self.today), {self.a.pk})

    def test_a_probe_day_backfilled_or_corrected_asks_about_them_too(self):
        def told(write, *args, **fields):
            with mock.patch.object(withdrawal, 'guarded_units') as guarded:
                write(self.user, *args, **fields)
            return guarded.call_args.kwargs['also']()
        with withdrawal_gate.opened('test fixture: a probe day straight in the database'):
            row = ProbeDay.objects.create(point=point_of(self.t1), day=self.day(3), channel_no=1, mean_c=Decimal(4),
                                          covered_seconds=86400, hours=24, readings=24, ranged=True, hours_needed=20,
                                          hold_seconds=3600, counts=True, how='closed')
        self.assertEqual(told(water_services.correct_probe_day, row, 'the late readings'), {self.a.pk})
        self.assertEqual(told(water_services.backfill_probe_days, units=[self.t1], first=self.day(5), last=self.day(4),
                              reason='history'), {self.a.pk})
