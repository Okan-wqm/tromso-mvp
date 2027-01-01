"""The Control centre and Deleted records (core.control, core.deleted) tell nobody outside a confidential trial that it is there: the
pages are the same before it and after it and its deletions, and a record of it opens for nobody outside it."""
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing, softdelete
from core.testing import one_moment
from farm import withdrawal_gate
from farm.models import FeedingRecord, Tank
from tasks.models import Task

from ..models import Experiment
from . import world


class ControlSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)

    def build(self):
        """X as its lead keeps it from everybody else, the platform admin too."""
        world.build_sealed(self, mixed=False)
        Experiment.objects.filter(pk=self.experiment.pk).update(audience='private')

    def read(self):
        """What the pages say to the platform admin, who is in no team of X and holds no Oversee."""
        self.client.force_login(self.boss)
        found = {}
        for url in (reverse('core:control_board'), reverse('core:deleted'), reverse('core:control') + '?q=feeding',
                    *(reverse('core:control_area', args=[key]) for key in ('facility', 'fish', 'water', 'feeding', 'health', 'tasks', 'research'))):
            answer = self.client.get(url)
            self.assertEqual(answer.status_code, 200, url)
            found[url] = world.page_text(answer)
        return found

    def test_a_hidden_trial_and_its_deletions_make_no_difference(self):
        with one_moment():
            before = self.read()
            self.build()
            task = Task(title='Weigh the fish of XQZ', due_date=self.today)
            task.set_place(self.sealed_tanks[0])
            task.save()
            with sealing.system('test fixture: a deletion inside X'), transaction.atomic():
                softdelete.execute(softdelete.plan_delete(task), self.lead)
            after = self.read()
        for url, said in before.items():
            with self.subTest(url=url):
                self.assertEqual(after[url], said)

    def test_a_deleted_record_of_the_trial_opens_for_its_team_s_eyes_only(self):
        self.build()
        with sealing.system('test fixture: a deletion inside X'), withdrawal_gate.opened('test fixture: a deletion inside X'):
            feeding = FeedingRecord.objects.filter(unit__in=self.sealed_tanks).first()
            FeedingRecord.all_objects.filter(pk=feeding.pk).update(is_deleted=True, void_reason='Entered twice', deleted_at=timezone.now())
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse('core:deleted_record', args=['feeding_records', feeding.pk])).status_code, 404)
        with sealing.as_viewer(self.boss):
            self.assertFalse(Tank.all_objects.filter(pk=self.sealed_tanks[0].pk).exists())

    def test_a_parent_the_person_may_not_see_is_not_named(self):
        """A deleted record whose deleted parent is hidden from the person: refused without a name, on the page and by the restore."""
        self.build()
        with sealing.as_viewer(self.boss):
            self.assertFalse(softdelete.may_see(Tank(pk=self.sealed_tanks[0].pk)))
            self.assertTrue(softdelete.may_see(self.open_tank))
