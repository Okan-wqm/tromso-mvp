"""The store through its pages, every form and every kind of operation: create, read, void (or edit and
delete) and the rows stored; the storage location tab with every field clearable and its reorder levels; the
overview's warnings; permissions; the delete plan; the activity log; the menu, the role matrix, the database
viewer and the three languages."""
import uuid
from datetime import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.urls import reverse

from core import access, navigation
from core.dates import company_today
from core.models import AuditLog, Profile
from farm.models import Equipment, EquipmentType, ProductionDepartment, Supplier
from farm.tests.helpers import role, rows_data

from .. import read, services
from ..forms import CountLineFormSet, ReceiptLineFormSet
from ..models import (
    InventoryItem, InventoryLot, InventoryOperation, ReorderLevel, StorageLocation,
)
from .helpers import D, StoreTestCase, departure_data, location_data, receipt_data, receipt_row
from core.testing import delete_confirmed

MODAL = {'X-Modal': '1'}


def setUpModule():
    call_command('compile_catalogs', verbosity=0)     # the language test reads the built catalogs


class DialogTests(StoreTestCase):
    def test_a_delivery_of_as_many_lines_as_the_dialog_takes_is_stored(self):
        """core.formsets bounds what a request may make the server build: the longest real delivery stays inside it."""
        most = ReceiptLineFormSet.max_num
        rows = [receipt_row(self, lot_number=f'L{number}', quantity='10') for number in range(most)]
        response = self.client.post(reverse('inventory:receive'), receipt_data(self, rows), headers=MODAL)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(InventoryOperation.objects.get().lines.count(), most)
        refused = self.client.post(reverse('inventory:receive'), receipt_data(self, [*rows, receipt_row(self, lot_number='ONE-MORE')]),
                                   headers=MODAL)
        self.assertContains(refused, f'This list has at most {most} rows.', status_code=422)
        self.assertContains(refused, 'ONE-MORE', status_code=422)          # what was typed is still there
        self.assertEqual(InventoryOperation.objects.count(), 1)

    def test_a_delivery_through_its_dialog_is_stored_shown_and_voided(self):
        url = reverse('inventory:receive')
        Supplier.objects.create(name='Pump shop AS', code='PS', supplies=['equipment'])
        form = self.client.get(url, headers=MODAL)
        self.assertContains(form, 'Receive delivery')
        self.assertNotContains(form, 'Pump shop AS')               # only suppliers of what the store keeps:
        self.assertContains(form, 'Vet AS')                        # feed, and medicines
        response = self.client.post(url, receipt_data(self, [
            receipt_row(self, quantity='1000', unit_cost='12.5', currency='nok'),
            receipt_row(self, lot_number='', expiry_date='', location=str(self.silo.pk), quantity='250.5')],
            reference='DN-4711', notes='Two pallets wet'), headers=MODAL)
        self.assertEqual(response.status_code, 204)
        delivery = InventoryOperation.objects.get()
        self.assertEqual((delivery.kind, delivery.supplier, delivery.reference, delivery.notes, delivery.date),
                         ('receipt', self.mill, 'DN-4711', 'Two pallets wet', self.day(2)))
        self.assertEqual(sorted(delivery.lines.values_list('location__code', 'lot__number', 'quantity', 'unit_cost',
                                                           'currency')),
                         [('SI-1', '', D('250.5'), None, ''), ('WH-1', 'L1', D(1000), D('12.5'), 'NOK')])
        page = self.client.get(f'{reverse("inventory:storage")}?tab=movements')
        self.assertContains(page, 'DN-4711')
        self.assertContains(page, '+1,000 kg')
        stock = self.client.get(f'{reverse("inventory:storage")}?tab=stock')
        self.assertContains(stock, '12,500.00 NOK')                 # value: 1000 kg × 12.5
        self.assertContains(stock, 'No lot number')
        # Void through its dialog.
        void_url = reverse('inventory:void', args=[delivery.pk])
        self.assertContains(self.client.get(void_url, headers=MODAL), 'Void the delivery of')
        self.assertEqual(self.client.post(void_url, {'reason': ''}, headers=MODAL).status_code, 422)
        self.assertEqual(self.client.post(void_url, {'reason': 'Typed twice'}, headers=MODAL).status_code, 204)
        delivery.refresh_from_db()
        self.assertEqual((delivery.is_deleted, delivery.void_reason), (True, 'Typed twice'))
        self.assertFalse(InventoryLot.objects.exists())
        self.assertContains(self.client.get(f'{reverse("inventory:storage")}?tab=movements&voided=1'), 'Typed twice')

    def test_a_delivery_needs_a_line_and_a_cost_with_its_currency(self):
        url = reverse('inventory:receive')
        response = self.client.post(url, receipt_data(self, [receipt_row(self, unit_cost='3')]), headers=MODAL)
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, 'A unit cost needs its currency', status_code=422)
        response = self.client.post(url, receipt_data(self, [receipt_row(self, quantity='0')]), headers=MODAL)
        self.assertEqual(response.status_code, 422)
        response = self.client.post(url, receipt_data(self, [receipt_row(self)], supplier=str(self.vet.pk)),
                                    headers=MODAL)
        self.assertEqual(response.status_code, 422)
        self.assertFalse(InventoryOperation.objects.exists())

    def test_a_currency_that_is_not_a_three_letter_code_is_refused_on_its_field(self):
        # G-B (REVIEW-04-05): "kr", as a Norwegian writes kroner, passed the form and the service and the database's
        # check refused it: a server error, and the typed delivery lost. The same rule as the check, said on the field.
        url = reverse('inventory:receive')
        for currency in ('kr', 'N K', 'N1K'):
            with self.subTest(currency=currency):
                row = receipt_row(self, unit_cost='3', currency=currency)
                response = self.client.post(url, receipt_data(self, [row]), headers=MODAL)
                self.assertContains(response, 'The currency is a three-letter code, e.g. NOK or EUR.', status_code=422)
        self.assertFalse(InventoryOperation.objects.exists())

    def departure(self, name, **fields):
        self.receive('500')
        lot = self.lot()
        url = f'{reverse(f"inventory:{name}")}?location={self.store.pk}&lot={lot.pk}'
        form = self.client.get(url, headers=MODAL)
        self.assertEqual(form.context['form'].initial['source'], f'{self.store.pk}:{lot.pk}')
        response = self.client.post(url, departure_data(self, self.store, lot, quantity='120.25', notes='Shelf 3',
                                                        **fields), headers=MODAL)
        self.assertEqual(response.status_code, 204, getattr(response, 'context', None) and response.context['form'].errors)
        operation = InventoryOperation.objects.exclude(kind='receipt').get()
        self.assertEqual((operation.date, operation.notes), (self.day(1), 'Shelf 3'))
        self.assertEqual(self.on_hand(self.store), D('379.75'))
        movements = self.client.get(f'{reverse("inventory:storage")}?tab=movements')
        self.assertContains(movements, '−120.25 kg')
        void_url = reverse('inventory:void', args=[operation.pk])
        self.assertEqual(self.client.post(void_url, {'reason': 'Wrong lot'}, headers=MODAL).status_code, 204)
        self.assertEqual(self.on_hand(self.store), 500)
        return operation

    def test_an_entry_on_a_counted_day_asks_its_time_in_the_dialog_and_shows_it_in_the_ledger(self):
        # REVIEW-2 of core-fixes-3: asked, with the day's counts and no default, only when the day has a count; the time
        # places it, and the ledger's rows of a counted day show their times
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(500))], at=time(10, 0))
        url = f'{reverse("inventory:issue")}?location={self.store.pk}&lot={lot.pk}'
        data = departure_data(self, self.store, lot, reason='samples')                  # dated day 1
        asked = self.client.post(url, data, headers=MODAL)
        self.assertContains(asked, 'This day has a count: WH-1 at 10:00. What time did this happen?', status_code=422)
        self.assertContains(asked, 'name="at"', status_code=422)
        self.assertIn(asked.context['form']['at'].value(), (None, ''))                  # no default
        self.assertEqual(self.client.post(url, {**data, 'at': '08:15'}, headers=MODAL).status_code, 204)
        self.assertEqual(self.on_hand(self.store), 500)                                # before the count: in its book
        for look in ('classic', 'next'):
            movements = self.client.get(reverse('inventory:storage'), {'tab': 'movements', 'ui': look})
            self.assertContains(movements, '08:15')
            self.assertContains(movements, '10:00')

    def test_the_dialog_offers_no_time_so_a_date_changed_to_a_counted_day_is_asked(self):
        # the advisor's case: a time offered for today would be sent, unasked, for the counted day the date is changed to
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(500))], at=time(10, 0))
        url = f'{reverse("inventory:issue")}?location={self.store.pk}&lot={lot.pk}'
        offered = self.client.get(url, headers=MODAL).context['form']
        self.assertIn(offered['at'].value(), (None, ''))
        data = {**departure_data(self, self.store, lot, reason='samples'), 'at': offered['at'].value() or ''}
        asked = self.client.post(url, data, headers=MODAL)                                # dated day 1, as changed
        self.assertContains(asked, 'What time did this happen?', status_code=422)
        self.assertEqual(self.on_hand(self.store), 500)
        today = {**data, 'date': self.today.isoformat(), 'token': str(uuid.uuid4())}
        self.assertEqual(self.client.post(url, today, headers=MODAL).status_code, 204)     # today, no count: now
        self.assertEqual(self.on_hand(self.store), 490)

    def test_a_voided_entry_is_entered_again_at_its_time_from_the_movements(self):
        self.receive('500', days_ago=5)
        lot = self.lot()
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(100),
                                reason='samples', at=time(9, 0))
        services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(400))], at=time(16, 0))
        services.void(self.user, issued, 'Typed on the wrong lot')
        movements = self.client.get(reverse('inventory:storage'), {'tab': 'movements', 'voided': '1'})
        self.assertContains(movements, f'replaces={issued.pk}')
        again = (f'{reverse("inventory:issue")}?location={self.store.pk}&lot={lot.pk}&replaces={issued.pk}')
        form = self.client.get(again, headers=MODAL)
        self.assertEqual(str(form.context['form'].initial['replaces']), str(issued.pk))
        posted = self.client.post(again, departure_data(self, self.store, lot, reason='samples', quantity='100',
                                                        replaces=str(issued.pk)), headers=MODAL)
        self.assertEqual(posted.status_code, 204)
        self.assertEqual(self.on_hand(self.store), 400)
        self.assertEqual(InventoryOperation.objects.get(replaces=issued).kind, 'issue')

    def test_an_issue(self):
        operation = self.departure('issue', reason='samples')
        self.assertEqual((operation.kind, operation.reason), ('issue', 'samples'))
        self.assertEqual(list(operation.lines.values_list('kind', 'quantity')), [('out', D('-120.25'))])

    def test_a_write_off(self):
        operation = self.departure('write_off', reason='damaged')
        self.assertEqual((operation.kind, operation.reason), ('write_off', 'damaged'))

    def test_a_return_to_the_supplier_takes_stock_out(self):
        operation = self.departure('return', supplier=str(self.mill.pk), reference='RN-9')
        self.assertEqual((operation.kind, operation.supplier, operation.reference), ('return', self.mill, 'RN-9'))

    def test_a_transfer(self):
        operation = self.departure('transfer', destination=str(self.far.pk))
        self.assertEqual(sorted(operation.lines.values_list('location__code', 'quantity')),
                         [('TR-1', D('120.25')), ('WH-1', D('-120.25'))])

    def test_the_return_dialog_proposes_who_delivered_the_lot(self):
        self.receive('10')
        form = self.client.get(f'{reverse("inventory:return")}?location={self.store.pk}&lot={self.lot().pk}')
        self.assertEqual(form.context['form'].initial['supplier'], self.mill.pk)

    def test_other_and_the_server_reasons_on_their_fields(self):
        self.receive('100')
        lot = self.lot()
        url = reverse('inventory:write_off')
        response = self.client.post(url, departure_data(self, self.store, lot, quantity='200', reason='spilled'))
        self.assertEqual(response.status_code, 422)
        self.assertIn('Only 100 kg', response.context['form'].errors['quantity'][0])
        response = self.client.post(url, departure_data(self, self.store, lot, reason='other'))
        self.assertEqual(response.context['form'].errors['notes'], ['Say what it was: the reason is “other”.'])
        response = self.client.post(url, departure_data(self, self.store, lot, reason='spilled', date='2001-01-01'))
        self.assertIn('days back', response.context['form'].errors['date'][0])
        self.assertEqual(InventoryOperation.objects.count(), 1)

    def test_a_form_sent_twice_records_once(self):
        data = receipt_data(self, [receipt_row(self)])
        self.client.post(reverse('inventory:receive'), data, headers=MODAL)
        self.client.post(reverse('inventory:receive'), data, headers=MODAL)
        self.assertEqual(InventoryOperation.objects.count(), 1)

    def test_a_count_through_its_dialog(self):
        self.receive('100', number='L1')
        self.receive('40', number='L2', expiry_in=20)
        url = reverse('inventory:count')
        first = self.client.get(f'{url}?location={self.store.pk}', headers=MODAL)
        self.assertEqual([str(lot) for _form, lot, _book in first.context['pairs']], ['L2', 'L1'])  # expiring first
        # Changing the day renders the book of that day again (a draft), nothing saved.
        draft = self.client.post(url, {'_draft': 'date', 'location': str(self.store.pk), 'date': self.day(20).isoformat(),
                                       **rows_data('found', [])}, headers=MODAL)
        self.assertEqual(draft.context['pairs'], [])
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())
        lots = [lot for _form, lot, _book in first.context['pairs']]
        data = {'token': str(uuid.uuid4()), 'location': str(self.store.pk), 'date': self.day(1).isoformat(), 'at': '18:00',
                'notes': 'Monthly count',
                **rows_data('lots', [{'lot': str(lots[0].pk), 'quantity': '35'}, {'lot': str(lots[1].pk), 'quantity': ''}],
                            initial=2),
                **rows_data('found', [{'product': f'feed:{self.feed.pk}', 'lot_number': 'F-1', 'expiry_date': '',
                                       'quantity': '7.5'}])}
        response = self.client.post(url, data, headers=MODAL)
        self.assertEqual(response.status_code, 422)                 # every listed lot must be filled in
        data['lots-1-quantity'] = '100'
        self.assertEqual(self.client.post(url, data, headers=MODAL).status_code, 204)
        count = InventoryOperation.objects.get(kind='count')
        self.assertEqual((count.location, count.notes), (self.store, 'Monthly count'))
        self.assertEqual(sorted(count.lines.values_list('lot__number', 'quantity')),
                         [('F-1', D('7.5')), ('L1', D(100)), ('L2', D(35))])
        page = self.client.get(f'{reverse("inventory:storage")}?tab=counts')
        self.assertContains(page, '−5 kg')                          # L2: 40 in the book, 35 counted
        self.assertContains(page, '+7.5 kg')
        self.assertEqual(self.client.post(reverse('inventory:void', args=[count.pk]), {'reason': 'Recount'},
                                          headers=MODAL).status_code, 204)
        self.assertEqual(self.on_hand(self.store, 'L2'), 40)
        self.assertStoreAddsUp()

    def test_a_count_opened_without_a_place_stands_on_today(self):
        """As every dialog of the store does; a day the person cleared is not filled in again behind them."""
        url = reverse('inventory:count')
        opened = self.client.get(url, headers=MODAL).context['form']
        self.assertEqual(opened['date'].value(), company_today())
        cleared = self.client.post(url, {'_draft': 'location', 'location': '', 'date': '', **rows_data('found', [])},
                                   headers=MODAL).context['form']
        self.assertFalse(cleared['date'].value())

    def test_a_count_of_more_lots_than_one_takes_says_so_with_every_lot_still_shown(self):
        for number in ('L1', 'L2', 'L3'):
            self.receive('100', number=number)
        rows = [{'lot': str(lot.pk), 'quantity': '90'} for lot in InventoryLot.objects.order_by('number')]
        data = {'token': str(uuid.uuid4()), 'location': str(self.store.pk), 'date': self.day(0).isoformat(), 'at': '',
                'notes': '', **rows_data('lots', rows, initial=3), **rows_data('found', [])}
        with patch.multiple(CountLineFormSet, max_num=1, absolute_max=2):
            refused = self.client.post(reverse('inventory:count'), data, headers=MODAL)
        self.assertContains(refused, 'This list has at most 1 row.', status_code=422)
        self.assertEqual([(str(lot), line['quantity'].value()) for line, lot, _book in refused.context['pairs']],
                         [('L1', '90'), ('L2', '90'), ('L3', '90')])
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())

    def test_the_count_dialog_shows_the_book_at_the_counts_time_and_what_comes_after_it(self):
        # the coordinator on REVIEW-2 of core-fixes-3: the prefill is the book at the time the count gives, not at the
        # end of the day, and the day's entries at the location with a later time are listed with their times
        self.receive('500', days_ago=5)
        lot = self.lot()
        services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(100), reason='samples',
                       at=time(14, 0))
        url = reverse('inventory:count')

        def draft(at):
            return self.client.post(url, {'_draft': 'at', 'location': str(self.store.pk), 'date': self.day(1).isoformat(),
                                          'at': at, **rows_data('found', [])}, headers=MODAL)

        def book(page):
            return [(str(each), quantity) for _form, each, quantity in page.context['pairs']]
        morning = draft('10:00')
        self.assertEqual(book(morning), [('L1', D(500))])
        self.assertContains(morning, 'These entries of that day at WH-1 have a later time: they come after this count, '
                                     'not in its book.')
        self.assertContains(morning, '14:00')
        evening = draft('16:00')
        self.assertEqual(book(evening), [('L1', D(400))])
        self.assertNotContains(evening, 'come after this count')
        self.assertEqual(book(draft('')), [('L1', D(400))])             # no time yet on a past day: its end

    def test_the_count_dialog_previews_a_count_entered_again_at_its_own_place(self):
        # R3-H1 (REVIEW-3 of core-fixes-3): a count entered again keeps its time and its order of entry, so an issue said
        # at its minute and entered after it stays after it in the dialog's book as in the fold
        self.receive('500', days_ago=5)
        lot = self.lot()
        counted = services.count(self.user, location=self.store, day=self.day(1), lines=[(lot, D(500))],
                                 at=time(16, 0))
        services.issue(self.user, location=self.store, lot=lot, day=self.day(1), quantity=D(100), reason='samples',
                       at=time(16, 0))
        services.void(self.user, counted, 'Recount the same')
        page = self.client.get(f'{reverse("inventory:count")}?location={self.store.pk}&replaces={counted.pk}',
                               headers=MODAL)
        self.assertEqual([(str(each), quantity) for _form, each, quantity in page.context['pairs']], [('L1', D(500))])
        self.assertContains(page, 'come after this count')

    def test_the_count_dialog_says_a_time_not_given(self):
        self.receive('500', days_ago=5)
        self.receive('100', days_ago=0)                                     # today, no time: now, not given
        page = self.client.post(reverse('inventory:count'), {
            '_draft': 'at', 'location': str(self.store.pk), 'date': self.today.isoformat(), 'at': '00:00',
            **rows_data('found', [])}, headers=MODAL)
        self.assertContains(page, 'time not given')

    def test_a_count_day_it_cannot_read_is_said_and_never_replaced_by_today(self):
        """A typo in the count's day on a reload (a draft) is said back and kept in the box; the book shown is no day's,
        never today's in its place."""
        self.receive('100', number='L1')
        url = reverse('inventory:count')
        draft = self.client.post(url, {'_draft': 'date', 'location': str(self.store.pk), 'date': '31.13.2026',
                                       **rows_data('found', [])}, headers=MODAL)
        self.assertEqual(draft.status_code, 200)
        self.assertEqual(draft.context['pairs'], [])
        self.assertEqual(draft.context['form'].initial['date'], '31.13.2026')
        said = [str(message) for message in get_messages(draft.wsgi_request)]
        self.assertTrue(any(text.startswith('There is no 31.13.2026 in the calendar.') for text in said), said)

    def test_the_item_and_lot_pages(self):
        self.receive('100', cost='2', currency='EUR')
        services.transfer(self.user, source=self.store, lot=self.lot(), destination=self.far, day=self.day(1),
                          quantity=D(30))
        item = InventoryItem.objects.get()
        page = self.client.get(f'{reverse("inventory:item", args=[item.pk])}?site={self.bergen.pk}')
        self.assertEqual([(day.day, day.arrived, day.left, day.closing) for day in page.context['days']],
                         [(self.day(1), 0, 30, 70), (self.day(10), 100, 0, 100)])
        self.assertContains(page, 'Tromso')                          # its other site, a tab
        lot_page = self.client.get(reverse('inventory:lot', args=[self.lot().pk]))
        self.assertContains(lot_page, 'Feed mill AS')
        self.assertContains(lot_page, 'TR-1')


class OverviewTests(StoreTestCase):
    def test_low_stock_over_capacity_expiring_and_expired(self):
        self.store.capacity, self.store.capacity_unit = D(500), 'kg'
        self.store.save()
        self.receive('450', number='SOON', expiry_in=10)
        self.receive('100', number='OLD', expiry_in=60)
        services.write_off(self.user, location=self.store, lot=self.lot('OLD'), day=self.day(1), quantity=D(40),
                           reason='spilled')
        ReorderLevel.objects.create(location=self.store, item=InventoryItem.objects.get(), level=D(600))
        summary = read.overview()
        self.assertEqual([(location.code, held, level) for location, _item, held, level in summary.low],
                         [('WH-1', D(510), D(600))])
        self.assertEqual([(location.code, held) for location, held, _capacity in summary.over], [('WH-1', D(510))])
        self.assertEqual([str(row.lot) for row in summary.expiring], ['SOON'])
        page = self.client.get(reverse('inventory:storage'))
        self.assertContains(page, 'below the reorder level of 600 kg')
        self.assertContains(page, 'above its capacity of 500 kg')
        self.assertContains(page, 'Expiring within 30 days')

    def test_an_empty_store_says_so(self):
        self.assertContains(self.client.get(reverse('inventory:storage')), 'Nothing in the store yet')
        for tab in ('stock', 'movements', 'counts'):
            self.assertEqual(self.client.get(f'{reverse("inventory:storage")}?tab={tab}').status_code, 200)


class LocationTabTests(StoreTestCase):
    def feeder(self, department=None, code='FD-1'):
        return Equipment.objects.create(name=f'Feeder {code}', code=code, production_department=department or self.hall,
                                        equipment_type=EquipmentType.objects.get(code='feeder-automatic'))

    def test_create_read_edit_clear_and_delete_a_location(self):
        feeder = self.feeder()
        response = self.client.post(reverse('inventory:storagelocation_create'), location_data(
            self.bergen, name='Silo 2', code='si-02', kind='silo', feeder=str(feeder.pk), capacity='25000',
            capacity_unit='kg', notes='Outside hall A'), headers=MODAL)
        self.assertEqual(response.status_code, 204)
        silo = StorageLocation.objects.get(code='SI-02')
        self.assertEqual((silo.site, silo.kind, silo.feeder, silo.capacity, silo.capacity_unit, silo.notes),
                         (self.bergen, 'silo', feeder, D(25000), 'kg', 'Outside hall A'))
        listing = self.client.get(reverse('inventory:storagelocation_list'), {'site': self.bergen.pk, 'kind': 'silo'})
        self.assertContains(listing, 'Silo 2')
        self.assertNotContains(listing, 'Feed store')
        # Edit: every optional field cleared; the site stays where it was created.
        response = self.client.post(reverse('inventory:storagelocation_edit', args=[silo.pk]), location_data(
            self.tromso, name='Silo two', code='SI-02', kind='silo', version='1'), headers=MODAL)
        self.assertEqual(response.status_code, 204)
        silo.refresh_from_db()
        self.assertEqual((silo.name, silo.site, silo.feeder, silo.capacity, silo.capacity_unit, silo.notes),
                         ('Silo two', self.bergen, None, None, '', ''))
        log = AuditLog.objects.filter(entity_type='storage location', entity_id=str(silo.pk)).order_by('created_at')
        self.assertEqual([entry.action for entry in log], ['create', 'update'])
        self.assertEqual(log[1].changes['Feeder'], ['Feeder FD-1 (FD-1)', None])
        # Delete.
        self.assertEqual(delete_confirmed(self.client, reverse('inventory:storagelocation_delete', args=[silo.pk]),
                                          headers=MODAL).status_code, 204)
        self.assertTrue(StorageLocation.all_objects.get(pk=silo.pk).is_deleted)

    def test_the_rules_of_the_form(self):
        other_site = ProductionDepartment.objects.create(site=self.tromso, name='Sea', code='SE')
        far_feeder = self.feeder(other_site, 'FD-9')
        url = reverse('inventory:storagelocation_create')
        cases = [
            (location_data(self.bergen, kind='warehouse', feeder=str(self.feeder().pk)), 'feeder'),
            (location_data(self.bergen, kind='silo', feeder=str(far_feeder.pk)), 'feeder'),
            (location_data(self.bergen, capacity='100'), 'capacity_unit'),
            (location_data(self.bergen, code='WH-1'), 'code'),
            (location_data(self.bergen, name='feed STORE'), 'name'),
        ]
        for data, field in cases:
            with self.subTest(field=field, data=data):
                response = self.client.post(url, data)
                self.assertIn(field, response.context['form'].errors)
        self.assertEqual(StorageLocation.objects.count(), 3)

    def test_a_location_holding_stock_cannot_be_deleted_and_neither_can_its_site(self):
        self.receive('10')
        confirm = self.client.get(reverse('inventory:storagelocation_delete', args=[self.store.pk]))
        self.assertContains(confirm, 'It holds stock')
        delete_confirmed(self.client, reverse('inventory:storagelocation_delete', args=[self.store.pk]))
        self.assertFalse(StorageLocation.all_objects.get(pk=self.store.pk).is_deleted)
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('farm:site_delete', args=[self.bergen.pk])), 'It holds stock')
        # The empty location of the other site goes with it.
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.tromso.pk]))
        self.assertTrue(StorageLocation.all_objects.get(pk=self.far.pk).is_deleted)

    def test_a_feeder_out_of_work_is_offered_last_with_its_status(self):
        """As where a feeding is entered: a silo could be joined to a feeder taken out of use without a word of it."""
        feeder = self.feeder()
        Equipment.objects.filter(pk=feeder.pk).update(status=Equipment.Status.MAINTENANCE)
        page = self.client.get(reverse('inventory:storagelocation_edit', args=[self.silo.pk]), {'ui': 'classic'})
        offered = [str(label) for value, label in page.context['form'].fields['feeder'].choices if value]
        feeder.refresh_from_db()
        self.assertEqual(offered, [f'{feeder} · {feeder.get_status_display()}'])

    def test_deleting_the_feeder_leaves_the_silo_without_one(self):
        feeder = self.feeder()
        self.silo.feeder = feeder
        self.silo.save()
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        delete_confirmed(self.client, reverse('farm:equipment_delete', args=[feeder.pk]))
        self.silo.refresh_from_db()
        self.assertIsNone(self.silo.feeder)

    def test_a_supplier_and_a_feed_with_deliveries_stay(self):
        self.receive('10')
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        delete_confirmed(self.client, reverse('farm:supplier_delete', args=[self.mill.pk]))
        self.assertFalse(Supplier.all_objects.get(pk=self.mill.pk).is_deleted)
        delete_confirmed(self.client, reverse('farm:feed_delete', args=[self.feed.pk]))
        self.feed.refresh_from_db()
        self.assertFalse(self.feed.is_deleted)

    def test_reorder_levels_are_saved_as_a_list(self):
        url = reverse('inventory:storagelocation_reorder', args=[self.store.pk])
        response = self.client.post(url, rows_data('reorder', [{'product': f'feed:{self.feed.pk}', 'level': '2000'}],
                                                   record=self.store),
                                    headers=MODAL)
        self.assertEqual(response.status_code, 204)
        level = ReorderLevel.objects.get()
        self.assertEqual((level.location, level.item.feed, level.level), (self.store, self.feed, D(2000)))
        edit = self.client.get(reverse('inventory:storagelocation_edit', args=[self.store.pk]))
        self.assertEqual(edit.context['reorder'].forms[0]['product'].value(), f'feed:{self.feed.pk}')
        twice = self.client.post(url, rows_data('reorder', [{'product': f'feed:{self.feed.pk}', 'level': '1'},
                                                            {'product': f'feed:{self.feed.pk}', 'level': '2'}],
                                                 record=self.store))
        self.assertEqual(twice.status_code, 200)
        self.assertContains(twice, 'One reorder level per product.')
        self.client.post(url, rows_data('reorder', [], initial=0, record=self.store))
        self.assertFalse(ReorderLevel.objects.exists())
        changes = [entry.changes for entry in AuditLog.objects.filter(entity_type='storage location',
                                                                      entity_id=str(self.store.pk))]
        self.assertIn({'Reorder levels': [None, 'Grower 4 (GR-4): 2000 kg']}, changes)


class AccessTests(StoreTestCase):
    def test_the_menu_the_role_matrix_and_the_permissions(self):
        self.assertEqual(navigation.place('inventory.view_inventoryoperation').path, 'Production · Operations')
        self.assertEqual(str(navigation.place('inventory.view_storagelocation').path), 'Company · Facility')
        offered = {(area.model, action) for area in access.areas() for action in area.actions}
        self.assertTrue({('inventory.InventoryOperation', 'view'), ('inventory.InventoryOperation', 'add'),
                         ('inventory.InventoryOperation', 'delete')} <= offered)
        self.assertNotIn(('inventory.InventoryOperation', 'change'), offered)
        reader = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        reader.groups.add(role('Reader', 'view_inventoryoperation'))
        self.client.force_login(reader)
        self.receive('10')
        page = self.client.get(reverse('inventory:storage'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, reverse('inventory:receive'))
        for url in (reverse('inventory:receive'), reverse('inventory:issue'), reverse('inventory:count'),
                    reverse('inventory:void', args=[InventoryOperation.objects.get().pk]),
                    reverse('inventory:storagelocation_list')):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        nobody = get_user_model().objects.create_user('per', 'per@example.com', 'x')
        self.client.force_login(nobody)
        self.assertEqual(self.client.get(reverse('inventory:storage')).status_code, 403)

    def test_the_activity_log_names_what_was_done(self):
        self.receive('100', reference='DN-1')
        delivery = InventoryOperation.objects.get()
        entry = AuditLog.objects.get(entity_type='inventory operation', action='create')
        self.assertEqual(entry.entity_label, f'Delivery · WH-1 · GR-4 L1 · {self.day(10).isoformat()}')
        self.assertIn('WH-1 · Grower 4 (GR-4) · lot L1', entry.changes['Lines'][1])
        services.void(self.user, delivery, 'Wrong supplier')
        void = AuditLog.objects.get(entity_type='inventory operation', action='void')
        self.assertEqual(void.changes, {'Reason for voiding': [None, 'Wrong supplier']})
        self.assertTrue(AuditLog.objects.filter(entity_type='lot', action='delete').exists())

    def test_the_database_viewer_lists_the_store(self):
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        page = self.client.get(reverse('core:database'))
        for table in ('storage_locations', 'inventory_items', 'inventory_lots', 'inventory_operations',
                      'inventory_lines', 'inventory_reorder_levels'):
            self.assertContains(page, table)


class LanguageTests(StoreTestCase):
    def test_every_page_and_dialog_renders_in_each_language(self):
        self.receive('100', cost='1', currency='NOK')
        services.count(self.user, location=self.store, day=self.day(1), lines=[(self.lot(), D(90))],
                       at=time(18, 0))
        item, lot = InventoryItem.objects.get(), self.lot()
        storage = reverse('inventory:storage')
        urls = [storage, *(f'{storage}?tab={tab}' for tab in ('stock', 'movements', 'counts')),
                f'{storage}?tab=movements&kind=feeding', reverse('inventory:receive'), reverse('inventory:issue'),
                f'{reverse("inventory:write_off")}?location={self.store.pk}&lot={lot.pk}', reverse('inventory:return'),
                reverse('inventory:transfer'), f'{reverse("inventory:count")}?location={self.store.pk}',
                reverse('inventory:void', args=[InventoryOperation.objects.first().pk]),
                reverse('inventory:item', args=[item.pk]), reverse('inventory:lot', args=[lot.pk]),
                reverse('inventory:storagelocation_list'), reverse('inventory:storagelocation_create'),
                reverse('inventory:storagelocation_edit', args=[self.store.pk]),
                reverse('inventory:storagelocation_delete', args=[self.store.pk])]
        for language in ('en', 'tr', 'nb'):
            Profile.objects.update_or_create(user=self.user, defaults={'language': language})
            for url in urls:
                for headers in ({}, MODAL):
                    with self.subTest(language=language, url=url, modal=bool(headers)):
                        response = self.client.get(url, headers=headers)
                        self.assertEqual(response.status_code, 200)
                        self.assertNotIn('%(', response.content.decode())
        Profile.objects.update_or_create(user=self.user, defaults={'language': 'nb'})
        self.assertContains(self.client.get(storage), 'Lager')


class FeedingEnteredAgainPageTests(StoreTestCase):
    """R4-M1 of REVIEW-4: a voided feeding is entered again from the feeding list, both looks, passing `replaces`; the
    dialog it opens is the voided record's feeding, and what it records keeps that record's place in the store's book."""

    def test_the_list_offers_enter_again_and_the_dialog_keeps_the_place(self):
        from datetime import datetime
        from pathlib import Path
        from unittest import mock

        from django.conf import settings
        from django.test import override_settings

        from core.island_props import props_of
        from core.testing import CLOCK
        from farm.feeding import services as feeding
        from farm.models import FeedingRecord, Tank
        from farm.models.site import zone_of
        from farm.tests.helpers import make_species, may_record, stock_fish
        unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                   water_type='freshwater', status='preparing', shape='rectangular',
                                   material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, unit, count=8000, weight='500', days_ago=20, species=make_species())
        may_record(self.user, 'view_feedingrecord', 'add_feedingrecord', 'delete_feedingrecord')
        self.receive('1000', days_ago=5, location=self.silo)
        lot = self.lot()
        zone = zone_of(self.bergen)

        def at(hour):
            return mock.patch(CLOCK, return_value=datetime.combine(self.today, time(hour, 0), tzinfo=zone))
        with at(8):
            fed = feeding.record_feeding(self.user, unit=unit, day=self.today, feed=self.feed, amount_kg=D(50),
                                         ack=True)
        with at(9):
            counted = services.count(self.user, location=self.silo, day=self.today, lines=[(lot, D(950))])
        feeding.void_feeding(self.user, fed, 'The wrong feeder')
        records, again = reverse('farm:feeding_records'), f'?replaces={fed.pk}'
        self.assertContains(self.client.get(records, {'voided': '1', 'ui': 'classic'}), again)
        manifest = str(Path(settings.BASE_DIR) / 'core' / 'testdata' / 'islands-prodrest-manifest.json')
        with override_settings(ISLANDS_MANIFEST=manifest):
            listed = props_of(self.client.get(records, {'voided': '1', 'ui': 'next'}).content.decode(), 'list-page')
        self.assertIn(again, str(listed))
        url = f'{reverse("farm:feeding_record", args=[unit.pk])}{again}'
        form = self.client.get(url, headers={'X-Modal': '1'}).context['form']
        self.assertEqual((str(form.initial['replaces']), form.initial['date'], form.initial['amount_kg']),
                         (str(fed.pk), self.today, fed.amount_kg))
        data = {'token': str(uuid.uuid4()), 'date': self.today.isoformat(), 'feed': str(self.feed.pk),
                'amount_kg': '50', 'meals': '', 'time': '', 'feeder': '', 'notes': '', 'target': '',
                'replaces': str(fed.pk)}
        self.assertEqual(self.client.post(url, data, headers={'X-Modal': '1'}).status_code, 204)
        self.assertEqual(FeedingRecord.objects.get(replaces=fed).placed_by, fed.created_at)
        self.assertEqual((read.count_variances(counted), self.on_hand(self.silo)),
                         ([(lot, D(950), D(950), D(0))], 950))
        self.assertNotContains(self.client.get(records, {'voided': '1', 'ui': 'classic'}), again)     # once
