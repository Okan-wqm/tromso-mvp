"""A plan for more than its unit is expected to hold (farm/harvest/enough.py) is judged by the plans its writer may read: the
question never tells an outsider that a sealed trial has planned the same fish, and the entry with the words a
member of the trial went on past is left out of everyone else's log."""
from datetime import timedelta

from django.urls import reverse

from core import sealing
from core.models import AuditLog
from farm.models import HandlingPlanItem
from farm.stock import read as stock_read
from farm.stock.dates import local_today
from farm.tests.helpers import logged

from ..models import ReplicateUnit
from .test_write_paths_sealed import PastCellWorld


class PlansOfASealedTrialTests(PastCellWorld):
    def setUp(self):
        super().setUp()
        self.today = local_today(self.open_tank)
        ReplicateUnit.objects.create(replicate=self.replicates[1], unit=self.open_tank,
                                     from_on=self.today + timedelta(days=4), until_on=self.today + timedelta(days=9))
        self.fish = stock_read.share_on(self.open_tank.pk, self.open_batch.pk, self.today).count
        self.assertGreater(self.fish, 1)

    def sent(self, user, **fields):
        self.client.force_login(user)
        return self.client.post(reverse('farm:handlingplanitem_create'), {
            'kind': 'harvest', 'date': (self.today + timedelta(days=1)).isoformat(), 'time': '',
            'unit': str(self.open_tank.pk), 'batch': str(self.open_batch.pk), 'facility': str(self.facility.pk),
            'planned_count': str(self.fish), 'planned_kg': '', 'transport': '', 'vessel': '', 'cancelled_reason': '',
            'notes': f'by {user.username}', **fields})

    def trials_plan(self):
        return HandlingPlanItem.objects.create(kind='harvest', date=self.today + timedelta(days=5), unit=self.open_tank,
                                               batch=self.open_batch, facility=self.facility, planned_count=self.fish)

    def test_the_trials_plan_makes_no_difference_to_an_outsider_and_a_member_is_asked(self):
        self.trials_plan()
        self.assertEqual(self.sent(self.writer).status_code, 302)
        HandlingPlanItem.objects.filter(notes='by writer').delete()
        asked = self.sent(self.member)
        self.assertEqual(list(asked.context['form'].errors), ['expected_ack'])

    def test_the_words_a_member_went_on_past_tell_an_outsider_nothing_of_the_trials_plan(self):
        self.trials_plan()
        box = self.sent(self.member).context['form'].fields['expected_ack'].widget.fingerprint
        self.assertEqual(self.sent(self.member, expected_ack=box).status_code, 302)
        plan = HandlingPlanItem.objects.get(notes='by member')
        entry = AuditLog.objects.get(entity_id=str(plan.pk), severity='critical')
        words = 'Planned for more than expected in the unit'
        with sealing.as_viewer(self.member):
            self.assertIn(f'is expected to have 0 fish of {self.open_batch.code}', logged(entry, words))
        with sealing.as_viewer(self.writer):              # the plan is anybody's to read, the entry with those words is not
            self.assertFalse(AuditLog.objects.filter(entity_id=str(plan.pk)).exists())
            self.assertEqual(logged(entry, words), 'The plan is for more than its unit is expected to hold on the day.')
