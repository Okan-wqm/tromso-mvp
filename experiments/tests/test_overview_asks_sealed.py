"""What Production › Overview says waits for somebody (config/attention.py) and a confidential trial: an overdue plan of its fish,
a course nobody has confirmed and a withdrawal that waits for a temperature are rows for its team; for anyone else the page is the one it would be without the trial."""
import re
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from farm import withdrawal_gate
from farm.models import HandlingPlanItem, MedicineWithdrawal, Treatment

from ..models import Member
from . import world
from .test_batch_survival_sealed import page


class SealedAsksTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def rows(self, user):
        """The kinds of the rows, and the heading's chips, in both looks."""
        found = []
        for look in ('classic', 'next'):
            html = page(self, user, 'production_home', look)
            found.append((re.findall(r'data-attention="(plans|last-day|temperature)"', html) if look == 'classic' else
                          [kind for kind in ('temperature', 'last-day', 'plans') if f'"kind": "{kind}"' in html],
                          'overdue plan' in html, 'last day to confirm' in html, 'No temperature today' in html, 'XQZ' in html))
        self.assertEqual(found[0], found[1])
        return found[0]

    def test_a_trials_plan_and_course_are_rows_for_its_team_alone(self):
        before = self.rows(self.outsider)
        with withdrawal_gate.opened('test fixture: a course of the trial planned ahead'):
            Treatment.all_objects.filter(pk=self.treatment.pk).update(created_at=timezone.now() - timedelta(days=9))
            MedicineWithdrawal.objects.create(medicine=self.medicine, degree_days=500)
        HandlingPlanItem.all_objects.create(kind='transport', date=self.today - timedelta(days=2), unit=self.sealed_tanks[0],
                                            batch=self.sealed_batch, planned_count=5)
        self.assertEqual(self.rows(self.outsider), before)
        self.assertEqual(self.rows(self.member), (['temperature', 'last-day', 'plans'], True, True, True, True))
