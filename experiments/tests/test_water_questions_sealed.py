"""A water value far from the last one at its point (farm/water/unusual.py; the owner's suggestions, A2) where the last one is a
confidential trial's: whoever may not read it is not asked by it, and the activity log tells them neither its value nor its time."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core import audit, sealing
from core.models import AuditLog
from farm import withdrawal_gate
from farm.models import WaterMeasurement
from farm.tests.helpers import ReadAnew, point_of
from farm.water import services

from ..models import Member, ReplicateUnit
from . import world

UNTOLD = 'is more than 5 from the last one: check the value, its unit and the point.'
TOLD = 'was 8.3. A change of more than 5 is asked about'


class SealedLastValueTests(ReadAnew, TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights, 'core.view_auditlog')
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS, 'core.view_auditlog')
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.tank = cls.sealed_tanks[2]
        with withdrawal_gate.opened('test fixture: a sample of the trial, straight in the database'):
            cls.last = WaterMeasurement.objects.create(point=point_of(cls.tank), measured_at=timezone.now() - timedelta(days=3),
                                                       source='manual', temperature_c=Decimal('8.3'))
        ReplicateUnit.objects.filter(pk=cls.placements[2].pk).update(until_on=cls.today - timedelta(days=1))    # the tank is open again

    def record(self, user, ack=''):
        with sealing.as_viewer(user):
            return services.record(user, point=point_of(self.tank), measured_at=timezone.now() - timedelta(minutes=5), source='manual',
                                   values={'temperature_c': Decimal('28.3')}, unusual_ack=ack)

    def test_the_trials_sample_is_told_to_its_readers_alone_in_the_question_and_in_the_log(self):
        unasked = self.record(self.outsider)            # the last one the outsider may read: none, so there is nothing to ask
        with sealing.as_viewer(self.outsider):
            services.void(self.outsider, unasked, 'the member records it')
        with self.assertRaises(ValidationError) as asked:
            self.record(self.member)
        self.assertIn(TOLD, asked.exception.message_dict['unusual_ack'][0])
        sample = self.record(self.member, asked.exception.unusual)
        for reader, said, other in ((self.outsider, UNTOLD, TOLD), (self.member, TOLD, UNTOLD)):
            with self.subTest(reader=reader.get_username()), sealing.as_viewer(reader):
                entry = AuditLog.objects.get(entity_type='water sample', action='create', entity_id=str(sample.pk))
                kept = entry.changes['Unusual figures confirmed'][1]
                words = audit.said(kept) if isinstance(kept, dict) else kept
                self.assertIn(said, words)
                self.assertNotIn(other, words)
