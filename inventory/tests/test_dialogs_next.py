"""The store's pages brought into the new look by COVERAGE.md branch 2, on THE test world (world(), its storage_world: Test
Store TS-01 holding two lots of Test Grower 4, an issue, a write-off voided again and a count), the clock at MOMENT:
Receive delivery, Issue, Write off, Return to supplier, Transfer and the void of an operation as dialogs drawn by the
record-form island (inventory/dialogs.py), an item's day-by-day book and a lot's trace as plates; each says everything its
classic page says (core.pagesays) in English, Norwegian and Turkish and opens no classic dialog. A refused dialog says why
(422) and records nothing; a dialog sent records. Count a location keeps its classic dialog (its own branch)."""
import uuid
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock, LookPages
from farm.models.site import zone_of

from ..models import InventoryItem, InventoryLot, InventoryOperation, OperationKind, StorageLocation

LANGUAGES = ('en', 'nb', 'tr')
DEPARTURES = {'issue': 'Issue', 'write_off': 'Write off', 'return': 'Return to supplier', 'transfer': 'Transfer'}


def fields_of(html):
    form = props_of(html, 'record-form')['form']
    return form, {field['name']: field for tab in form['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class StoreDialogsNextTests(DialogPages, LookPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.store = StorageLocation.objects.get(code='TS-01')
        self.lot = InventoryLot.objects.get(number='TL-2')
        self.from_row = {'location': str(self.store.pk), 'lot': str(self.lot.pk)}

    def test_receive_delivery_says_everything_with_its_lines(self):
        props = self.assert_dialog_says_all('store-receive', reverse('inventory:receive'))
        self.assertEqual(props['submit'], 'Receive delivery')
        self.assertEqual((props['grid']['legend'], props['grid']['add'], len(props['grid']['rows'])),
                         ('What was delivered', 'Add line', 1))
        # the lines' name in sight above them, as the classic dialog's legend (review M2): RowGrid draws it
        self.assertIs(props['grid']['caption'], True)

    def test_a_refused_delivery_says_why_keeps_its_lines_and_records_nothing(self):
        from farm.models import Feed
        before = InventoryOperation.all_objects.count()
        feed = Feed.objects.get(code='TG-4')
        refused = self.client.post(f"{reverse('inventory:receive')}?ui=next", {
            'token': str(uuid.uuid4()), 'date': '', 'supplier': '', 'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0',
            'lines-MIN_NUM_FORMS': '1', 'lines-MAX_NUM_FORMS': '30', 'lines-0-product': f'feed:{feed.pk}',
            'lines-0-lot_number': 'TL-NEW', 'lines-0-location': str(self.store.pk), 'lines-0-quantity': ''})
        self.assertEqual(refused.status_code, 422)
        props = props_of(refused.content.decode(), 'record-form')
        self.assertTrue(fields_of(refused.content.decode())[1]['date']['errors'])
        self.assertEqual(props['grid']['prefix'], 'lines')
        # the line comes back as it was typed, its missing quantity said on it (review L3)
        line = {field['name']: field for cell in props['grid']['rows'][0]['cells'] for field in cell}
        self.assertEqual((line['lines-0-product']['widget']['value'], line['lines-0-lot_number']['widget']['value']),
                         ([f'feed:{feed.pk}'], 'TL-NEW'))
        self.assertTrue(line['lines-0-quantity']['errors'])
        self.assertEqual(InventoryOperation.all_objects.count(), before)

    def test_each_departure_says_everything_from_a_stock_row(self):
        for name, heading in DEPARTURES.items():
            with self.subTest(dialog=name):
                props = self.assert_dialog_says_all(f'store-{name.replace("_", "-")}', reverse(f'inventory:{name}'),
                                                    self.from_row, keep=('en', 'nb') if name == 'issue' else ('en',))
                self.assertEqual(props['submit'], heading)
                source = fields_of_props(props)['source']
                self.assertEqual(source['widget']['value'], [f'{self.store.pk}:{self.lot.pk}'])

    def test_nothing_in_stock_is_said_before_the_fields(self):
        with mock.patch('inventory.views.read.buckets', return_value=[]):
            props = self.assert_dialog_says_all('store-issue-empty', reverse('inventory:issue'), keep=())
        self.assertEqual([block['text'] for block in props['intro'] if block['kind'] == 'notice'],
                         ['Nothing is in stock: receive a delivery first.'])

    def test_a_refused_issue_says_why_and_an_issue_sent_records(self):
        address = f"{reverse('inventory:issue')}?ui=next"
        data = {'token': str(uuid.uuid4()), 'source': f'{self.store.pk}:{self.lot.pk}', 'date': MOMENT.date().isoformat(),
                'quantity': '', 'reason': 'samples', 'notes': 'Test issue'}
        refused = self.client.post(address, data)
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[1]['quantity']['errors'])
        before = InventoryOperation.objects.filter(kind=OperationKind.ISSUE).count()
        sent = self.client.post(address, {**data, 'quantity': '5'})
        self.assertEqual(sent.status_code, 302)
        self.assertEqual(InventoryOperation.objects.filter(kind=OperationKind.ISSUE).count(), before + 1)
        made = InventoryOperation.objects.get(kind=OperationKind.ISSUE, notes='Test issue')
        self.assertEqual(made.lines.get(quantity__lt=0).quantity, Decimal('-5'))

    def test_an_issue_on_the_counted_day_asks_its_time_with_no_default(self):
        # REVIEW-2 of core-fixes-3: the new look asks as the classic dialog does, the day's count listed, nothing offered
        from datetime import timedelta
        address = f"{reverse('inventory:issue')}?ui=next"
        data = {'token': str(uuid.uuid4()), 'source': f'{self.store.pk}:{self.lot.pk}',
                'date': (MOMENT.date() - timedelta(days=2)).isoformat(), 'quantity': '5', 'reason': 'samples',
                'notes': 'Test issue'}
        refused = self.client.post(address, data)
        self.assertEqual(refused.status_code, 422)
        at = fields_of(refused.content.decode())[1]['at']
        self.assertEqual(at['errors'], ['This day has a count: TS-01 at 16:00. What time did this happen?'])
        self.assertIn(at['widget']['value'], (None, ''))
        self.assertEqual(self.client.post(address, {**data, 'at': '17:00'}).status_code, 302)
        made = InventoryOperation.objects.get(kind=OperationKind.ISSUE, notes='Test issue')
        self.assertEqual(timezone.localtime(made.ordered_at, zone_of(self.store.site)).strftime('%H:%M'), '17:00')

    def test_the_void_of_an_operation_says_everything_and_voids(self):
        issued = InventoryOperation.objects.filter(kind=OperationKind.ISSUE).order_by('date', 'created_at').first()
        props = self.assert_dialog_says_all('store-void', reverse('inventory:void', args=[issued.pk]))
        self.assertEqual((props['submit'], props['danger']), ('Void', True))
        address = f"{reverse('inventory:void', args=[issued.pk])}?ui=next"
        refused = self.client.post(address, {'reason': ''})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[1]['reason']['errors'])
        self.assertFalse(InventoryOperation.all_objects.get(pk=issued.pk).is_deleted)
        self.assertEqual(self.client.post(address, {'reason': 'Test: entered twice'}).status_code, 302)
        self.assertTrue(InventoryOperation.all_objects.get(pk=issued.pk).is_deleted)

    def test_an_items_book_and_a_lots_trace_are_plates_saying_everything_in_three_languages(self):
        item = InventoryItem.objects.get(feed__code='TG-4')
        lot = InventoryLot.objects.get(number='TL-1')
        for language in LANGUAGES:
            with self.subTest(language=language):
                book = self.assert_page_says_all(reverse('inventory:item', args=[item.pk]), language=language,
                                                 keep=f'store-item-{language}')
                trace = self.assert_page_says_all(reverse('inventory:lot', args=[lot.pk]), language=language,
                                                  keep=f'store-lot-{language}')
                self.assertIn('role="region"', book)
                self.assertIn('role="region"', trace)

    def test_count_a_location_keeps_its_classic_dialog(self):
        page = self.client.get(reverse('inventory:count'), {'ui': 'next'}).content.decode()
        main = page[page.index('<main'):page.index('</main>')]
        self.assertNotIn('data-island="record-form"', main)
        self.assertIn('name="lots-TOTAL_FORMS"', main)


def fields_of_props(props):
    return {field['name']: field for tab in props['form']['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}
