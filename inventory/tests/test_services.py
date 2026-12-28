"""The store's one write path (inventory/services.py) with worked numbers: a delivery, an issue, a transfer, a
write-off, a return, a count and its variance, voids; the feeding drawn first expired first out over two lots,
a shortfall shown and never refused; the rules of lots, locations, suppliers, dates and the form's token; the
integrity check."""
import io
from importlib import import_module
import threading
from datetime import datetime, time, timedelta

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.apps import apps as django_apps
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from core.testing import rewriting
from farm.feeding import services as feeding_services
from farm.models import Feed, Tank
from farm.models.site import zone_of
from farm.tests.helpers import correction_window, make_species, may_record, stock_fish

from .. import integrity, read, services
from ..models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation, StorageLocation
from .helpers import D, StoreFixtures, StoreTestCase

MIGRATION = import_module('inventory.migrations.0004_place_existing')


class LedgerTests(StoreTestCase):
    def test_delivery_issue_transfer_write_off_return_count_and_void_with_worked_numbers(self):
        delivery = self.receive('1000', days_ago=10, cost='12.5', currency='nok', reference='DN-4711')
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(9), quantity=D(50),
                                reason='samples')
        moved = services.transfer(self.user, source=self.store, lot=lot, destination=self.silo, day=self.day(8),
                                  quantity=D(300))
        services.write_off(self.user, location=self.store, lot=lot, day=self.day(7), quantity=D(20), reason='damaged')
        before_return = self.on_hand(self.store, day=self.day(7))
        services.return_to_supplier(self.user, location=self.store, lot=lot, day=self.day(6), quantity=D(100),
                                    supplier=self.mill, reference='RN-1')
        # 1000 − 50 − 300 − 20 = 630 before the return; the return takes 100 out (the source added it, STR-03).
        self.assertEqual((before_return, self.on_hand(self.store, day=self.day(6))), (630, 530))
        counted = services.count(self.user, location=self.store, day=self.day(5), lines=[(lot, D(520))],
                                 at=time(18, 0))
        self.assertEqual(read.count_variances(counted), [(lot, D(530), D(520), D(-10))])
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (520, 300))

        # The rows as stored: one line a departure, a pair for the transfer, the cost on the delivered line.
        self.assertEqual(list(delivery.lines.values_list('kind', 'quantity', 'unit_cost', 'currency')),
                         [('in', D(1000), D('12.5'), 'NOK')])
        self.assertEqual((delivery.supplier, delivery.reference), (self.mill, 'DN-4711'))
        self.assertEqual(sorted(moved.lines.values_list('kind', 'quantity', 'location__code', 'pair')),
                         [('transfer_in', D(300), 'SI-1', 1), ('transfer_out', D(-300), 'WH-1', 1)])
        self.assertEqual(list(issued.lines.values_list('kind', 'quantity')), [('out', D(-50))])
        self.assertEqual(issued.reason, 'samples')

        # A later issue from the silo needs the transfer: voiding it is refused, naming the issue.
        taken = services.issue(self.user, location=self.silo, lot=lot, day=self.day(4), quantity=D(200),
                               reason='samples')
        errors = self.refused(services.void, self.user, moved, 'wrong silo')
        self.assertIn('The issue of', errors['__all__'][0])
        self.assertIn('SI-1', errors['__all__'][0])
        services.void(self.user, taken, 'typed in the wrong row')
        services.void(self.user, moved, 'wrong silo')
        moved.refresh_from_db()
        self.assertEqual((moved.is_deleted, moved.void_reason), (True, 'wrong silo'))
        # The count still sets the store to 520 at the end of its day; the silo holds nothing again.
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (520, 0))
        self.assertEqual(AuditLog.objects.filter(action='void').count(), 2)
        self.assertStoreAddsUp()

    def test_a_departure_is_checked_against_every_later_day(self):
        self.receive('100', days_ago=10)
        lot = self.lot()
        services.write_off(self.user, location=self.store, lot=lot, day=self.day(3), quantity=D(80), reason='spilled')
        errors = self.refused(services.issue, self.user, location=self.store, lot=lot, day=self.day(5),
                              quantity=D(30), reason='samples')
        self.assertIn('would be left without its stock', errors['__all__'][0])
        errors = self.refused(services.write_off, self.user, location=self.store, lot=lot, day=self.day(1),
                              quantity=D(25), reason='spilled')
        self.assertEqual(errors['quantity'], [f'Only 20 kg of {self.feed}, lot L1, are in WH-1 on '
                                              f'{read_date(self.day(1))}.'])
        self.assertEqual(InventoryOperation.objects.count(), 2)

    def test_voiding_a_delivery_voids_its_lot_and_a_new_delivery_may_name_it_again(self):
        delivery = self.receive('100', expiry_in=None)
        services.void(self.user, delivery, 'wrong expiry')
        self.assertFalse(InventoryLot.objects.exists())
        self.assertTrue(InventoryLot.all_objects.get().is_deleted)
        self.receive('100', expiry_in=30)
        self.assertEqual(self.lot().expiry_date, self.today + timedelta(days=30))
        self.assertStoreAddsUp()

    def test_a_count_finds_a_lot_the_book_did_not_have(self):
        self.receive('100')
        services.count(self.user, location=self.silo, day=self.day(2), lines=[], at=time(12, 0),
                       found=[(self.feed, 'F-9', None, D('42.5')), (self.feed, 'L1', None, D(10))])
        self.assertEqual((self.on_hand(self.silo, 'F-9'), self.on_hand(self.silo, 'L1')), (D('42.5'), 10))
        self.assertEqual(self.on_hand(self.store, 'L1'), 100)
        self.assertStoreAddsUp()


def read_date(day):
    from farm.stock.dates import shown_date
    return shown_date(day)


class FeedingTests(StoreTestCase):
    """Feed consumption is read from the feeding records of the site's units, first expired first out over the
    site's lots; a feeding is never refused, a shortfall shows as feeding beyond the book."""

    def setUp(self):
        super().setUp()
        # 100 m³ at 50 kg/m³: 5 t.
        self.unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                        water_type='freshwater', status='preparing', shape='rectangular',
                                        material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, self.unit, count=8000, weight='500', days_ago=20, species=make_species())   # 4 t

    def feed_fish(self, kilos, days_ago):
        may_record(self.user, 'add_feedingrecord')  # the feeding service asks (L-6)
        return feeding_services.record_feeding(self.user, unit=self.unit, day=self.day(days_ago), feed=self.feed,
                                               amount_kg=D(kilos), ack=True)

    def test_feeding_draws_two_lots_first_expired_first_out_and_a_shortfall_is_shown_never_refused(self):
        self.receive('500', days_ago=10, number='LATE', expiry_in=40, location=self.silo)
        self.receive('300', days_ago=10, number='SOON', expiry_in=20, location=self.silo)
        self.feed_fish('400', days_ago=5)            # 300 of SOON, 100 of LATE
        self.assertEqual((self.on_hand(self.silo, 'SOON'), self.on_hand(self.silo, 'LATE')), (0, 400))
        record = self.feed_fish('600', days_ago=4)   # 400 left: recorded all the same
        self.assertFalse(record.is_deleted)
        summary = read.overview()
        entry = next(item for item in summary.site_items if item.site == self.bergen)
        self.assertEqual((entry.on_hand, entry.uncovered, entry.uncovered_since), (0, 200, self.day(4)))
        self.assertEqual(entry.fed_week, 1000)
        # The missing delivery, recorded on its day, covers it (owner decision Q-S1).
        self.receive('250', days_ago=4, number='MISSED', expiry_in=50, location=self.store)
        entry = next(item for item in read.overview().site_items if item.site == self.bergen)
        self.assertEqual((entry.on_hand, entry.uncovered), (50, 0))
        self.assertEqual(entry.cover_days, D(50) / (D(1000) / 6))       # first fed five days ago: over 6 days, not 7
        self.assertStoreAddsUp()

    def test_a_departure_is_never_refused_because_of_the_feeding(self):
        self.receive('100', days_ago=10)
        self.feed_fish('80', days_ago=6)
        services.write_off(self.user, location=self.store, lot=self.lot(), day=self.day(3), quantity=D(100),
                           reason='expired')
        entry = next(item for item in read.overview().site_items if item.site == self.bergen)
        self.assertEqual((entry.on_hand, entry.uncovered), (0, 80))

    def test_feeding_at_another_site_draws_nothing_here(self):
        self.receive('100', days_ago=10, location=self.far)
        self.feed_fish('30', days_ago=2)
        self.assertEqual(self.on_hand(self.far), 100)


class RuleTests(StoreTestCase):
    def test_a_known_lot_is_reused_and_another_expiry_is_refused(self):
        self.receive('100', number='L1', expiry_in=60)
        self.receive('50', number='l1', expiry_in=None, location=self.silo)       # any case, expiry taken from it
        self.assertEqual(InventoryLot.objects.count(), 1)
        errors = self.refused(self.receive, '10', number='L1', expiry_in=61)
        self.assertIn('is recorded with the expiry date', errors['lines'][0])
        self.receive('10', number='', expiry_in=10)
        self.receive('10', number='', expiry_in=10, location=self.silo)
        self.receive('10', number='', expiry_in=11)
        self.assertEqual(InventoryLot.objects.filter(number='').count(), 2)    # one unnumbered lot per expiry

    def test_lot_number_and_expiry_are_required_where_the_item_needs_them(self):
        # a feed's lot may have neither (Q-S5); a medicine's needs both (inventory/tests/test_medicine_stock.py walks it
        # through the dialogs)
        from farm.models import Medicine
        services._check_lot(services.item_for(self.feed, self.user), '', None)
        medicine = Medicine.objects.create(name='Test Florfenicol', kind='antibacterial', administration='bath',
                                           active_substance='florfenicol')
        errors = self.refused(services._check_lot, services.item_for(medicine, self.user, 'l'), 'M-1', None)
        self.assertIn('A lot of medicines and vaccines needs its number and its expiry date', errors['lines'][0])

    def test_inactive_and_deleted_locations_and_the_dates(self):
        self.store.status = StorageLocation.Status.INACTIVE
        self.store.save()
        self.assertIn('is inactive', self.refused(self.receive, '10')['location'][0])
        self.receive('10', location=self.silo)
        lot = self.lot()
        self.assertIn('is inactive', self.refused(
            services.transfer, self.user, source=self.silo, lot=lot, destination=self.store, day=self.day(1),
            quantity=D(5))['destination'][0])
        self.assertIn('future', self.refused(self.receive, '10', days_ago=-1, location=self.silo)['date'][0])
        self.assertIn('31 days back', self.refused(self.receive, '10', days_ago=32, location=self.silo)['date'][0])
        with correction_window(60):
            self.assertIn('60 days back', self.refused(self.receive, '10', days_ago=61, location=self.silo)['date'][0])
        self.silo.soft_delete(self.user)
        self.assertIn('is deleted', self.refused(self.receive, '10', location=self.silo)['location'][0])

    def test_the_supplier_must_supply_the_items_category_and_keeps_it(self):
        errors = self.refused(self.receive, '10', supplier=self.vet)
        self.assertIn('is not a supplier of feed', errors['supplier'][0])
        self.receive('10')
        self.mill.supplies = ['transport']
        with self.assertRaises(Exception) as caught:
            self.mill.full_clean()
        self.assertIn('1 delivery or return of the store names it for “Feed”', str(caught.exception))

    def test_a_form_sent_twice_records_once(self):
        token = __import__('uuid').uuid4()
        first = self.receive('10', token=token)
        with self.assertRaises(services.AlreadyRecorded) as caught:
            self.receive('10', token=token)
        self.assertEqual(caught.exception.operation, first)
        self.assertEqual(InventoryOperation.objects.count(), 1)

    def test_a_transfer_between_sites_is_dated_on_both_clocks(self):
        self.receive('100', days_ago=10)
        moved = services.transfer(self.user, source=self.store, lot=self.lot(), destination=self.far,
                                  day=self.day(2), quantity=D(40))
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.far)), (60, 40))
        self.assertIn('Choose another location', self.refused(
            services.transfer, self.user, source=self.store, lot=self.lot(), destination=self.store,
            day=self.day(1), quantity=D(1))['destination'][0])
        self.assertEqual(moved.lines.count(), 2)

    def test_the_database_refuses_what_the_service_would(self):
        self.receive('10')
        line = InventoryLine.objects.get()
        with rewriting(InventoryLine):
            for change in ({'quantity': D(-1)}, {'kind': 'out'}, {'currency': 'NOK'}, {'pair': 1}):
                with self.subTest(change=change), self.assertRaises(IntegrityError), transaction.atomic():
                    InventoryLine.objects.filter(pk=line.pk).update(**change)
        operation = InventoryOperation.objects.get()
        for change in ({'supplier': None}, {'reason': 'expired'}, {'location': self.store}):
            with self.subTest(change=change), self.assertRaises(IntegrityError), transaction.atomic():
                InventoryOperation.objects.filter(pk=operation.pk).update(**change)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InventoryItem.objects.create(feed=None, unit='kg')
        other = Feed.objects.create(name='Starter 1', code='ST-1', feed_type='starter')
        with self.assertRaises(IntegrityError), transaction.atomic():
            InventoryItem.objects.create(feed=other, unit='units')


class SameDayCountTests(StoreTestCase):
    """5-G3 (REVIEW-04-05, F2): what happened after a count, dated its day, comes after it: a transfer out moves what was
    counted (folded before it, it added kilos that do not exist), and a lot the count found leaves the same day. The time
    it happened says so (REVIEW-2 of core-fixes-3: the truth is the time it happened)."""

    def test_a_transfer_after_a_same_day_count_moves_what_was_counted(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(470))],
                                 at=time(10, 0))
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(2), quantity=D(400),
                          at=time(14, 0))
        # the count found 30 kg missing; the 400 kg moved after it leave 70 kg in WH-1: 470 kg in all, none made
        self.assertEqual(read.count_variances(counted), [(lot, D(500), D(470), D(-30))])
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.far)), (70, 400))
        self.assertStoreAddsUp()

    def test_a_lot_a_count_found_is_written_off_the_same_day(self):
        self.receive('100', days_ago=5)
        self.receive('20', days_ago=5, number='L2', location=self.silo)
        found = self.lot('L2')
        services.count(self.user, location=self.store, day=self.day(2), lines=[(self.lot(), D(100)), (found, D(20))],
                       at=time(10, 0))
        self.assertEqual(self.on_hand(self.store, 'L2', day=self.day(2)), 20)
        services.write_off(self.user, location=self.store, lot=found, day=self.day(2), quantity=D(20), reason='expired',
                           at=time(15, 0))
        self.assertEqual((self.on_hand(self.store, 'L2'), self.on_hand(self.store)), (0, 100))
        self.assertStoreAddsUp()

    def test_what_happened_before_a_count_is_in_its_book(self):
        # the count's own rule (Q-S7) as it was: a departure before it, dated its day, is in the book it reads
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100), reason='samples',
                       at=time(9, 0))
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(390))],
                                 at=time(16, 0))
        self.assertEqual(read.count_variances(counted), [(lot, D(400), D(390), D(-10))])
        self.assertEqual(self.on_hand(self.store), 390)


class CurrencyTests(StoreTestCase):
    def test_a_currency_that_is_not_a_three_letter_code_is_refused_before_the_database(self):
        # G-B (REVIEW-04-05): the service checked only that a cost and a currency come together; "kr" reached the
        # database's check and was a server error. One rule, the check's own (farm.models.feed.CURRENCY).
        expiry = self.today + timedelta(days=60)
        for currency in ('kr', 'N K', 'N1K', 'NOKK'):
            with self.subTest(currency=currency):
                errors = self.refused(services.receive, self.user, supplier=self.mill, day=self.day(2), lines=[
                    (self.feed, 'L1', expiry, self.store, D(10), D(3), currency)])
                self.assertEqual(errors, {'lines': ['The currency is a three-letter code, e.g. NOK or EUR.']})
        self.receive('10', cost='3', currency='eur')                         # a code typed in lower case is the code
        self.assertEqual(list(InventoryLine.objects.values_list('currency', flat=True)), ['EUR'])


class IntegrityTests(StoreTestCase):
    def test_check_inventory_reports_rows_that_got_past_the_service(self):
        self.receive('100')
        lot = self.lot()
        taken = services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(40),
                               reason='samples')
        call_command('check_inventory', stdout=io.StringIO())
        with rewriting(InventoryLine):
            InventoryLine.objects.filter(operation=taken).update(quantity=D(-140))
        InventoryOperation.objects.filter(pk=taken.pk).update(kind='write_off', reason='spilled')
        found = integrity.problems()
        self.assertTrue(any('takes its lot below 0' in problem for problem in found), found)
        with self.assertRaisesMessage(Exception, 'problem(s) in the store'):
            call_command('check_inventory', stdout=io.StringIO())


class ConcurrencyTests(StoreFixtures, TransactionTestCase):
    """Two write-offs of the same stock at once: the item's lock makes them take turns, so the second sees the
    first and only one passes."""

    serialized_rollback = True      # the rows migrations write (the equipment types) come back for later tests

    def test_two_departures_at_once_cannot_take_the_same_stock(self):
        case = self
        case.receive('100')
        lot = case.lot()
        results, gate = [], threading.Barrier(2)

        def take():
            gate.wait()
            try:
                services.write_off(case.user, location=case.store, lot=lot, day=case.day(1), quantity=D(60),
                                   reason='spilled')
                results.append('ok')
            except Exception as error:     # noqa: BLE001  the refusal is the expected outcome of one of them
                results.append(type(error).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=take) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), ['ValidationError', 'ok'])
        self.assertEqual(InventoryOperation.objects.filter(kind='write_off').count(), 1)
        self.assertEqual(case.on_hand(case.store), 40)


class OccurrenceTimeTests(StoreTestCase):
    """The truth is the time it happened (the coordinator's call on REVIEW-2 of core-fixes-3, MVP-READY): every entry and
    every count is placed in its day at the time it happened (`ordered_at`), and the fold orders by it (ties: as
    entered). A move dated a day that has a count at any of its locations says its time ("This day has a count: WH-1 at
    10:00. What time did this happen?", no default), refused without it; a count of a past day says its own. One answer
    about "the latest count" could not be right (H2-1: two counts on one day, a transfer between two counted
    locations); "Enter again" keeps the voided entry's time only on the same day and the same locations (H2-2), and a
    count entered again keeps its own, so what was entered meanwhile keeps its time too (H2-3)."""

    def count(self, location, quantity, at, lot='L1', days_ago=2, **fields):
        return services.count(self.user, location=location, day=self.day(days_ago),
                              lines=[(self.lot(lot), D(quantity))], at=at, **fields)

    def issue(self, quantity, at=None, days_ago=2, **fields):
        return services.issue(self.user, location=self.store, lot=self.lot(), day=self.day(days_ago),
                              quantity=D(quantity), reason='samples', at=at, **fields)

    # ---- H2-1: two counts on one day ---------------------------------------------------------------------------
    def test_a_transfer_before_both_counts_of_a_stock_take_is_before_both(self):
        self.receive('500', days_ago=5)
        self.receive('200', days_ago=5, location=self.silo)
        self.count(self.store, '400', time(10, 0))
        self.count(self.silo, '300', time(10, 30))
        lot = self.lot()
        self.assertEqual(self.refused(services.transfer, self.user, source=self.store, lot=lot, destination=self.silo,
                                      day=self.day(2), quantity=D(100)),
                         {'at': ['This day has a count: WH-1 at 10:00, SI-1 at 10:30. What time did this happen?']})
        services.transfer(self.user, source=self.store, lot=lot, destination=self.silo, day=self.day(2),
                          quantity=D(100), at=time(8, 0))
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (400, 300))
        services.transfer(self.user, source=self.store, lot=lot, destination=self.silo, day=self.day(2),
                          quantity=D(50), at=time(14, 0))                       # after both: from what was counted
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (350, 350))
        self.assertStoreAddsUp()

    def test_a_delivery_split_over_two_counted_locations_before_both_counts_is_counted_once(self):
        self.receive('500', days_ago=5)
        self.count(self.store, '600', time(10, 0))
        self.count(self.silo, '100', time(10, 30))
        expiry = self.today + timedelta(days=60)
        services.receive(self.user, supplier=self.mill, day=self.day(2), at=time(7, 0), lines=[
            (self.feed, 'L1', expiry, self.store, D(100), None, ''),
            (self.feed, 'L1', expiry, self.silo, D(100), None, '')])
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (600, 100))

    def test_an_issue_before_two_counts_of_one_location_leaves_both_without_a_variance(self):
        self.receive('1000', days_ago=5)
        first = self.count(self.store, '900', time(10, 0))
        second = self.count(self.store, '900', time(16, 0))
        self.issue('100', at=time(8, 0))
        lot = self.lot()
        self.assertEqual((read.count_variances(first), read.count_variances(second)),
                         ([(lot, D(900), D(900), D(0))], [(lot, D(900), D(900), D(0))]))

    # ---- H1, as the time says it ----------------------------------------------------------------------------------
    def test_a_delivery_corrected_after_the_count_keeps_its_time(self):
        self.receive('1500', days_ago=5)
        morning = self.receive('100', days_ago=2, at=time(7, 0))
        counted = self.count(self.store, '1570', time(16, 0))                 # 1600 in the book: 30 kg short
        services.void(self.user, morning, 'Wrong lot number')
        self.receive('100', days_ago=2, replaces=morning)
        self.assertEqual(self.on_hand(self.store), 1570)
        self.assertEqual(read.count_variances(counted), [(self.lot(), D(1600), D(1570), D(-30))])

    def test_an_issue_corrected_after_the_count_keeps_its_time(self):
        self.receive('500', days_ago=5)
        issued = self.issue('100', at=time(9, 0))
        counted = self.count(self.store, '400', time(16, 0))
        services.void(self.user, issued, 'Typed on the wrong lot')
        self.issue('100', replaces=issued)
        self.assertEqual(self.on_hand(self.store), 400)
        self.assertEqual(read.count_variances(counted), [(self.lot(), D(400), D(400), D(0))])

    # ---- H2-2: entered again on another day or at another place -----------------------------------------------
    def test_an_entry_entered_again_on_another_day_is_asked_its_time(self):
        self.receive('1500', days_ago=5)
        issued = self.issue('100', at=time(9, 0), days_ago=3)                 # the wrong day, by mistake
        self.count(self.store, '1500', time(16, 0))
        services.void(self.user, issued, 'The wrong day')
        self.assertIn('at', self.refused(self.issue, '100', replaces=issued))  # day 2 has a count: no time kept
        self.issue('100', at=time(17, 0), replaces=issued)
        self.assertEqual(self.on_hand(self.store), 1400)

    def test_an_entry_entered_again_at_another_place_is_asked_its_time(self):
        self.receive('1500', days_ago=5)
        self.receive('100', days_ago=5, location=self.silo)
        issued = services.issue(self.user, location=self.silo, lot=self.lot(), day=self.day(2), quantity=D(10),
                                reason='samples', at=time(9, 0))
        self.count(self.store, '1500', time(16, 0))
        services.void(self.user, issued, 'The wrong location')
        self.assertIn('at', self.refused(self.issue, '10', replaces=issued))
        self.issue('10', at=time(17, 0), replaces=issued)
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (1490, 100))

    # ---- H2-3: a count entered again ------------------------------------------------------------------------------
    def test_a_count_entered_again_keeps_its_time_and_what_was_entered_meanwhile_keeps_its_own(self):
        self.receive('1500', days_ago=5)
        counted = self.count(self.store, '1570', time(16, 0))                 # a morning delivery of 100, forgotten
        services.void(self.user, counted, 'A delivery was forgotten')
        # a voided count not yet entered again still asks the time of what is entered on its day
        self.assertIn('at', self.refused(self.receive, '100', days_ago=2))
        self.receive('100', days_ago=2, at=time(7, 0))
        self.issue('70', at=time(17, 0))                                      # after the count
        self.count(self.store, '1570', None, replaces=counted)                # its own time, 16:00
        self.assertEqual(self.on_hand(self.store), 1500)
        self.assertEqual(read.count_variances(InventoryOperation.objects.get(replaces=counted)),
                         [(self.lot(), D(1600), D(1570), D(-30))])

    # ---- the rules of the time ------------------------------------------------------------------------------------
    def test_a_count_of_a_past_day_says_its_time_and_one_of_today_is_counted_now(self):
        self.receive('500', days_ago=5)
        self.assertEqual(self.refused(self.count, self.store, '500', None),
                         {'at': ['What time was it counted?']})
        today = services.count(self.user, location=self.store, day=self.today, lines=[(self.lot(), D(500))])
        self.assertEqual(today.ordered_at.second, 0)                          # a minute, as any time said

    def test_a_time_still_to_come_is_refused(self):
        # the clock held at noon of today, so the hour to come is always today's (REVIEW-3: near midnight it asserted nothing)
        from unittest import mock

        from core.testing import CLOCK
        self.receive('500', days_ago=5)
        noon = datetime.combine(self.today, time(12, 0), tzinfo=zone_of(self.bergen))
        with mock.patch(CLOCK, return_value=noon):
            self.assertEqual(self.refused(self.issue, '10', at=time(13, 0), days_ago=0),
                             {'at': ['That time has not come yet.']})

    def test_an_entry_back_dated_to_a_day_with_no_count_is_in_the_book_of_a_count_entered_for_it_later(self):
        # every operation is placed inside its own day: unasked on a past day with no count, at its start, so a count
        # of that day entered later at 10:00 has it in its book (as main read it), never a delivery on top of the count
        self.receive('500', days_ago=5)
        late = self.receive('100', days_ago=2)
        self.assertEqual(timezone.localtime(late.ordered_at, zone_of(self.bergen)).date(), self.day(2))
        counted = self.count(self.store, '600', time(10, 0))
        self.assertEqual(read.count_variances(counted), [(self.lot(), D(600), D(600), D(0))])
        self.assertEqual(self.on_hand(self.store), 600)

    def test_a_time_is_read_on_the_clock_of_the_site_it_leaves(self):
        # a transfer between sites of two zones: the counts are listed, and the time read, on the source's clock
        self.tromso.timezone = 'America/New_York'
        self.tromso.save()
        self.receive('500', days_ago=5)
        self.receive('100', days_ago=5, location=self.far)
        services.count(self.user, location=self.far, day=self.day(2), lines=[(self.lot(), D(100))], at=time(10, 0))
        asked = self.refused(services.transfer, self.user, source=self.store, lot=self.lot(), destination=self.far,
                             day=self.day(2), quantity=D(50))
        in_bergen = (datetime.combine(self.day(2), time(10, 0), tzinfo=zone_of(self.tromso))
                     .astimezone(zone_of(self.bergen)).strftime('%H:%M'))
        self.assertEqual(asked, {'at': [f'This day has a count: TR-1 at {in_bergen}. What time did this happen?']})
        services.transfer(self.user, source=self.store, lot=self.lot(), destination=self.far, day=self.day(2),
                          quantity=D(50), at=time(12, 0))                 # 12:00 in Bergen: 06:00 in New York, before
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.far)), (450, 100))

    def test_an_entry_dated_before_the_counts_day_is_asked_nothing(self):
        self.receive('1500', days_ago=5)
        self.count(self.store, '1470', time(16, 0))
        self.receive('100', days_ago=3)
        self.assertEqual(self.on_hand(self.store), 1470)

    def test_only_a_voided_entry_of_the_same_kind_is_entered_again_and_only_once(self):
        self.receive('1500', days_ago=5)
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(10),
                                reason='samples')
        message = {'replaces': ['Only a voided operation of the same kind is entered again in its place, once.']}
        self.assertEqual(self.refused(services.issue, self.user, location=self.store, lot=lot, day=self.day(1),
                                      quantity=D(10), reason='samples', replaces=issued), message)
        services.void(self.user, issued, 'Typed twice')
        self.assertEqual(self.refused(services.write_off, self.user, location=self.store, lot=lot, day=self.day(1),
                                      quantity=D(10), reason='spilled', replaces=issued), message)
        services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(10), reason='samples',
                       replaces=issued)
        self.assertEqual(self.refused(services.issue, self.user, location=self.store, lot=lot, day=self.day(1),
                                      quantity=D(10), reason='samples', replaces=issued),
                         {'replaces': ['It was already entered again.']})


class OldReadingTests(StoreTestCase):
    """M2 (REVIEW-1 of core-fixes-3): a count now cuts its day in the order of its entries, so a ledger written before
    reads differently where an entry dated a count's day was typed after it. `check_inventory` names every item whose
    balance the two readings give differently, with both and the difference; and a shortfall of the past (older than
    the correction window, which no void can reach) no longer stops every later write of its item: a write is refused
    only for a shortfall it makes or deepens."""

    def changed_later(self):
        """This test's entries as a farm's ledger written before the release: marked so by the migrations (their places
        kept, so the new reading is the one these entries were given)."""
        from farm import withdrawal_gate
        from farm.models import FeedingRecord
        InventoryOperation.all_objects.update(legacy=True)
        with withdrawal_gate.opened('test: the mark farm 0063 sets on the records it finds'):
            FeedingRecord.all_objects.update(legacy=True)

    def test_check_inventory_compares_the_whole_book_feeding_and_variances_included(self):
        # H2-4 (REVIEW-2 of core-fixes-3): WH-1 counted 500, then 400 moved out typed after the count, 300 kg fed on
        # Bergen the next day, WH-1 counted 200 the day after; SI-1 holds another lot. The lines alone end the same;
        # the feeding drawn from SI-1 and both counts' variances do not
        stock_fish(self.user, Tank.objects.create(
            name='Tank 1', code='T-01', kind='tank', production_department=self.hall, water_type='freshwater',
            status='preparing', shape='rectangular', material='fiberglass', length=10, width=5, depth=2,
            max_density_kg_m3=50), count=8000, weight='500', days_ago=20, species=make_species())
        self.receive('500', days_ago=6, expiry_in=20)
        self.receive('500', days_ago=6, number='L2', expiry_in=40, location=self.silo)
        lot = self.lot()
        first = services.count(self.user, location=self.store, day=self.day(4), lines=[(lot, D(500))], at=time(10, 0))
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(4),
                          quantity=D(400), at=time(14, 0))
        may_record(self.user, 'add_feedingrecord')
        feeding_services.record_feeding(self.user, unit=Tank.objects.get(code='T-01'), day=self.day(3), feed=self.feed,
                                        amount_kg=D(300), ack=True)
        second = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(200))],
                                at=time(10, 0))
        self.assertEqual((self.on_hand(self.silo, 'L2'), [row[3] for row in read.count_variances(first)],
                          [row[3] for row in read.count_variances(second)]), (300, [0], [200]))
        self.changed_later()
        said = ['Grower 4 (GR-4) in SI-1: 500 kg read before, 300 kg now (-200 kg).',
                f'Grower 4 (GR-4), lot L1, in WH-1, counted {self.day(4).strftime("%d.%m.%Y")}: a variance of +400 kg '
                f'read before, 0 kg now.',
                f'Grower 4 (GR-4), lot L1, in WH-1, counted {self.day(2).strftime("%d.%m.%Y")}: a variance of 0 kg read '
                f'before, +200 kg now.']
        self.assertEqual(integrity.reading_changes(), said)
        out = io.StringIO()
        call_command('check_inventory', stdout=out)
        for line in said:
            self.assertIn(line, out.getvalue())

    def test_check_inventory_reads_only_what_was_entered_before_the_change_or_as_of_a_moment(self):
        # a correct entry made after inventory 0003 (the time it happened said) is never listed; --as-of reads to then
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(470))], at=time(10, 0))
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(2),
                          quantity=D(400), at=time(14, 0))
        self.assertEqual(integrity.reading_changes(), [])
        out = io.StringIO()
        call_command('check_inventory', stdout=out)
        self.assertNotIn('read before', out.getvalue())
        said = ['Grower 4 (GR-4) in WH-1: 470 kg read before, 70 kg now (-400 kg).',
                f'Grower 4 (GR-4), lot L1, in WH-1, counted {self.day(2).strftime("%d.%m.%Y")}: a variance of +370 kg '
                f'read before, -30 kg now.']
        later = timezone.now() + timedelta(minutes=1)
        self.assertEqual(integrity.reading_changes(as_of=later), said)
        out = io.StringIO()
        call_command('check_inventory', as_of=later.isoformat(), stdout=out)
        for line in said:
            self.assertIn(line, out.getvalue())

    def test_a_shortfall_of_the_past_does_not_stop_a_write_but_one_it_makes_or_deepens_does(self):
        self.receive('100', days_ago=1)
        lot = self.lot()
        old = InventoryOperation.objects.create(kind='write_off', date=self.day(60), reason='spilled',
                                                created_by=self.user, updated_by=self.user)
        InventoryLine.objects.create(operation=old, lot=lot, location=self.store, kind='out', quantity=D(-30))
        self.receive('20', days_ago=1)                                # the old shortfall is not this write's
        self.assertEqual(self.on_hand(self.store), 90)
        services.issue(self.user, location=self.store, lot=lot, day=self.day(0), quantity=D(90), reason='samples')
        self.assertIn('quantity', self.refused(services.issue, self.user, location=self.store, lot=lot,
                                               day=self.day(0), quantity=D(5), reason='samples'))


class ShortfallEveryPointTests(StoreTestCase):
    """H2-7 (REVIEW-2 of core-fixes-3): a write is refused for a shortfall it makes or deepens at any point in time after
    it, each stage of a day (between two counts of a location) on its own: one lowest balance a day let an older
    shortfall before a count hide a new one after it."""

    def test_a_new_shortfall_after_a_count_is_refused_though_an_older_one_sits_before_it_that_day(self):
        self.receive('100', days_ago=5)
        lot = self.lot()
        old = InventoryOperation.objects.create(
            kind='write_off', date=self.day(1), reason='spilled', created_by=self.user, updated_by=self.user,
            ordered_at=datetime.combine(self.day(1), time(8, 0), tzinfo=zone_of(self.bergen)))
        InventoryLine.objects.create(operation=old, lot=lot, location=self.store, kind='out', quantity=D(-600))
        services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(1000))], at=time(10, 0))
        self.assertEqual(self.refused(services.issue, self.user, location=self.store, lot=lot, day=self.day(1),
                                      quantity=D(1200), reason='samples', at=time(11, 0)),
                         {'quantity': [f'Only 1,000 kg of Grower 4 (GR-4), lot L1, are in WH-1 on '
                                       f'{self.day(1).strftime("%d.%m.%Y")}.']})
        services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(1000), reason='samples',
                       at=time(11, 0))
        self.assertEqual(self.on_hand(self.store), 0)


class StoreLockOrderTests(StoreTestCase):
    """H2-10 (REVIEW-2 of core-fixes-3): a void and an entry entered again in the voided one's place lock in one order,
    the items, then the locations, then the operation: a second Void from a stale page racing the Enter again waits
    for it instead of a deadlock Postgres breaks."""

    def locks(self, call):
        import re

        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as seen:
            call()
        order = []
        for query in seen.captured_queries:
            if ' FOR UPDATE' in query['sql'] or ' FOR NO KEY UPDATE' in query['sql']:
                table = re.search(r'FROM "(\w+)"', query['sql']).group(1)
                if table not in order:
                    order.append(table)
        return order

    def test_a_void_and_an_entry_entered_again_lock_the_operation_after_the_items_and_the_locations(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(10),
                                reason='samples')
        voiding = self.locks(lambda: services.void(self.user, issued, 'Typed on the wrong lot'))
        again = self.locks(lambda: services.issue(self.user, location=self.store, lot=lot, day=self.day(1),
                                                  quantity=D(10), reason='samples', replaces=issued))
        for name, order in (('void', voiding), ('enter again', again)):
            with self.subTest(name):
                self.assertLess(order.index('inventory_items'), order.index('inventory_operations'), order)
                self.assertLess(order.index('storage_locations'), order.index('inventory_operations'), order)


class EnteredAgainTests(StoreTestCase):
    """R3-H1 (REVIEW-3 of core-fixes-3): entered again in its place, an entry keeps its order of entry as well as its
    time, so at a count's minute it stays on its side of the count: every time is cut to the minute, so two of one
    minute are routine (the story's 17:30, today's "now")."""

    def test_an_issue_entered_again_at_the_counts_minute_stays_before_it(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100),
                                reason='samples', at=time(16, 0))
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(400))],
                                 at=time(16, 0))
        services.void(self.user, issued, 'Typed on the wrong lot')
        again = services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100),
                               reason='samples', replaces=issued)
        self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                         (400, [(lot, D(400), D(400), D(0))]))
        # the same time said again keeps its order of entry too
        services.void(self.user, again, 'Once more')
        services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100), reason='samples',
                       at=time(16, 0), replaces=again)
        self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                         (400, [(lot, D(400), D(400), D(0))]))

    def test_a_count_entered_again_at_its_minute_stays_before_what_came_after_it(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(500))],
                                 at=time(16, 0))
        services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100), reason='samples',
                       at=time(16, 0))
        services.void(self.user, counted, 'Recount the same')
        again = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(500))],
                               replaces=counted)
        self.assertEqual((self.on_hand(self.store), read.count_variances(again)),
                         (400, [(lot, D(500), D(500), D(0))]))

    def test_now_twice_in_one_minute_and_the_first_entered_again(self):
        from unittest import mock

        from core.testing import CLOCK
        self.receive('500', days_ago=5)
        lot = self.lot()
        first = timezone.localtime(timezone.now(), zone_of(self.bergen)).replace(second=20, microsecond=0)
        with mock.patch(CLOCK, return_value=first):
            issued = services.issue(self.user, location=self.store, lot=lot, day=self.today, quantity=D(100),
                                    reason='samples')
        with mock.patch(CLOCK, return_value=first + timedelta(seconds=20)):
            counted = services.count(self.user, location=self.store, day=self.today, lines=[(lot, D(400))])
            services.void(self.user, issued, 'Typed on the wrong lot')
            services.issue(self.user, location=self.store, lot=lot, day=self.today, quantity=D(100),
                           reason='samples', replaces=issued)
            self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                             (400, [(lot, D(400), D(400), D(0))]))


class FeedingAtItsTimeTests(StoreTestCase):
    """R3-H2 (REVIEW-3 of core-fixes-3), the coordinator's call: the truth is the time it happened, for feeding too. A
    feeding is drawn at its time through the same fold, so feed given after a mid-day count comes after it (it was
    drawn before every count of its day: the 10:00 count that found the true 950 read +50, and 50 kg stayed in the
    book); a feeding with no time follows the rule of any entry."""

    def setUp(self):
        super().setUp()
        self.unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                        water_type='freshwater', status='preparing', shape='rectangular',
                                        material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, self.unit, count=8000, weight='500', days_ago=20, species=make_species())
        may_record(self.user, 'add_feedingrecord')

    def feed_fish(self, kilos, days_ago, at=None):
        return feeding_services.record_feeding(self.user, unit=self.unit, day=self.day(days_ago), feed=self.feed,
                                               amount_kg=D(kilos), time=at, ack=True)

    def test_the_ten_oclock_count_reads_what_was_there_and_the_afternoon_feeding_comes_after_it(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        self.feed_fish('50', days_ago=2, at=time(8, 0))
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(950))],
                                 at=time(10, 0))
        self.feed_fish('50', days_ago=2, at=time(15, 0))
        self.assertEqual(read.count_variances(counted), [(lot, D(950), D(950), D(0))])
        self.assertEqual(self.on_hand(self.silo), 900)
        ten = datetime.combine(self.day(2), time(10, 0), tzinfo=zone_of(self.bergen))
        self.assertEqual(read.book_at(self.silo, self.day(2), ten), [(lot, D(950))])      # the dialog's "book then"

    def test_a_feeding_of_the_counts_minute_recorded_after_it_comes_after_it(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                                 at=time(10, 0))
        self.feed_fish('50', days_ago=2, at=time(10, 0))
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(1000), D(1000), D(0))], 950))

    def test_a_feeding_with_no_time_entered_again_keeps_its_place(self):
        # the coordinator's call after REVIEW-3: as a store entry entered again, on its day in its unit
        from unittest import mock

        from core.testing import CLOCK
        from farm.feeding import services as feeding

        may_record(self.user, 'delete_feedingrecord')
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        zone = zone_of(self.bergen)

        def at(hour):
            return mock.patch(CLOCK, return_value=datetime.combine(self.today, time(hour, 0), tzinfo=zone))
        with at(8):
            fed = self.feed_fish('50', days_ago=0)                          # no time: placed at 08:00
        with at(9):
            counted = services.count(self.user, location=self.silo, day=self.today, lines=[(lot, D(950))])
        with at(10):
            feeding.void_feeding(self.user, fed, 'Typed the wrong feeder')
            feeding.record_feeding(self.user, unit=self.unit, day=self.today, feed=self.feed, amount_kg=D(50),
                                   ack=True, replaces=fed)
            self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                             ([(lot, D(950), D(950), D(0))], 950))

    def test_a_feeding_recorded_under_a_held_past_clock_is_not_old(self):
        # the coordinator after REVIEW-3: what is old is marked by the migrations, never judged by comparing a moment
        # with the migration's (a held or skewed clock would)
        from datetime import date
        from unittest import mock

        from core.testing import CLOCK
        from farm import withdrawal_gate
        from farm.models import FeedingRecord
        held = datetime(2020, 1, 6, 12, 0, tzinfo=zone_of(self.bergen))
        with mock.patch(CLOCK, return_value=held), withdrawal_gate.opened('test fixture: a feeding row of 2020'):
            record = FeedingRecord.objects.create(unit=self.unit, date=date(2020, 1, 6), feed=self.feed,
                                                  amount_kg=D(10), created_by=self.user, updated_by=self.user)
        self.assertEqual(read._feeding([self.feed.pk])[self.feed.pk],
                         [(self.bergen.pk, date(2020, 1, 6), (held, record.created_at), D(10))])

    def test_a_back_dated_feeding_with_no_time_is_at_the_start_of_its_day(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(970))],
                                 at=time(10, 0))
        self.feed_fish('30', days_ago=2)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(970), D(970), D(0))], 970))


class TransitionTests(StoreTestCase):
    """The release never rewrites history (the coordinator's call on REVIEW-3 of core-fixes-3): inventory 0004 places
    every existing row so the fold reads the ledger as main did (its day's moves, then its counts, in the order typed;
    its feeding before its counts); an entry made since on a day with such a count, whose time was not given, is asked
    on which side of it it happened, with no default (L1 and L2 of REVIEW-3: the place guessed was wrong one way or
    the other)."""

    def typed(self, *operations_typed):
        """The operations as rows written before inventory 0003, each typed at (day, time) on the site's clock, placed
        by 0004's own step; the release then came after them."""
        from types import SimpleNamespace

        from django.db import connection
        for operation, day, at in operations_typed:
            InventoryOperation.all_objects.filter(pk=operation.pk).update(
                created_at=datetime.combine(day, at, tzinfo=zone_of(self.bergen)))
        MIGRATION.place_existing(django_apps, SimpleNamespace(connection=connection))

    def test_an_old_count_typed_the_next_morning_reads_as_main_read_it(self):
        # an issue of day 2 typed that day at 10:00, the count of day 2 typed on day 1 at 09:00: main read the count
        # last, 400 and 0; so does the book after the release, and check_inventory names nothing
        self.receive('500', days_ago=5)
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100),
                                reason='samples', at=time(10, 0))
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(400))],
                                 at=time(17, 0))
        self.typed((issued, self.day(2), time(10, 0)), (counted, self.day(1), time(9, 0)))
        self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                         (400, [(lot, D(400), D(400), D(0))]))
        self.assertEqual((integrity.placement_changes(), integrity.reading_changes()), ([], []))
        self.assertEqual((InventoryOperation.objects.get(pk=counted.pk).time_given,
                          InventoryOperation.objects.get(pk=counted.pk).legacy), (False, True))

    def test_an_issue_on_the_day_of_an_old_count_is_asked_its_side_and_the_answer_places_it(self):
        # L1: the count of day 2 typed on day 1 at 09:00 (it found 500); an issue of day 2 entered after the release
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(500))],
                                 at=time(17, 0))
        self.typed((counted, self.day(1), time(9, 0)))

        def issue(**fields):
            return services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100),
                                  reason='samples', **fields)
        self.assertEqual(self.refused(issue), {'side': [
            'This day has a count whose time was not given: WH-1 (time not given). Did this happen before or after '
            'it?']})
        self.assertEqual(self.refused(issue, at=time(18, 0)), self.refused(issue))      # a time does not answer it
        after = issue(side='after')                                                     # it happened after: true
        self.assertEqual(self.on_hand(self.store), 400)
        services.void(self.user, after, 'For the other answer')
        issue(side='before')                                                            # the count saw it
        self.assertEqual(self.on_hand(self.store), 500)

    def test_a_delivery_on_the_day_of_an_old_count_is_asked_its_side_and_the_answer_places_it(self):
        # L2: the count of day 2 typed on day 1 found 600 with the morning's delivery of 100, typed after the release
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(600))],
                                 at=time(17, 0))
        self.typed((counted, self.day(1), time(9, 0)))
        delivered = self.receive('100', days_ago=2, side='before')                      # it came before: true
        self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                         (600, [(lot, D(600), D(600), D(0))]))
        services.void(self.user, delivered, 'For the other answer')
        self.receive('100', days_ago=2, side='after')
        self.assertEqual(self.on_hand(self.store), 700)

    def test_an_old_delivery_typed_the_next_morning_is_in_a_new_counts_book(self):
        # L2 as the review ran it: the delivery is old, the count of its day is entered after the release at 17:00
        self.receive('500', days_ago=5)
        lot = self.lot()
        delivered = self.receive('100', days_ago=2, at=time(7, 0))
        self.typed((delivered, self.day(1), time(9, 0)))
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(600))],
                                 at=time(17, 0))
        self.assertEqual((self.on_hand(self.store), read.count_variances(counted)),
                         (600, [(lot, D(600), D(600), D(0))]))

    def test_a_day_with_an_untimed_and_a_timed_count_asks_both(self):
        self.receive('500', days_ago=5)
        self.receive('100', days_ago=5, location=self.silo)
        lot = self.lot()
        old = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(500))], at=time(17, 0))
        self.typed((old, self.day(1), time(9, 0)))
        services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(100))], at=time(10, 0))
        asked = self.refused(services.transfer, self.user, source=self.store, lot=lot, destination=self.silo,
                             day=self.day(2), quantity=D(50))
        self.assertEqual(sorted(asked), ['at', 'side'])
        services.transfer(self.user, source=self.store, lot=lot, destination=self.silo, day=self.day(2),
                          quantity=D(50), side='after', at=time(12, 0))
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (450, 150))


class ShortfallPerLineTests(StoreTestCase):
    """R3-L1 (REVIEW-3 of core-fixes-3): every departure is judged on its own balance before and after a write. A stage's
    lowest balance was re-keyed when a count was added or voided: a void that left an issue short was taken, and a count
    that made an old shortfall shallower was refused."""

    def old_write_off(self, quantity, at):
        old = InventoryOperation.objects.create(
            kind='write_off', date=self.day(1), reason='spilled', created_by=self.user, updated_by=self.user,
            ordered_at=datetime.combine(self.day(1), at, tzinfo=zone_of(self.bergen)))
        InventoryLine.objects.create(operation=old, lot=self.lot(), location=self.store, kind='out', quantity=-D(quantity))

    def test_a_count_that_leaves_an_old_shortfall_shallower_is_taken(self):
        self.receive('100', days_ago=5)
        self.old_write_off('600', time(8, 0))                        # -500 in the book, older than any write here
        try:
            services.count(self.user, location=self.store, day=self.day(1), lines=[(self.lot(), D(200))],
                           at=time(7, 0))
            refused = None
        except ValidationError as error:
            refused = error.message_dict
        self.assertIsNone(refused)

    def test_a_void_of_a_count_that_leaves_a_later_issue_short_is_refused(self):
        self.receive('100', days_ago=5)
        self.old_write_off('600', time(8, 0))
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(0))], at=time(10, 0))
        self.receive('600', days_ago=1, at=time(10, 30))
        services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(200), reason='samples',
                       at=time(11, 0))
        self.assertIn(NON_FIELD_ERRORS, self.refused(services.void, self.user, counted, 'Counted the wrong store'))


class CheckInventoryBoundsTests(StoreTestCase):
    """R3-L3 (REVIEW-3 of core-fixes-3): check_inventory reads the feeding recorded before its cutoff as it reads the
    operations, so a later feeding never turns its lines into others; and --as-of is today at the latest."""

    def test_a_feeding_recorded_after_the_cutoff_changes_nothing_it_lists(self):
        unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                   water_type='freshwater', status='preparing', shape='rectangular',
                                   material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, unit, count=8000, weight='500', days_ago=20, species=make_species())
        may_record(self.user, 'add_feedingrecord')
        self.receive('500', days_ago=6, expiry_in=20)
        self.receive('500', days_ago=6, number='L2', expiry_in=40, location=self.silo)
        lot = self.lot()
        services.count(self.user, location=self.store, day=self.day(4), lines=[(lot, D(500))], at=time(10, 0))
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(4),
                          quantity=D(400), at=time(14, 0))
        feeding_services.record_feeding(self.user, unit=unit, day=self.day(3), feed=self.feed, amount_kg=D(300),
                                        ack=True)
        services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(200))], at=time(10, 0))
        cutoff = timezone.now()
        said = integrity.reading_changes(as_of=cutoff)
        feeding_services.record_feeding(self.user, unit=unit, day=self.day(3), feed=self.feed, amount_kg=D(100),
                                        ack=True)
        self.assertEqual(integrity.reading_changes(as_of=cutoff), said)

    def test_an_as_of_after_today_is_refused(self):
        from django.core.management.base import CommandError
        later = (timezone.now() + timedelta(days=2)).isoformat()
        with self.assertRaisesMessage(CommandError, 'is after today'):
            call_command('check_inventory', as_of=later, stdout=io.StringIO())


class ReviewFourTests(StoreTestCase):
    """REVIEW-4 of core-fixes-3. R4-H1: entered again in its place, a count keeps the replaced one's recording moment as
    well as its time and order of entry, so a feeding of its minute stays on its side and the dialog's preview is the
    written book. R4-M2: a count with no time given (written before inventory 0003) stands after every feeding of its
    day, as main read it, whatever time the feeding says. R4-M1: a feeding written before farm 0063 and entered again on
    its day in its unit keeps that place."""

    def setUp(self):
        super().setUp()
        self.unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                        water_type='freshwater', status='preparing', shape='rectangular',
                                        material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, self.unit, count=8000, weight='500', days_ago=20, species=make_species())
        may_record(self.user, 'add_feedingrecord', 'delete_feedingrecord')

    def at(self, days_ago, hour, minute=0):
        from unittest import mock

        from core.testing import CLOCK
        return mock.patch(CLOCK, return_value=datetime.combine(self.day(days_ago), time(hour, minute),
                                                                tzinfo=zone_of(self.bergen)))

    def feed_fish(self, kilos, days_ago, at=None, **fields):
        return feeding_services.record_feeding(self.user, unit=self.unit, day=self.day(days_ago), feed=self.feed,
                                               amount_kg=D(kilos), time=at, ack=True, **fields)

    def old(self, *operations_typed):
        """The operations as rows written before inventory 0003, typed at (day, time), placed by 0004's own step."""
        from types import SimpleNamespace

        from django.db import connection
        for operation, days_ago, hour in operations_typed:
            InventoryOperation.all_objects.filter(pk=operation.pk).update(
                created_at=datetime.combine(self.day(days_ago), time(hour, 0), tzinfo=zone_of(self.bergen)))
        MIGRATION.place_existing(django_apps, SimpleNamespace(connection=connection))

    # ---- R4-H1 ------------------------------------------------------------------------------------------------
    def test_a_count_entered_again_keeps_its_recording_moment_against_a_feeding_of_its_minute(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        with self.at(2, 16, 30):
            counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                                     at=time(16, 0))
        with self.at(2, 17):
            self.feed_fish('50', days_ago=2, at=time(16, 0))               # said 16:00, recorded after the count
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(1000), D(1000), D(0))], 950))
        services.void(self.user, counted, 'Counted the wrong pallet')                # the next days
        page = self.client.get(f'{reverse("inventory:count")}?location={self.silo.pk}&replaces={counted.pk}',
                               headers={'X-Modal': '1'})
        again = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                               replaces=counted)
        written = read.count_variances(again)
        self.assertEqual((written, self.on_hand(self.silo)), ([(lot, D(1000), D(1000), D(0))], 950))
        self.assertEqual([(str(each), quantity) for _form, each, quantity in page.context['pairs']],
                         [(str(lot), written[0][1])])                    # the preview is the written book

    # ---- R4-M2 ------------------------------------------------------------------------------------------------
    def test_an_old_count_alone_on_its_day_stands_after_a_back_dated_feeding(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                                 at=time(18, 0))
        self.old((counted, 1, 8))                                       # typed the next morning, before the release
        self.feed_fish('50', days_ago=2)                                # back-dated, no time
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(950), D(1000), D(50))], 1000))

    def test_an_old_count_after_an_old_delivery_stands_after_a_back_dated_feeding(self):
        self.receive('900', days_ago=5, location=self.silo)
        lot = self.lot()
        delivered = self.receive('100', days_ago=2, location=self.silo, at=time(7, 0))
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                                 at=time(18, 0))
        self.old((delivered, 2, 7), (counted, 1, 8))
        self.feed_fish('50', days_ago=2)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(950), D(1000), D(50))], 1000))

    def test_a_feeding_said_before_noon_on_the_release_day_is_before_that_mornings_old_count(self):
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        counted = services.count(self.user, location=self.silo, day=self.day(1), lines=[(lot, D(950))],
                                 at=time(9, 0))
        self.old((counted, 1, 9))                                       # typed that morning, before the release
        self.feed_fish('50', days_ago=1, at=time(7, 0))                 # said 07:00, entered after the release
        self.feed_fish('30', days_ago=1, at=time(15, 0))                # said after the count: before it all the same
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(920), D(950), D(30))], 950))

    # ---- R4-M1: an old feeding entered again ------------------------------------------------------------------
    def test_an_old_feeding_entered_again_on_its_day_keeps_its_place_before_the_old_count(self):
        from farm import withdrawal_gate
        from farm.feeding import services as feeding
        from farm.models import FeedingRecord
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        with self.at(2, 15):
            fed = self.feed_fish('50', days_ago=2)                       # typed 15:00 that day
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(950))],
                                 at=time(16, 0))
        self.old((counted, 2, 16))
        with withdrawal_gate.opened('test: the mark farm 0063 sets on the records it finds'):
            FeedingRecord.all_objects.filter(pk=fed.pk).update(legacy=True)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),     # main's reading
                         ([(lot, D(950), D(950), D(0))], 950))
        feeding.void_feeding(self.user, fed, 'The wrong feeder')
        self.feed_fish('50', days_ago=2, replaces=fed)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(950), D(950), D(0))], 950))

    def test_an_old_feeding_entered_again_on_its_day_stays_before_a_count_said_earlier(self):
        # the release day: a feeding typed at 15:00 with no time before the release (drawn before its day's counts, as
        # main drew it), then a count said 10:00; entered again in its place, its time the same, it stays before the
        # count (it keeps the mark); with another time said it is placed at that time
        from farm import withdrawal_gate
        from farm.feeding import services as feeding
        from farm.models import FeedingRecord
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        with self.at(2, 15):
            fed = self.feed_fish('50', days_ago=2)
        with withdrawal_gate.opened('test: the mark farm 0063 sets on the records it finds'):
            FeedingRecord.all_objects.filter(pk=fed.pk).update(legacy=True)
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(950))],
                                 at=time(10, 0))
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),     # main's reading
                         ([(lot, D(950), D(950), D(0))], 950))
        feeding.void_feeding(self.user, fed, 'The wrong feeder')
        again = self.feed_fish('50', days_ago=2, replaces=fed)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(950), D(950), D(0))], 950))
        self.assertTrue(FeedingRecord.objects.get(pk=again.pk).legacy)          # the mark kept, with its time
        feeding.void_feeding(self.user, again, 'It was the evening meal')
        evening = self.feed_fish('50', days_ago=2, at=time(18, 0), replaces=again)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(1000), D(950), D(-50))], 900))
        self.assertFalse(FeedingRecord.objects.get(pk=evening.pk).legacy)

    def test_an_old_count_entered_again_in_its_place_stays_after_the_feeding_of_its_day(self):
        # entered again in its place, an old count keeps its mark with its time: a feeding said 07:00 stays before it,
        # in the written book and in the dialog's preview
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        counted = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                                 at=time(18, 0))
        self.old((counted, 1, 8))
        self.feed_fish('50', days_ago=2, at=time(7, 0))
        self.assertEqual(read.count_variances(counted), [(lot, D(950), D(1000), D(50))])
        services.void(self.user, counted, 'Counted the wrong silo')
        page = self.client.get(f'{reverse("inventory:count")}?location={self.silo.pk}&replaces={counted.pk}',
                               headers={'X-Modal': '1'})
        again = services.count(self.user, location=self.silo, day=self.day(2), lines=[(lot, D(1000))],
                               replaces=counted)
        self.assertEqual((read.count_variances(again), self.on_hand(self.silo)),
                         ([(lot, D(950), D(1000), D(50))], 1000))
        self.assertEqual([(str(each), quantity) for _form, each, quantity in page.context['pairs']],
                         [(str(lot), D(950))])
        self.assertTrue(InventoryOperation.objects.get(pk=again.pk).legacy)     # the mark kept, with its time
        self.assertEqual((integrity.placement_changes(), integrity.reading_changes()), ([], []))
