"""The store's one write path (inventory/services.py) with worked numbers: a delivery, an issue, a transfer, a
write-off, a return, a count and its variance, voids; the feeding drawn first expired first out over two lots,
a shortfall shown and never refused; the rules of lots, locations, suppliers, dates and the form's token; the
integrity check."""
import io
import threading
from datetime import timedelta

from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import AuditLog
from farm.feeding import services as feeding_services
from farm.models import Feed, Tank
from farm.models.site import zone_of
from farm.models.supplier import SupplyCategory
from farm.tests.helpers import correction_window, make_species, may_record, stock_fish

from .. import integrity, read, services
from ..models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation, StorageLocation
from .helpers import D, StoreFixtures, StoreTestCase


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
        counted = services.count(self.user, location=self.store, day=self.day(5), lines=[(lot, D(520))])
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
                               reason='treatment')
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
        services.count(self.user, location=self.silo, day=self.day(2), lines=[],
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
        self.assertEqual(entry.cover_days, D(50) / (D(1000) / 7))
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

    def test_lot_number_and_expiry_are_required_where_the_category_needs_them(self):
        services._check_lot(SupplyCategory.FEED, '', None)
        errors = self.refused(services._check_lot, SupplyCategory.MEDICINES, 'M-1', None)
        self.assertIn('needs its number and its expiry date', errors['lines'][0])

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
    """5-G3 (REVIEW-04-05, F2): a count is the end of its day for what was entered before it (owner decision Q-S7: its
    variance against the book of the end of its day); what is entered after it, dated its day, comes after it. Folded
    before it, a transfer out entered after the count added kilos that do not exist (the count reset the source, the
    destination kept them), and a lot the count found could not be written off until the next day."""

    def test_a_transfer_entered_after_a_same_day_count_moves_what_was_counted(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(470))])
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(2), quantity=D(400),
                          count_side='after')
        # the count found 30 kg missing; the 400 kg moved after it leave 70 kg in WH-1: 470 kg in all, none made
        self.assertEqual(read.count_variances(counted), [(lot, D(500), D(470), D(-30))])
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.far)), (70, 400))
        self.assertStoreAddsUp()

    def test_a_lot_a_count_found_is_written_off_the_same_day(self):
        self.receive('100', days_ago=5)
        self.receive('20', days_ago=5, number='L2', location=self.silo)
        found = self.lot('L2')
        services.count(self.user, location=self.store, day=self.day(2), lines=[(self.lot(), D(100)), (found, D(20))])
        self.assertEqual(self.on_hand(self.store, 'L2', day=self.day(2)), 20)
        services.write_off(self.user, location=self.store, lot=found, day=self.day(2), quantity=D(20), reason='expired',
                           count_side='after')
        self.assertEqual((self.on_hand(self.store, 'L2'), self.on_hand(self.store)), (0, 100))
        self.assertStoreAddsUp()

    def test_what_was_entered_before_a_count_is_in_its_book(self):
        # the count's own rule (Q-S7) as it was: a departure entered before it, dated its day, is in the book it reads
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100), reason='samples')
        counted = services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(390))])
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


class CountSideTests(StoreTestCase):
    """H1 (REVIEW-1 of core-fixes-3): an entry dated a day that has a count takes its place on the side of the count it
    happened on, never by when it was typed. A correction (the void of an entry and the same entered again, `replaces`)
    keeps the voided entry's place: it never moves an entry in time (corrected the same day, a morning delivery the
    count had seen was added on top of it, 1670 kg and +70; a corrected issue was taken twice, 300 kg and −100). A new
    entry on such a day says its side: the service refuses one that does not ("This day has a count at HH:MM. Did this
    happen before or after the count?"), with no default; an entry dated before the count's day is before it, unasked."""

    def setUp(self):
        super().setUp()
        self.receive('1500', days_ago=5)

    def count(self, quantity, **fields):
        return services.count(self.user, location=self.store, day=self.day(2), lines=[(self.lot(), D(quantity))],
                              **fields)

    def test_a_delivery_corrected_after_the_count_keeps_its_place_before_it(self):
        morning = self.receive('100', days_ago=2)
        counted = self.count('1570')                                  # 1600 in the book: 30 kg short
        services.void(self.user, morning, 'Wrong lot number')
        self.receive('100', days_ago=2, replaces=morning)
        self.assertEqual(self.on_hand(self.store), 1570)
        self.assertEqual(read.count_variances(counted), [(self.lot(), D(1600), D(1570), D(-30))])

    def test_an_issue_corrected_after_the_count_keeps_its_place_before_it(self):
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100),
                                reason='samples')
        counted = self.count('1400')
        services.void(self.user, issued, 'Typed on the wrong lot')
        services.issue(self.user, location=self.store, lot=lot, day=self.day(2), quantity=D(100), reason='samples',
                       replaces=issued)
        self.assertEqual(self.on_hand(self.store), 1400)
        self.assertEqual(read.count_variances(counted), [(lot, D(1400), D(1400), D(0))])

    def test_a_new_entry_on_a_counted_day_says_its_side_or_is_refused(self):
        counted = self.count('1470')
        at = timezone.localtime(counted.ordered_at, zone_of(self.bergen)).strftime('%H:%M')
        errors = self.refused(self.receive, '100', days_ago=2)
        self.assertEqual(errors, {'count_side': [f'This day has a count at {at}. Did this happen before or after the '
                                                 f'count?']})
        self.assertFalse(InventoryOperation.objects.filter(date=self.day(2), kind='receipt').exists())
        # a forgotten morning delivery, entered late: before the count, which saw it (the count's variance says so)
        self.receive('100', days_ago=2, count_side='before')
        self.assertEqual(self.on_hand(self.store), 1470)
        self.assertEqual(read.count_variances(counted), [(self.lot(), D(1600), D(1470), D(-130))])
        # one that came after the count adds to what was counted
        self.receive('50', days_ago=2, count_side='after')
        self.assertEqual(self.on_hand(self.store), 1520)

    def test_an_entry_dated_before_the_counts_day_is_before_it_unasked(self):
        self.count('1470')
        self.receive('100', days_ago=3)
        self.assertEqual(self.on_hand(self.store), 1470)

    def test_a_count_corrected_keeps_its_place_before_what_came_after_it(self):
        lot = self.lot()
        counted = self.count('1470')
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(2),
                          quantity=D(400), count_side='after')
        services.void(self.user, counted, 'Counted the wrong shelf')
        self.count('1480', replaces=counted)
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.far)), (1080, 400))

    def test_only_a_voided_entry_of_the_same_kind_is_entered_again_and_only_once(self):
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
                                      quantity=D(10), reason='samples', replaces=issued), message)


class OldReadingTests(StoreTestCase):
    """M2 (REVIEW-1 of core-fixes-3): a count now cuts its day in the order of its entries, so a ledger written before
    reads differently where an entry dated a count's day was typed after it. `check_inventory` names every item whose
    balance the two readings give differently, with both and the difference; and a shortfall of the past (older than
    the correction window, which no void can reach) no longer stops every later write of its item: a write is refused
    only for a shortfall it makes or deepens."""

    def test_check_inventory_names_what_reads_differently_than_before(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.count(self.user, location=self.store, day=self.day(2), lines=[(lot, D(470))])
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(2),
                          quantity=D(400), count_side='after')
        said = 'Grower 4 (GR-4) in WH-1: 470 kg read before, 70 kg now (-400 kg).'
        self.assertEqual(integrity.reading_changes(), [said])
        out = io.StringIO()
        call_command('check_inventory', stdout=out)
        self.assertIn(said, out.getvalue())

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
