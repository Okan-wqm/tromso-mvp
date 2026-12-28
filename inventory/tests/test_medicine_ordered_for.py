"""A medicine is ordered for one treatment, of one site's fish (LAW-2, 28.12.2026). Mattilsynet's guidance: what is left of it is
not stored at the site for later use, and it is not used at another site. The store took it for any treatment and moved it to
any site without a word. Now a delivery's line says the prescription and the site it was ordered for; a lot taken on another
prescription, for another site or after an earlier treatment, and a lot moved to another site, are asked about: a tick, stored
on the operation and logged as critical, never a refusal. And what is left after its treatment is listed until it is handed
in."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse

from core import audit
from core.models import AuditLog
from core.testing import rewriting
from farm.models import Treatment
from farm.stock.dates import shown_date

from .. import read, services
from ..models import InventoryLine, InventoryOperation, StorageLocation
from .test_draws import DrawFixtures
from .test_medicine_stock import MODAL

D = Decimal
ACK = ['medicine_ack']
SAID = 'Medicine ordered for another treatment or site, accepted'


class OrderedFixtures(DrawFixtures):
    def ordered(self, number='S7', prescription='RX-1', site=None, received=2, **fields):
        """A delivery of 2.5 L of lot `number`, ordered on `prescription` for `site` (None: its location's own), taken in
        `received` days ago."""
        row = self.row(lot_number=number, prescription_ref=prescription, ordered_for=str(site.pk) if site else '', **fields)
        answer = self.post_delivery([row], date=self.day(received).isoformat())
        self.assertEqual(answer.status_code, 204, answer.content.decode()[:2000])
        return InventoryOperation.objects.filter(kind='receipt').latest('entered'), self.medicine_lot(number)

    def entry(self, operation):
        return AuditLog.objects.get(entity_type='inventory operation', entity_id=str(operation.pk), action='create')

    def critical(self, operation, *words):
        self.assertTrue(InventoryOperation.objects.get(pk=operation.pk).medicine_ack)
        entry = self.entry(operation)
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        for word in words:
            self.assertIn(word, audit.said(entry.changes[SAID][1]))


class DeliveryTests(OrderedFixtures):
    def test_a_delivery_says_what_the_medicine_was_ordered_for(self):
        delivery, lot = self.ordered(site=self.tromso)
        line = delivery.lines.get()
        self.assertEqual((line.prescription_ref, line.ordered_for), ('RX-1', self.tromso))
        self.assertIn(', prescription RX-1, ordered for Tromso', self.entry(delivery).changes['Lines'][1])
        for look in ('classic', 'next'):
            page = self.client.get(reverse('inventory:lot', args=[lot.pk]), {'ui': look})
            self.assertContains(page, 'prescription RX-1')
            self.assertContains(page, 'ordered for Tromso')

    def test_the_locations_own_site_is_not_stored_twice(self):
        delivery, _lot = self.ordered(site=self.bergen)
        self.assertIsNone(delivery.lines.get().ordered_for)

    def test_a_feed_was_ordered_for_nothing(self):
        answer = self.post_delivery([self.row(product=f'feed:{self.feed.pk}', unit='', prescription_ref='RX-1')],
                                    supplier=self.mill)
        self.assertContains(answer, 'Only a medicine has a prescription', status_code=422)

    def test_the_database_keeps_it_to_delivered_lines(self):
        operation = self.take()
        with rewriting(InventoryLine):
            for fields in ({'prescription_ref': 'RX-1'}, {'ordered_for': self.tromso}):
                with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                    InventoryLine.objects.filter(operation=operation).update(**fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InventoryOperation.objects.filter(kind='receipt').update(medicine_ack=True)


class TakingTests(OrderedFixtures):
    def test_the_medicine_ordered_for_the_treatment_is_not_asked_about(self):
        _delivery, lot = self.ordered(prescription='rx - 1')                     # as another hand writes RX-1
        self.assertFalse(self.take(lot=lot).medicine_ack)
        self.assertFalse(self.take(quantity=D('0.1')).medicine_ack)              # S1 says no prescription: nothing to compare

    def test_another_prescription_is_asked_about_and_gone_past_with_a_tick(self):
        _delivery, lot = self.ordered(prescription='RX-9')
        self.assertEqual(self.refused(self.take, lot=lot), {'medicine_ack': [
            'Lot S7 of Test Florfenicol was ordered on prescription RX-9, and this treatment is on RX-1: a medicine is given to '
            'the fish it was prescribed for.']})
        self.critical(self.take(lot=lot, acks=ACK), 'RX-9')

    def test_a_medicine_ordered_for_another_site_is_asked_about(self):
        _delivery, lot = self.ordered(site=self.tromso)
        self.assertEqual(self.refused(self.take, lot=lot), {'medicine_ack': [
            'Lot S7 of Test Florfenicol was ordered for Tromso, and these fish are at Bergen: a medicine ordered for one site '
            'is not used at another.']})
        self.critical(self.take(lot=lot, acks=ACK), 'ordered for Tromso')

    def test_what_is_left_after_an_earlier_treatment_is_asked_about(self):
        _delivery, lot = self.ordered(prescription='', received=6)               # nothing said: nothing to compare
        self.take(treatment=self.course(first=6, last=5), lot=lot, day=self.day(5))
        said = ('What is left of lot S7 of Test Florfenicol after the treatment that ended on '
                f'{shown_date(self.day(5))} is not kept for later use: it is returned to the pharmacy or handed in for '
                'destruction.')
        self.assertEqual(self.refused(self.take, lot=lot), {'medicine_ack': [said]})
        self.critical(self.take(lot=lot, acks=ACK), said)

    def test_one_lot_number_ordered_twice_was_ordered_for_each(self):
        self.ordered(prescription='RX-9', site=self.tromso)
        _delivery, lot = self.ordered(prescription='RX-1')
        self.assertFalse(self.take(lot=lot).medicine_ack)

    def test_two_courses_on_one_prescription_are_one_order(self):
        _delivery, lot = self.ordered(received=6)
        self.take(treatment=self.course(first=6, last=5), lot=lot, day=self.day(5))
        self.assertFalse(self.take(lot=lot).medicine_ack)

    def test_the_dialog_shows_the_question_and_its_box_and_saves_with_the_tick(self):
        _delivery, lot = self.ordered(prescription='RX-9')
        address = reverse('inventory:take', args=[self.treatment.pk])
        opened = self.client.get(address, {'ui': 'classic'})
        self.assertNotContains(opened, 'name="medicine_ack"')
        data = {'token': str(opened.context['form'].fields['token'].initial), 'source': f'{self.cabinet.pk}:{lot.pk}',
                'date': self.day(2).isoformat(), 'at': '', 'quantity': '0.4', 'replaces': ''}
        asked = self.client.post(address, data, headers=MODAL)
        self.assertContains(asked, 'name="medicine_ack"', status_code=422)
        self.assertContains(asked, 'was ordered on prescription RX-9', status_code=422)
        self.assertEqual(self.client.post(address, {**data, 'medicine_ack': 'on'}, headers=MODAL).status_code, 204)
        self.assertTrue(InventoryOperation.objects.latest('created_at').medicine_ack)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('inventory:storage'), {'tab': 'movements', 'ui': look}), SAID)


class TransferTests(OrderedFixtures):
    def setUp(self):
        super().setUp()
        self.north = StorageLocation.objects.create(site=self.tromso, name='Cabinet north', code='MC-9',
                                                    kind='medicine_cabinet')
        self.south = StorageLocation.objects.create(site=self.bergen, name='Cabinet south', code='MC-2',
                                                    kind='medicine_cabinet')

    def move(self, lot, destination, **fields):
        return services.transfer(self.user, source=self.cabinet, lot=lot, destination=destination, day=self.today,
                                 quantity=D(1), **fields)

    def test_a_medicine_moved_to_another_site_is_asked_about(self):
        lot = self.medicine_lot()
        self.assertEqual(self.refused(self.move, lot, self.north), {'medicine_ack': [
            'Lot S1 of Test Florfenicol was ordered for Bergen, and MC-9 is at Tromso: a medicine ordered for one site is not '
            'used at another.']})
        self.critical(self.move(lot, self.north, acks=ACK), 'MC-9 is at Tromso')

    def test_a_move_inside_the_site_and_one_to_the_site_it_was_ordered_for_are_not(self):
        self.assertFalse(self.move(self.medicine_lot(), self.south).medicine_ack)
        _delivery, lot = self.ordered(site=self.tromso)                          # a central store at Bergen
        self.assertFalse(self.move(lot, self.north).medicine_ack)

    def test_a_feed_is_moved_as_before(self):
        self.receive('1250')
        lot = InventoryLine.objects.get(lot__item__feed=self.feed).lot
        moved = services.transfer(self.user, source=self.store, lot=lot, destination=self.north, day=self.today, quantity=D(1))
        self.assertFalse(moved.medicine_ack)


class LeftOverTests(OrderedFixtures):
    def test_what_is_left_is_listed_from_the_day_after_the_treatment_until_it_is_handed_in(self):
        self.assertEqual(read.overview().leftover, [])                          # no treatment used it yet
        self.take()
        [row] = read.overview().leftover
        self.assertEqual((row.lot, row.quantity), (self.medicine_lot(), D('2.1')))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('inventory:storage'), {'ui': look})
            self.assertContains(page, '2.1 L of Test Florfenicol, lot S1, is left in MC-1 (Bergen) after its treatment')
            self.assertContains(page, f'{reverse("inventory:write_off")}?location={self.cabinet.pk}')
        services.write_off(self.user, location=self.cabinet, lot=self.medicine_lot(), day=self.today, quantity=D('2.1'),
                           reason='destroyed', notes='Waste receiver, note 12')
        self.assertEqual(read.overview().leftover, [])

    def test_a_lot_a_running_treatment_uses_is_not_left_over(self):
        self.take()
        running = self.course(first=1, last=-2)
        self.assertEqual(Treatment.objects.get(pk=running.pk).end_date, self.day(-2))
        self.take(treatment=running, day=self.day(1))
        self.assertEqual(read.overview().leftover, [])
