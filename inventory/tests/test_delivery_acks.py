"""A delivery that is not as it should be is asked about, stored as accepted and logged critical, never refused (the
coordinator's decision on 5-G2 and 4-G1, 5-G4 and 5-G10 of 2026-12-26; Q-S5 keeps a feed's lot number and expiry
optional): from a blocked or suspended supplier, of a lot expired on the day it came, of medicated feed without its lot
number or expiry."""
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from core.models import AuditLog
from farm.models import Feed

from .. import services
from ..models import InventoryLot, InventoryOperation
from .helpers import D, StoreTestCase, receipt_data, receipt_row

ISLANDS = Path(settings.BASE_DIR) / 'core' / 'testdata' / 'islands-prodrest-manifest.json'
ACKS = ('supplier_ack', 'expired_ack', 'no_lot_ack')


class DeliveryAckTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.medicated = Feed.objects.create(name='Medicated 4', code='MED-4', feed_type='medicated', pellet_size_mm=D(4))

    def mark(self, status):
        type(self.mill).objects.filter(pk=self.mill.pk).update(status=status)
        self.mill.refresh_from_db()

    def ticks(self, operation):
        operation.refresh_from_db()
        return [name for name in ACKS if getattr(operation, name)]

    def logged(self, operation):
        return AuditLog.objects.get(entity_id=str(operation.pk), action='create')

    def test_an_ordinary_delivery_is_asked_nothing_whatever_is_ticked(self):
        made = self.receive('100', acks=ACKS)
        self.assertEqual((self.ticks(made), self.logged(made).severity), ([], 'normal'))
        without_number = self.receive('100', number='', expiry_in=None)        # Q-S5: ordinary feed may have neither
        self.assertEqual(self.logged(without_number).severity, 'normal')

    def test_a_blocked_or_a_suspended_supplier_is_asked_about(self):
        for status, word in (('blocked', 'Blocked'), ('suspended', 'Suspended')):
            with self.subTest(status):
                self.mark(status)
                before = InventoryOperation.objects.count()
                self.assertEqual(self.refused(self.receive, '100'), {
                    'supplier_ack': [f'{self.mill} is marked “{word}” (Purchasing › Suppliers).']})
                self.assertEqual(InventoryOperation.objects.count(), before)
                made = self.receive('100', acks=['supplier_ack'])
                self.assertEqual(self.ticks(made), ['supplier_ack'])
                entry = self.logged(made)
                self.assertEqual((entry.severity, entry.user), ('critical', self.user))
                self.assertIn(['From a blocked or suspended supplier, accepted',
                               [None, f'{self.mill} is marked “{word}” (Purchasing › Suppliers).']],
                              [[name, change] for name, change in entry.changes.items()])
        self.mark('inactive')                                    # not used at the moment: no warning about it
        self.assertEqual(self.ticks(self.receive('100')), [])

    def test_a_lot_expired_on_the_day_it_came_is_asked_about(self):
        self.assertEqual(self.ticks(self.receive('100', days_ago=5, expiry_in=-5)), [])        # good on its last day
        asked = self.refused(self.receive, '100', days_ago=5, number='OLD', expiry_in=-6)
        self.assertEqual(list(asked), ['expired_ack'])
        self.assertIn('Grower 4 (GR-4), lot OLD, expired on ', asked['expired_ack'][0])
        self.assertFalse(InventoryLot.all_objects.filter(number='OLD').exists())               # nothing half written
        made = self.receive('100', days_ago=5, number='OLD', expiry_in=-6, acks=['expired_ack'])
        self.assertEqual((self.ticks(made), self.logged(made).severity), (['expired_ack'], 'critical'))
        # a known lot named without its date is asked about by the date it has
        self.assertEqual(list(self.refused(self.receive, '10', days_ago=4, number='OLD', expiry_in=None)), ['expired_ack'])
        # what has expired since it came is not asked about: it was good that day
        self.assertEqual(self.ticks(self.receive('100', days_ago=5, number='SINCE', expiry_in=-1)), [])

    def test_medicated_feed_without_its_lot_or_expiry_is_asked_about(self):
        for number, expiry_in in (('', 60), ('M-1', None), ('', None)):
            with self.subTest(number=number, expiry_in=expiry_in):
                asked = self.refused(self.receive, '100', feed=self.medicated, number=number, expiry_in=expiry_in)
                self.assertEqual(list(asked), ['no_lot_ack'])
                made = self.receive('100', feed=self.medicated, number=number, expiry_in=expiry_in, acks=['no_lot_ack'])
                self.assertEqual((self.ticks(made), self.logged(made).severity), (['no_lot_ack'], 'critical'))
        self.assertEqual(self.ticks(self.receive('100', feed=self.medicated, number='M-2')), [])

    def test_each_question_is_answered_by_its_own_tick(self):
        self.mark('blocked')
        fields = {'feed': self.medicated, 'number': '', 'expiry_in': -30}
        self.assertEqual(list(self.refused(self.receive, '100', **fields)), list(ACKS))
        self.assertEqual(list(self.refused(self.receive, '100', acks=['supplier_ack'], **fields)), list(ACKS[1:]))
        self.assertEqual(self.ticks(self.receive('100', acks=ACKS, **fields)), list(ACKS))

    def test_the_log_is_english_whoever_ticks(self):
        self.mark('blocked')
        with translation.override('tr'):
            made = self.receive('100', acks=['supplier_ack'])
        self.assertIn('is marked “Blocked”', str(self.logged(made).changes))

    def test_the_database_keeps_a_tick_on_a_delivery_only(self):
        self.receive('100')
        taken = services.issue(self.user, location=self.store, lot=self.lot(), day=self.day(2), quantity=D(1), reason='samples')
        for name in ACKS:
            with self.subTest(name), self.assertRaises(IntegrityError), transaction.atomic():
                InventoryOperation.objects.filter(pk=taken.pk).update(**{name: True})

    def test_a_return_to_a_blocked_supplier_and_a_count_of_an_expired_lot_are_not_asked(self):
        """Goods sent back to it, and what is found on the shelf, are what the farm should record."""
        self.receive('100')
        self.mark('blocked')
        services.return_to_supplier(self.user, location=self.store, lot=self.lot(), day=self.day(2), quantity=D(10),
                                    supplier=self.mill)
        services.count(self.user, location=self.store, day=self.today, lines=[(self.lot(), D(90))],
                       found=[(self.feed, 'OLD', self.day(30), D(5))])
        self.assertEqual(self.on_hand(self.store, 'OLD'), D(5))

    def test_the_dialog_shows_the_box_once_it_is_asked_and_records_with_it(self):
        self.mark('blocked')
        url = reverse('inventory:receive')
        self.assertNotContains(self.client.get(url), 'name="supplier_ack"')
        data = receipt_data(self, [receipt_row(self)])
        asked = self.client.post(url, data)
        self.assertContains(asked, 'name="supplier_ack"', status_code=422)
        self.assertContains(asked, 'is marked “Blocked”', status_code=422)
        self.assertNotContains(asked, 'name="expired_ack"', status_code=422)
        self.assertContains(asked, 'value="1000"', status_code=422)                    # what was typed stays
        self.assertEqual(self.client.post(url, {**data, 'supplier_ack': 'on'}).status_code, 302)
        self.assertEqual(self.ticks(InventoryOperation.objects.get()), ['supplier_ack'])
        page = reverse('inventory:storage') + '?tab=movements'
        self.assertContains(self.client.get(page), 'From a blocked or suspended supplier, accepted')
        with override_settings(ISLANDS_MANIFEST=ISLANDS):
            self.assertContains(self.client.get(page + '&ui=next'), 'From a blocked or suspended supplier, accepted')

    @override_settings(ISLANDS_MANIFEST=ISLANDS)
    def test_the_new_look_asks_the_same(self):
        self.mark('suspended')
        url = reverse('inventory:receive') + '?ui=next'
        self.assertNotIn('supplier_ack', self.client.get(url).content.decode())
        data = receipt_data(self, [receipt_row(self)])
        asked = self.client.post(url, data)
        self.assertEqual(asked.status_code, 422)
        self.assertIn('supplier_ack', asked.content.decode())
        self.client.post(url, {**data, 'supplier_ack': 'on'})
        self.assertEqual(self.ticks(InventoryOperation.objects.get()), ['supplier_ack'])
