"""A taking for confidential work (plan/medicine-stock/SPEC.md v2, 2.4, 2.8a, 7; M1, M3): its draw is sealed with its
treatment, the operation is hidden while the draw is, its lines with it. Someone outside the work never sees, joins nor
voids it, and their activity log token never moves with it; the store's book reads as the system and counts it for
everyone, so a stock figure is the same whoever looks."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core import audit, sealing
from experiments.models import Member
from experiments.tests import world
from experiments.tests.world import person
from farm import withdrawal_gate
from farm.models import Treatment
from farm.stock.dates import shown_date

from .. import read, services
from ..models import InventoryItem, InventoryLine, InventoryOperation

D = Decimal
MODAL = {'X-Modal': '1'}
TAKING_AGAIN = ('A taking for a treatment is entered again as a taking for the same treatment, or for the one recorded '
                'in its place.')
KEEPER = ('inventory.view_inventoryoperation', 'inventory.add_inventoryoperation', 'inventory.delete_inventoryoperation',
          'inventory.view_storagelocation', 'farm.view_treatment')


class DrawSealingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_medicine(cls)
        cls.keeper = person('keeper', *KEEPER)              # the farm's store keeper: not in X's team
        cls.member = person('member', *KEEPER, *world.EXPERIMENT_RIGHTS)     # a store keeper in X's team
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def test_the_managers_hide_the_taking_from_whoever_may_not_see_the_work(self):
        from ..models import TreatmentDraw
        taking = self.taking
        for user, shown in ((self.staff, False), (self.keeper, False), (self.lead, True), (self.boss, True)):
            with self.subTest(user=user.username), world.as_person(user):
                self.assertEqual(TreatmentDraw.objects.filter(operation=taking).exists(), shown)
                self.assertEqual(InventoryOperation.all_objects.filter(pk=taking.pk).exists(), shown)
                self.assertEqual(InventoryLine.objects.filter(operation=taking).exists(), shown)
        with sealing.system('test: the system reads every row'):
            self.assertTrue(InventoryLine.objects.filter(operation=taking).exists())

    def test_the_book_counts_the_taking_for_everyone(self):
        item = InventoryItem.objects.get(medicine=self.medicine)
        bucket = (self.cabinet.pk, self.medicine_lot.pk)
        for user in (self.staff, self.keeper, self.lead):
            with self.subTest(user=user.username), world.as_person(user):
                self.assertEqual(read.folds([item])[item.pk].balance(bucket, self.today), D('1.6'))

    def test_a_taking_hidden_from_a_person_is_not_voided_by_them(self):
        with world.as_person(self.keeper), self.assertRaises(ValidationError) as caught:
            services.void(self.keeper, self.taking, 'Not mine')
        self.assertEqual(caught.exception.message_dict, {'__all__': ['This operation is not shown to you.']})
        self.assertFalse(InventoryOperation.all_objects.get(pk=self.taking.pk).is_deleted)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.get(reverse('inventory:void', args=[self.taking.pk])).status_code, 404)

    def test_an_outsiders_token_does_not_move_with_a_taking(self):
        # M1: the taking's log entries are written after its draw, so they are stamped with the treatment's work
        with world.as_person(self.staff):
            outside = audit.revision()
        with world.as_person(self.lead):
            inside = audit.revision()
        with world.as_person(self.boss):          # the work's own write, in its writer's reading (never the system's)
            services.draw_for_treatment(self.boss, treatment=self.treatment, location=self.cabinet,
                                        lot=self.medicine_lot, day=self.treatment.end_date, quantity=D('0.1'))
        with world.as_person(self.staff):
            self.assertEqual(audit.revision(), outside)
        with world.as_person(self.lead):
            self.assertNotEqual(audit.revision(), inside)

    def test_the_amount_counts_every_taking_inside_a_system_block(self):
        # L6: the lice report reads inside a system block; the hook follows it, whoever is looking
        from farm.health import read as health_read
        with world.as_person(self.staff), sealing.system('test: the lice report'):
            used = health_read.amount_used([self.treatment])[self.treatment.pk]
        self.assertEqual(used, health_read.AmountUsed(D('0.400'), 'KILO', 'taken'))

    def test_a_hidden_taking_is_not_entered_again_by_someone_who_may_not_see_it(self):
        with world.as_person(self.boss):
            services.void(self.boss, self.taking, 'Typed twice')
        with world.as_person(self.keeper), self.assertRaises(ValidationError) as caught:
            services.write_off(self.keeper, location=self.cabinet, lot=self.medicine_lot, day=self.today,
                               quantity=D('0.1'), reason='damaged', replaces=self.taking)
        self.assertEqual(caught.exception.message_dict, {'replaces': ['This operation is not shown to you.']})

    # ---- through the dialogs, as the person signed in ----------------------------------------------------------------
    def course(self, unit, notes, first=None, last=None):
        """A course of the world's Salmosan from the store in `unit`, on X's course's days unless given (`first`,
        `last`), written straight in the database."""
        with withdrawal_gate.opened('test fixture: a course from the store written straight in the database'):
            course = Treatment.objects.create(method='bath', medicine=self.medicine, reason='sea_lice',
                                              start_date=first or self.treatment.start_date,
                                              end_date=last or self.treatment.end_date, medicine_source='store',
                                              notes=notes)
            course.units.set([unit])
        return course

    def post_take(self, treatment, replaces=None, quantity='0.4', lot=None, day=None):
        return self.client.post(reverse('inventory:take', args=[treatment.pk]), {
            'token': str(uuid.uuid4()), 'source': f'{self.cabinet.pk}:{(lot or self.medicine_lot).pk}',
            'date': (day or self.treatment.start_date).isoformat(), 'quantity': quantity, 'at': '', 'side': '',
            'replaces': str(replaces.pk) if replaces is not None else ''}, headers=MODAL)

    def test_a_taking_on_a_unit_in_confidential_work_today_is_refused_to_an_outsider(self):
        # The guard of every fish write (farm.stock.services.refuse_withheld) reads the treatment's units as stored
        # (core-fixes-6a M1: read through the sealed manager as the person, the unit in confidential work was left out
        # and the guard passed). A course of X's first tank given before X began is everyone's to read (its days lie
        # outside the cell), but the tank is in X's cell today: the store keeper outside X is refused before anything
        # is written; X's member takes for it.
        from inventory import services as store
        from inventory.models import InventoryLot
        first, last = self.today - timedelta(days=9), self.today - timedelta(days=7)
        store.receive(self.boss, supplier=self.pharmacy, day=first, lines=[
            (self.medicine, 'S-0901', self.today + timedelta(days=200), self.cabinet, D('1'), None, '')])
        lot = InventoryLot.objects.get(number='S-0901')
        before = self.course(self.sealed_tanks[0], 'a course before the trial', first, last)
        operations = InventoryOperation.all_objects.count()
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.get(reverse('inventory:take', args=[before.pk]), headers=MODAL).status_code, 200)
        sent = self.post_take(before, quantity='0.1', lot=lot, day=first)
        self.assertEqual(sent.status_code, 422)
        self.assertEqual(sent.context['form'].non_field_errors(), [
            'A unit of this record is in confidential work whose fish data is not shared with you: you cannot record '
            'or void its stock or its feeding.'])
        self.assertEqual(InventoryOperation.all_objects.count(), operations)
        self.client.force_login(self.member)
        self.assertEqual(self.post_take(before, quantity='0.1', lot=lot, day=first).status_code, 204)

    def test_the_taking_service_refuses_a_treatment_not_shown_in_the_persons_reading(self):
        # SPEC 5.15 at the service, in its person's reading (the dialog answers 404 before it is asked)
        with world.as_person(self.keeper), self.assertRaises(ValidationError) as caught:
            services.draw_for_treatment(self.keeper, treatment=self.treatment, location=self.cabinet,
                                        lot=self.medicine_lot, day=self.treatment.end_date, quantity=D('0.1'))
        self.assertEqual(caught.exception.message_dict, {'__all__': ['This treatment is not shown to you.']})

    def post_void(self, operation):
        return self.client.post(reverse('inventory:void', args=[operation.pk]),
                                {'reason': 'Taken for the wrong course'}, headers=MODAL)

    def test_take_from_the_store_for_a_treatment_not_shown_is_not_found_and_takes_nothing(self):
        # SPEC 5.15: no taking, and no void of a taking, of a treatment the person may not read; X's team takes
        operations = InventoryOperation.all_objects.count()
        self.client.force_login(self.keeper)
        url = reverse('inventory:take', args=[self.treatment.pk])
        self.assertEqual(self.client.get(url, headers=MODAL).status_code, 404)
        self.assertEqual(self.post_take(self.treatment, quantity='0.1').status_code, 404)
        self.assertEqual(self.post_void(self.taking).status_code, 404)
        self.assertEqual(InventoryOperation.all_objects.count(), operations)
        self.assertFalse(InventoryOperation.all_objects.get(pk=self.taking.pk).is_deleted)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url, headers=MODAL).status_code, 200)
        self.assertEqual(self.post_take(self.treatment, quantity='0.1').status_code, 204)

    def test_a_write_leaving_a_hidden_taking_short_names_it_without_its_work(self):
        # SPEC 2.8a, 7.2: the shortfall is the store's book (the system's figure) in the person's words: someone
        # outside X is told of "a taking for confidential work" on its day from its location, never the kind of
        # operation nor to void it; X's team member is told of the issue, as of any operation
        day = shown_date(self.taking.date)
        hidden = (f'A taking for confidential work of {day} from MC-1 would be left without its stock: only 0.2 kg of '
                  'Salmosan vet., lot S-2611, would be there. Correct this one.')
        shown = (f'The issue of {day} from MC-1 would be left without its stock: only 0.2 kg of Salmosan vet., lot '
                 'S-2611, would be there. Void that operation first, or correct this one.')
        for user, said in ((self.keeper, hidden), (self.member, shown)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                sent = self.client.post(reverse('inventory:write_off'), {
                    'token': str(uuid.uuid4()), 'source': f'{self.cabinet.pk}:{self.medicine_lot.pk}',
                    'date': (self.taking.date - timedelta(days=1)).isoformat(), 'quantity': '1.8', 'reason': 'damaged',
                    'notes': '', 'at': '', 'side': ''}, headers=MODAL)
                self.assertEqual(sent.status_code, 422)
                self.assertEqual(sent.context['form'].non_field_errors(), [said])
        # the void of the delivery it was drawn from: the same words, and nothing voided
        delivery = InventoryOperation.objects.get(kind='receipt', lines__location=self.cabinet)
        self.client.force_login(self.keeper)
        sent = self.post_void(delivery)
        self.assertEqual(sent.status_code, 422)
        self.assertEqual(sent.context['form'].non_field_errors(), [
            f'A taking for confidential work of {day} from MC-1 would be left without its stock: only 0 kg of Salmosan '
            'vet., lot S-2611, would be there. Correct this one.'])
        self.assertNotContains(sent, 'Void that operation first', status_code=422)
        self.assertFalse(InventoryOperation.all_objects.get(pk=delivery.pk).is_deleted)

    def test_a_taking_is_entered_again_within_its_work_and_never_across(self):
        # M2 (SPEC 3, 5.16) through the dialogs, as X's team member, who sees both: X's voided taking is entered again
        # for another course of X (the same work), never for an open course; an open voided taking never for X's
        second = self.course(self.sealed_tanks[0], 'XQZ second course')
        open_course = self.course(self.open_tank, 'open course')
        self.client.force_login(self.member)
        self.assertEqual(self.post_void(self.taking).status_code, 204)
        refused = self.post_take(open_course, replaces=self.taking)
        self.assertEqual(refused.status_code, 422)
        self.assertIn(TAKING_AGAIN, refused.context['form'].non_field_errors())
        sent = self.post_take(second, replaces=self.taking)
        self.assertEqual(sent.status_code, 204, sent.content.decode()[:2000])
        self.assertEqual(InventoryOperation.objects.get(replaces=self.taking).draw.treatment, second)
        self.assertEqual(self.post_take(open_course).status_code, 204)
        open_taking = InventoryOperation.objects.get(draw__treatment=open_course)
        self.assertEqual(self.post_void(open_taking).status_code, 204)
        refused = self.post_take(second, replaces=open_taking)
        self.assertEqual(refused.status_code, 422)
        self.assertIn(TAKING_AGAIN, refused.context['form'].non_field_errors())
        self.assertFalse(InventoryOperation.all_objects.filter(replaces=open_taking).exists())
