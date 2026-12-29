"""Medicines in the store (gap 5-G1; plan/medicine-stock/SPEC.md, slice 1): a medicine is a second kind of item, in the
same ledger, fold and write path as feed. It is counted in kg or L, said once at its first stocking; its lots need their
number and expiry; it never leaves by an issue or a return to the supplier (a medicine given to fish leaves with its
treatment; one handed back to the pharmacy is written off, who received it said); and the overview warns of its expiry
by the platform setting's days. The feed-only readers (the feed plan, days of cover) never see it.

The medicine is received through the delivery dialog where a rule is the page's, so that without the code the tests fail
on what they assert (the dialog refuses an unknown product), not on a missing argument. (test_medicine_midnight.py calls
the service itself: without the code it errors on the keyword; REVIEW-slice1 N2.)"""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog, PlatformSettings
from farm.models import Medicine, Supplier
from farm.tests.helpers import rows_data

from .. import integrity, read, services
from ..models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation, ReorderLevel, StorageLocation
from .helpers import StoreTestCase, departure_data, receipt_data

D = Decimal
MODAL = {'X-Modal': '1'}


class MedicineFixtures(StoreTestCase):
    """The store's world (two sites, a feed store, a silo, the feed mill and a vet who supplies medicines), with a
    medicine cabinet on Bergen and an antibacterial."""

    def setUp(self):
        super().setUp()
        self.cabinet = StorageLocation.objects.create(site=self.bergen, name='Medicine cabinet', code='MC-1',
                                                      kind='medicine_cabinet')
        self.medicine = Medicine.objects.create(name='Test Florfenicol', kind='antibacterial', administration='bath',
                                                active_substance='florfenicol')

    def row(self, **fields):
        """A delivery line of the medicine as the dialog posts it: 2.5 L of lot S1, expiring in 200 days."""
        return {'product': f'medicine:{self.medicine.pk}', 'lot_number': 'S1',
                'expiry_date': (self.today + timedelta(days=200)).isoformat(), 'location': str(self.cabinet.pk),
                'quantity': '2.5', 'unit': 'l', 'unit_cost': '', 'currency': '', **fields}

    def post_delivery(self, rows, supplier=None, **fields):
        return self.client.post(reverse('inventory:receive'),
                                receipt_data(self, rows, supplier=str((supplier or self.vet).pk), **fields),
                                headers=MODAL)

    def stock(self, **fields):
        """Receives the medicine through the dialog (204); returns its delivery."""
        response = self.post_delivery([self.row(**fields)])
        self.assertEqual(response.status_code, 204, response.content.decode()[:2000])
        return InventoryOperation.objects.filter(kind='receipt').latest('entered')

    def item(self):
        return InventoryItem.objects.filter(medicine=self.medicine).first()

    def medicine_lot(self, number='S1'):
        return InventoryLot.objects.get(item=self.item(), number=number)

    def held(self, location=None, number='S1'):
        item = self.item()
        return read.folds([item])[item.pk].balance(((location or self.cabinet).pk, self.medicine_lot(number).pk),
                                                   self.today)


class ItemTests(MedicineFixtures):
    def test_a_medicine_is_stocked_in_the_unit_said_at_its_first_delivery(self):
        delivery = self.stock()
        item = self.item()
        self.assertEqual((item.medicine, item.feed, item.unit, item.category), (self.medicine, None, 'l', 'medicines'))
        self.assertEqual(self.held(), D('2.5'))
        self.assertEqual(list(delivery.lines.values_list('lot__number', 'lot__expiry_date', 'quantity')),
                         [('S1', self.today + timedelta(days=200), D('2.5'))])
        # the activity log names the medicine (it has no code) and says litres
        entry = AuditLog.objects.get(entity_type='inventory operation', entity_id=str(delivery.pk))
        self.assertIn('Test Florfenicol S1', entry.entity_label)
        self.assertIn('delivered +2.5 L', entry.changes['Lines'][1])
        self.assertTrue(AuditLog.objects.filter(entity_type='inventory item', entity_id=str(item.pk),
                                                action=AuditLog.Action.CREATE).exists())
        # a second delivery needs no unit: the item's is used
        self.stock(lot_number='S2', unit='', quantity='1')
        self.assertEqual(self.held(number='S2'), D(1))
        self.assertEqual(InventoryItem.all_objects.filter(medicine=self.medicine).count(), 1)
        self.assertStoreAddsUp()

    def test_a_medicine_never_stocked_needs_its_unit(self):
        response = self.post_delivery([self.row(unit='')])
        self.assertContains(response, 'Say what Test Florfenicol is counted in: kg or L.', status_code=422)
        self.assertFalse(InventoryOperation.objects.exists())

    def test_another_unit_is_refused_while_a_live_line_holds_it(self):
        self.stock()
        response = self.post_delivery([self.row(lot_number='S2', unit='kg')])
        self.assertContains(response, 'Test Florfenicol is counted in L in the store.', status_code=422)
        self.assertEqual(InventoryOperation.objects.count(), 1)

    def test_a_medicine_whose_lines_are_all_voided_is_retired_by_a_delivery_in_another_unit(self):
        # L4 of the fix round of SPEC v2: stocked in kg by mistake, the delivery voided, the next delivery in L retires
        # the item and makes a new one; the voided lines keep their item, their lot and the words they were written in
        wrong = self.stock(unit='kg')
        first = self.item()
        services.void(self.user, wrong, 'Typed in kg, it is a liquid')
        self.stock()
        item = self.item()
        first.refresh_from_db()
        self.assertEqual((first.is_deleted, first.unit, item.unit), (True, 'kg', 'l'))
        self.assertNotEqual(item.pk, first.pk)
        self.assertEqual(InventoryLine.objects.get(operation=wrong).lot.item_id, first.pk)
        self.assertTrue(AuditLog.objects.filter(entity_type='inventory item', entity_id=str(first.pk),
                                                action=AuditLog.Action.DELETE).exists())
        self.assertEqual(self.held(), D('2.5'))
        # a reorder level holds the unit too, as a live line does
        ReorderLevel.objects.create(location=self.cabinet, item=item, level=D(1))
        services.void(self.user, InventoryOperation.objects.filter(kind='receipt', is_deleted=False).get(), 'again')
        response = self.post_delivery([self.row(unit='kg')])
        self.assertContains(response, 'Test Florfenicol is counted in L in the store.', status_code=422)
        self.assertStoreAddsUp()

    def test_the_database_keeps_one_link_and_a_medicine_in_kg_or_litres(self):
        for fields in ({'unit': 'kg'}, {'feed': self.feed, 'medicine': self.medicine, 'unit': 'kg'},
                       {'medicine': self.medicine, 'unit': 'units'}):
            with self.subTest(fields=sorted(fields)), self.assertRaises(IntegrityError), transaction.atomic():
                InventoryItem.objects.create(**fields)
        InventoryItem.objects.create(medicine=self.medicine, unit='kg')
        with self.assertRaises(IntegrityError), transaction.atomic():
            InventoryItem.objects.create(medicine=self.medicine, unit='l')          # one live item per medicine

    def test_a_feed_is_still_weighed(self):
        item = services.item_for(self.feed, self.user)
        self.assertEqual((item.feed, item.medicine, item.unit, item.category), (self.feed, None, 'kg', 'feed'))

    def retired(self):
        """The medicine stocked in kg by mistake, voided, then delivered in L: the kg item retired (L4); its lot."""
        wrong = self.stock(unit='kg')
        first, lot = self.item(), self.medicine_lot()
        services.void(self.user, wrong, 'Typed in kg, it is a liquid')
        self.stock()
        first.refresh_from_db()
        self.assertTrue(first.is_deleted)
        return first, lot

    def test_nothing_is_written_on_a_retired_item(self):
        # REVIEW-slice1 L2: a writer that found the item before it was retired (a race) is refused once it holds the
        # item's lock, with plain text, before anything of the lot is read
        _first, lot = self.retired()
        with self.assertRaises(ValidationError) as caught:
            services.write_off(self.user, location=self.cabinet, lot=lot, day=self.day(1), quantity=D('0.1'),
                               reason='damaged')
        self.assertEqual(caught.exception.message_dict, {'__all__': [
            'The store’s record of Test Florfenicol changed meanwhile: send it again.']})

    def test_a_refused_delivery_leaves_the_item_as_it_was(self):
        # REVIEW-slice1 L3: the retire and the new item belong to the delivery, and go with its refusal
        delivered = self.stock()
        services.void(self.user, delivered, 'Wrong supplier')
        item = self.item()
        response = self.post_delivery([self.row(unit='kg')], supplier=self.mill)       # the mill supplies no medicine
        self.assertContains(response, 'Feed mill AS (FM) is not a supplier of medicines and vaccines', status_code=422)
        item.refresh_from_db()
        self.assertEqual((item.is_deleted, item.unit, self.item().pk), (False, 'l', item.pk))
        self.assertEqual(InventoryItem.all_objects.filter(medicine=self.medicine).count(), 1)
        self.assertFalse(AuditLog.objects.filter(entity_type='inventory item', action=AuditLog.Action.DELETE).exists())

    def test_a_retired_item_says_so_and_only_its_service_writes_it(self):
        # REVIEW-slice1 N3 and N4: the Movements filter lists both items of the medicine, the retired one said so; the
        # admin's restore would bring back an item whose lines are all voided, beside the live one
        from core import softdelete
        first, _lot = self.retired()
        self.assertEqual((str(first), str(self.item())), ('Test Florfenicol (retired, kg)', 'Test Florfenicol'))
        with self.assertRaises(ValidationError):
            softdelete.restore(first, self.user)
        first.refresh_from_db()
        self.assertTrue(first.is_deleted)

    def test_a_stocked_medicine_is_not_deleted(self):
        # REVIEW-slice1 L8: the item's link to its medicine holds it (PROTECT), said by the delete plan
        from core.softdelete import plan_delete
        self.stock()
        self.assertEqual(plan_delete(self.medicine).blockers, ['1 inventory item still belongs to it.'])


class LotTests(MedicineFixtures):
    def test_a_month_only_expiry_label_means_its_last_day(self):
        # REVIEW-slice1 L5 (SPEC 2.3): "EXP 03/2027" is typed as 31.03.2027, never 01.03.2027 (a month early)
        from ..forms import FoundLotForm, ReceiptLineForm
        said = 'A label with a month only (EXP 03/2027): its last day, 31.03.2027.'
        for form in (ReceiptLineForm, FoundLotForm):
            with self.subTest(form=form.__name__):
                self.assertEqual(str(form.base_fields['expiry_date'].help_text), said)

    def test_a_medicine_lot_needs_its_number_and_its_expiry(self):
        for fields in ({'expiry_date': ''}, {'lot_number': ''}):
            with self.subTest(fields=fields):
                response = self.post_delivery([self.row(**fields)])
                self.assertContains(response, 'A lot of medicines and vaccines needs its number and its expiry date.',
                                    status_code=422)
        self.assertFalse(InventoryOperation.objects.exists())

    def test_a_count_finds_a_medicine_lot_only_with_its_number_and_expiry(self):
        url = reverse('inventory:count')
        data = {'token': str(uuid.uuid4()), 'location': str(self.cabinet.pk), 'date': self.day(1).isoformat(),
                'at': '18:00', 'notes': '', **rows_data('lots', []),
                **rows_data('found', [{'product': f'medicine:{self.medicine.pk}', 'lot_number': 'F-1', 'expiry_date': '',
                                       'unit': 'l', 'quantity': '0.5'}])}
        response = self.client.post(url, data, headers=MODAL)
        self.assertContains(response, 'A lot of medicines and vaccines needs its number and its expiry date.',
                            status_code=422)
        data.update({'found-0-expiry_date': (self.today + timedelta(days=90)).isoformat(), 'token': str(uuid.uuid4())})
        self.assertEqual(self.client.post(url, data, headers=MODAL).status_code, 204)
        self.assertEqual((self.item().unit, self.held(number='F-1')), ('l', D('0.5')))
        self.assertStoreAddsUp()


class DepartureTests(MedicineFixtures):
    def test_a_medicine_is_never_issued_nor_returned_to_the_supplier(self):
        self.stock()
        lot = self.medicine_lot()
        refused = ('A medicine leaves the store only for a treatment, as a write-off, a transfer or a count: one handed '
                   'back to the pharmacy is written off as “Returned to the pharmacy”.')
        for kind, fields in (('issue', {'reason': 'samples'}), ('return', {'supplier': str(self.vet.pk)})):
            with self.subTest(kind=kind):
                # the dialog offers no medicine lot, from the Stock tab neither ...
                form = self.client.get(reverse(f'inventory:{kind}'), headers=MODAL).context['form']
                self.assertNotIn(f'{self.cabinet.pk}:{lot.pk}', form.fields['source'].buckets)
                # ... and the write path refuses one
                call = services.issue if kind == 'issue' else services.return_to_supplier
                extra = {'reason': 'samples'} if kind == 'issue' else {'supplier': self.vet}
                with self.assertRaises(ValidationError) as caught:
                    call(self.user, location=self.cabinet, lot=lot, day=self.day(1), quantity=D('0.5'), **extra)
                self.assertEqual(caught.exception.message_dict, {'lot': [refused]})
        stock = self.client.get(reverse('inventory:storage'), {'tab': 'stock'}).context['rows']
        medicine_row = next(row for row in stock if row['bucket'].lot == lot)
        self.assertEqual([label for _url, label in medicine_row['actions']], ['Transfer', 'Write off'])
        self.assertEqual(InventoryOperation.objects.filter(kind__in=('issue', 'return')).count(), 0)

    def test_a_medicine_is_written_off_transferred_and_counted(self):
        self.stock()
        lot = self.medicine_lot()
        services.transfer(self.user, source=self.cabinet, lot=lot, destination=self.store, day=self.day(1),
                          quantity=D('0.5'))
        response = self.client.post(reverse('inventory:write_off'), departure_data(
            self, self.cabinet, lot, quantity='0.25', reason='expired'), headers=MODAL)
        self.assertEqual(response.status_code, 204)
        counted = services.count(self.user, location=self.cabinet, day=self.today, lines=[(lot, D('1.7'))])
        # 2.5 − 0.5 − 0.25 = 1.75 in the book; 1.7 found
        self.assertEqual(read.count_variances(counted), [(lot, D('1.75'), D('1.7'), D('-0.05'))])
        self.assertEqual((self.held(), self.held(self.store)), (D('1.7'), D('0.5')))
        self.assertStoreAddsUp()

    def test_handed_back_to_the_pharmacy_or_for_destruction_says_who_received_it(self):
        # N3 of the fix round: both reasons need a note, as "other" does; "returned to the pharmacy" is a medicine's
        self.stock()
        lot = self.medicine_lot()
        url = reverse('inventory:write_off')
        for reason in ('returned_to_pharmacy', 'destroyed'):
            with self.subTest(reason=reason):
                response = self.client.post(url, departure_data(self, self.cabinet, lot, quantity='0.1', reason=reason),
                                            headers=MODAL)
                self.assertContains(response, 'Say who received it, with their document number.', status_code=422)
                response = self.client.post(url, departure_data(self, self.cabinet, lot, quantity='0.1', reason=reason,
                                                                notes='Apotek 1 Bergen, return note 77'),
                                            headers=MODAL)
                self.assertEqual(response.status_code, 204)
        self.assertEqual(sorted(InventoryOperation.objects.filter(kind='write_off').values_list('reason', flat=True)),
                         ['destroyed', 'returned_to_pharmacy'])
        self.receive('100')
        response = self.client.post(url, departure_data(self, self.store, self.lot(), quantity='1',
                                                        reason='returned_to_pharmacy', notes='Apotek 1'), headers=MODAL)
        self.assertContains(response, 'Only a medicine is returned to the pharmacy.', status_code=422)
        self.assertStoreAddsUp()

    def test_a_medicine_departure_keeps_every_later_day_right_in_litres(self):
        # 2.5 L delivered two days ago, 2 L moved out today: a write-off of 1 L backdated to yesterday would leave the
        # transfer 1.5 L, short of its 2: refused, the transfer named
        self.stock()
        lot = self.medicine_lot()
        services.transfer(self.user, source=self.cabinet, lot=lot, destination=self.store, day=self.today,
                          quantity=D(2))
        with self.assertRaises(ValidationError) as caught:
            services.write_off(self.user, location=self.cabinet, lot=lot, day=self.day(1), quantity=D(1),
                               reason='damaged')
        self.assertIn('would be left without its stock: only 1.5 L of Test Florfenicol, lot S1, would be there',
                      caught.exception.messages[0])


class SupplierTests(MedicineFixtures):
    def test_each_line_is_checked_against_what_its_supplier_supplies(self):
        response = self.post_delivery([self.row()], supplier=self.mill)
        self.assertContains(response, 'Feed mill AS (FM) is not a supplier of medicines and vaccines', status_code=422)
        both = Supplier.objects.create(name='Aqua wholesale AS', code='AW', supplies=['feed', 'medicines'])
        feed_row = {'product': f'feed:{self.feed.pk}', 'lot_number': 'L1', 'expiry_date': '',
                    'location': str(self.store.pk), 'quantity': '100', 'unit': '', 'unit_cost': '', 'currency': ''}
        self.assertEqual(self.post_delivery([self.row(), feed_row], supplier=both).status_code, 204)
        self.assertEqual(sorted(InventoryItem.objects.values_list('category', flat=True)), ['feed', 'medicines'])

    def test_a_pharmacy_with_a_live_delivery_keeps_medicines(self):
        # REVIEW-slice1 L8: the supplier keeps the category its live deliveries name, read through the item's generated
        # category (SupplierLink.needed: lines__lot__item__category)
        self.stock()
        self.vet.supplies = ['laboratory']
        with self.assertRaises(ValidationError) as caught:
            self.vet.full_clean()
        self.assertIn('1 delivery or return of the store names it for “Medicines and vaccines”: keep it ticked.',
                      caught.exception.message_dict['supplies'])


class FeedOnlyReaderTests(MedicineFixtures):
    def test_the_feed_plan_and_the_feed_readers_never_see_a_medicine(self):
        self.stock()
        self.receive('100')
        self.assertEqual(read.site_stock(), {(self.bergen.pk, self.feed.pk): D(100)})
        self.assertEqual(set(read.site_lots()), {(self.bergen.pk, self.feed.pk)})
        self.assertEqual(read.stocked_feeds(), {self.feed.pk})
        self.assertNotIn(None, read.stocked_feeds())


class UndeliveredFeedBesideAMedicineTests(MedicineFixtures):
    def test_a_feed_fed_and_never_delivered_is_still_named_when_a_medicine_is_stocked(self):
        # read.undelivered() compares the fed feeds with the items' feeds: a medicine's item has none (inventory/read.py
        # `stocked`), and the feed is still found
        from farm.feeding import services as feeding_services
        from farm.tests.helpers import make_species, may_record, stock_fish
        from farm.tests.test_stock import make_unit
        self.stock()
        tank = make_unit('T-01', self.hall)
        stock_fish(self.user, tank, count=10000, weight='50', days_ago=20, species=make_species())
        may_record(self.user, 'add_feedingrecord')
        feeding_services.record_feeding(self.user, unit=tank, day=self.day(1), feed=self.feed, amount_kg=D(12))
        self.assertEqual([feed for feed in read.undelivered()], [self.feed])


class PageTests(MedicineFixtures):
    def test_the_overview_warns_of_expiry_by_the_setting(self):
        self.stock(expiry_date=(self.today + timedelta(days=45)).isoformat())
        summary = read.overview()
        self.assertEqual((summary.expiring, summary.expiring_days), ([], 30))
        PlatformSettings.objects.update(expiry_warning_days=60)
        summary = read.overview()
        self.assertEqual(([row.lot.number for row in summary.expiring], summary.expiring_days), (['S1'], 60))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('inventory:storage'), {'ui': look})
                self.assertContains(page, 'Expiring within 60 days')
                self.assertContains(page, '2.5 L')

    def test_the_locations_list_says_kilos_and_litres_apart(self):
        self.stock()
        self.receive('1250', location=self.cabinet)
        page = self.client.get(reverse('inventory:storagelocation_list'))
        self.assertContains(page, '1,250 kg · 2.5 L')
        self.assertContains(page, '2 lots')

    def test_low_stock_is_of_feed_only_on_the_store_and_the_company_overview(self):
        from config.company import _feed
        self.stock()
        ReorderLevel.objects.create(location=self.cabinet, item=self.item(), level=D(5))
        self.assertEqual(read.overview().low, [])                       # LAW-2: a level kept from before warns of nothing
        self.assertEqual(_feed(self.user)['low'], [])

    def test_a_medicine_reads_on_the_stock_tab_its_book_and_its_lot(self):
        self.stock()
        item, lot = self.item(), self.medicine_lot()
        self.assertContains(self.client.get(reverse('inventory:storage'), {'tab': 'stock'}), '2.5 L')
        book = self.client.get(reverse('inventory:item', args=[item.pk]), {'site': self.bergen.pk})
        self.assertContains(book, '2.5 L')
        self.assertNotContains(book, 'Fed from the book')                    # a medicine is never fed
        self.assertContains(self.client.get(reverse('inventory:lot', args=[lot.pk])), 'S1')

    def test_a_medicine_has_no_reorder_level_and_one_kept_from_before_is_shown_and_removed(self):
        """LAW-2: a level asks to buy a medicine back into the store, which no prescription is for."""
        url = reverse('inventory:storagelocation_reorder', args=[self.cabinet.pk])
        edit = reverse('inventory:storagelocation_edit', args=[self.cabinet.pk])
        self.stock()
        offered = dict(self.client.get(edit).context['reorder'].empty_form.fields['product'].choices)
        self.assertNotIn(f'medicine:{self.medicine.pk}', offered)
        level = ReorderLevel.objects.create(location=self.cabinet, item=self.item(), level=D('1.5'))
        [row] = self.client.get(edit).context['reorder'].initial_forms
        self.assertEqual(row.initial['product'], f'medicine:{self.medicine.pk}')
        kept = {'id': str(level.pk), 'product': f'medicine:{self.medicine.pk}', 'level': '1.5'}
        refused = self.client.post(url, rows_data('reorder', [kept], initial=1, record=self.cabinet), headers=MODAL)
        self.assertContains(refused, 'A medicine has no reorder level')                # the list again, as any of its errors
        self.assertEqual(ReorderLevel.objects.get().level, D('1.5'))
        gone = self.client.post(url, rows_data('reorder', [{**kept, 'DELETE': 'on'}], initial=1, record=self.cabinet),
                                headers=MODAL)
        self.assertEqual((gone.status_code, ReorderLevel.objects.exists()), (204, False))

    def test_the_platform_settings_hold_the_expiry_days_with_their_bounds(self):
        from core.forms import PlatformSettingsForm
        form = PlatformSettingsForm(instance=PlatformSettings.get())
        attrs = form.fields['expiry_warning_days'].widget.attrs
        self.assertEqual((attrs.get('min'), attrs.get('max'), PlatformSettings.get().expiry_warning_days), (1, 366, 30))
        for days in (0, 367):
            with self.subTest(days=days), self.assertRaises(IntegrityError), transaction.atomic():
                PlatformSettings.objects.update(expiry_warning_days=days)


class IntegrityTests(MedicineFixtures):
    def test_the_store_check_names_a_medicine_row_written_behind_the_write_path(self):
        self.stock()
        lot = self.medicine_lot()
        operation = InventoryOperation.objects.create(kind='issue', date=self.day(1), reason='samples')
        InventoryLine.objects.create(operation=operation, lot=lot, location=self.cabinet, kind='out', quantity=D('-0.1'))
        InventoryLot.objects.create(item=self.item(), number='', expiry_date=None)
        self.receive('100')
        written_off = InventoryOperation.objects.create(kind='write_off', date=self.day(1), reason='returned_to_pharmacy')
        InventoryLine.objects.create(operation=written_off, lot=self.lot(), location=self.store, kind='out',
                                     quantity=D('-1'))
        found = integrity.problems()
        self.assertTrue(any('takes out a medicine' in problem for problem in found), found)
        self.assertTrue(any('of medicines has no number or no expiry' in problem for problem in found), found)
        self.assertTrue(any('returns something other than a medicine to the pharmacy' in problem for problem in found),
                        found)

    def test_the_store_check_names_a_live_line_on_a_retired_item(self):
        # REVIEW-slice1 L2: what the write path refuses (a line on a retired item), written behind it
        wrong = self.stock(unit='kg')
        first, lot = self.item(), self.medicine_lot()
        services.void(self.user, wrong, 'Typed in kg, it is a liquid')
        self.stock()
        operation = InventoryOperation.objects.create(kind='write_off', date=self.day(1), reason='damaged')
        InventoryLine.objects.create(operation=operation, lot=lot, location=self.cabinet, kind='out', quantity=D('-0.1'))
        found = integrity.problems()
        self.assertIn(f'Item {first.pk} (Test Florfenicol, kg) is retired but has live lines.', found)
