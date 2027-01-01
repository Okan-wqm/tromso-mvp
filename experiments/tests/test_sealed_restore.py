"""The restore of a delete and a unit hidden from the person restoring (review 1 of core-fixes-1, M1). A system's delete
keeps the links it clears (core.models.DetachedLink) and its restore puts them back (core.softdelete.restore); a unit a
sealed experiment has since placed is hidden from someone outside it. The restore reads its own bookkeeping as the
system, so it never loses such a link unseen: it refuses, as the delete does, a restore that would change a record the
person may not see, keeps the link, and someone who sees the unit restores it."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from core import sealing, softdelete
from core.models import AuditLog, DetachedLink
from farm import withdrawal_gate
from farm.models import System, Tank

from ..models import Experiment
from . import world


class SealedRestoreTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        # X's third tank: placed by the sealed experiment, empty, in no loop; put into a spare loop, which is deleted
        cls.unit = cls.sealed_tanks[2]
        cls.loop = System.objects.create(site=cls.site, production_department=cls.hall, name='Spare loop', code='SPL')
        with withdrawal_gate.opened('test fixture: an empty tank put into a loop'):
            Tank.objects.filter(pk=cls.unit.pk).update(system=cls.loop)
        with transaction.atomic():
            softdelete.execute(softdelete.plan_delete(System.objects.get(pk=cls.loop.pk)), cls.boss)

    def test_a_restore_that_would_change_a_unit_hidden_from_the_person_is_refused_and_the_link_kept(self):
        self.assertIsNone(Tank.all_objects.get(pk=self.unit.pk).system_id)
        self.assertEqual(DetachedLink.objects.filter(entity_id=str(self.unit.pk)).count(), 1)
        with sealing.as_viewer(self.student):          # in no team of X, no grant, no Oversee: X's tanks are hidden
            self.assertFalse(Tank.all_objects.filter(pk=self.unit.pk).exists())
            with self.assertRaisesMessage(ValidationError, 'It reaches records you may not see'):
                softdelete.restore(System.all_objects.get(pk=self.loop.pk), self.student)
        self.assertTrue(System.all_objects.get(pk=self.loop.pk).is_deleted)
        # the page Deleted records says so before it is asked, and names nothing
        Experiment.objects.filter(pk=self.experiment.pk).update(audience='private')
        self.client.force_login(self.boss)
        page = self.client.get(reverse('core:deleted_record', args=['systems', self.loop.pk]))
        self.assertEqual(page.context['stopped'], [softdelete.reaches_hidden()])
        self.assertNotContains(page, self.unit.code)
        self.assertEqual(DetachedLink.objects.filter(entity_id=str(self.unit.pk)).count(), 1)
        self.assertFalse(AuditLog.objects.filter(action='restore', entity_id=str(self.loop.pk)).exists())
        # X's lead sees the tank: the restore puts it back in the loop, and uses the kept link up
        with sealing.as_viewer(self.lead):
            notes = softdelete.restore(System.all_objects.get(pk=self.loop.pk), self.lead)
        self.assertEqual(notes, [])
        self.assertEqual(Tank.all_objects.get(pk=self.unit.pk).system_id, self.loop.pk)
        self.assertFalse(DetachedLink.objects.exists())
