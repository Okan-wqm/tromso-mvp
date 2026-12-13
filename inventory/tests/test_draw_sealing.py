"""A taking for confidential work (plan/medicine-stock/SPEC.md v2, 2.4, 2.8a, 7; M1, M3): its draw is sealed with its
treatment, the operation is hidden while the draw is, its lines with it. Someone outside the work never sees, joins nor
voids it, and their activity log token never moves with it; the store's book reads as the system and counts it for
everyone, so a stock figure is the same whoever looks."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core import audit, sealing
from experiments.tests import world
from experiments.tests.world import person

from .. import read, services
from ..models import InventoryItem, InventoryLine, InventoryOperation

D = Decimal
KEEPER = ('inventory.view_inventoryoperation', 'inventory.add_inventoryoperation', 'inventory.delete_inventoryoperation',
          'inventory.view_storagelocation', 'farm.view_treatment')


class DrawSealingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_medicine(cls)
        cls.keeper = person('keeper', *KEEPER)              # the farm's store keeper: not in X's team

    def test_the_managers_hide_the_taking_from_whoever_may_not_see_the_work(self):
        from ..models import TreatmentDraw
        taking = self.taking
        for user, shown in ((self.staff, False), (self.keeper, False), (self.lead, True), (self.boss, True)):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                self.assertEqual(TreatmentDraw.objects.filter(operation=taking).exists(), shown)
                self.assertEqual(InventoryOperation.all_objects.filter(pk=taking.pk).exists(), shown)
                self.assertEqual(InventoryLine.objects.filter(operation=taking).exists(), shown)
        with sealing.system('test: the system reads every row'):
            self.assertTrue(InventoryLine.objects.filter(operation=taking).exists())

    def test_the_book_counts_the_taking_for_everyone(self):
        item = InventoryItem.objects.get(medicine=self.medicine)
        bucket = (self.cabinet.pk, self.medicine_lot.pk)
        for user in (self.staff, self.keeper, self.lead):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                self.assertEqual(read.folds([item])[item.pk].balance(bucket, self.today), D('1.6'))

    def test_a_taking_hidden_from_a_person_is_not_voided_by_them(self):
        with sealing.as_viewer(self.keeper), self.assertRaises(ValidationError) as caught:
            services.void(self.keeper, self.taking, 'Not mine')
        self.assertEqual(caught.exception.message_dict, {'__all__': ['This operation is not shown to you.']})
        self.assertFalse(InventoryOperation.all_objects.get(pk=self.taking.pk).is_deleted)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.get(reverse('inventory:void', args=[self.taking.pk])).status_code, 404)

    def test_an_outsiders_token_does_not_move_with_a_taking(self):
        # M1: the taking's log entries are written after its draw, so they are stamped with the treatment's work
        with sealing.as_viewer(self.staff):
            outside = audit.revision()
        with sealing.as_viewer(self.lead):
            inside = audit.revision()
        with sealing.as_viewer(self.boss):          # the work's own write, in its writer's reading (never the system's)
            services.draw_for_treatment(self.boss, treatment=self.treatment, location=self.cabinet,
                                        lot=self.medicine_lot, day=self.treatment.end_date, quantity=D('0.1'))
        with sealing.as_viewer(self.staff):
            self.assertEqual(audit.revision(), outside)
        with sealing.as_viewer(self.lead):
            self.assertNotEqual(audit.revision(), inside)

    def test_the_amount_counts_every_taking_inside_a_system_block(self):
        # L6: the lice report reads inside a system block; the hook follows it, whoever is looking
        from farm.health import read as health_read
        with sealing.as_viewer(self.staff), sealing.system('test: the lice report'):
            used = health_read.amount_used([self.treatment])[self.treatment.pk]
        self.assertEqual(used, health_read.AmountUsed(D('0.400'), 'KILO', 'taken'))

    def test_a_hidden_taking_is_not_entered_again_by_someone_who_may_not_see_it(self):
        with sealing.as_viewer(self.boss):
            services.void(self.boss, self.taking, 'Typed twice')
        with sealing.as_viewer(self.keeper), self.assertRaises(ValidationError) as caught:
            services.write_off(self.keeper, location=self.cabinet, lot=self.medicine_lot, day=self.today,
                               quantity=D('0.1'), reason='damaged', replaces=self.taking)
        self.assertEqual(caught.exception.message_dict, {'replaces': ['This operation is not shown to you.']})
