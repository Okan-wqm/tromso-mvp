"""Whether a course was given as planned (farm.health.read.last_days_open; the owner's suggestions, A8) and a confidential trial's
treatment: whoever may not read it is not told that one waits, in the list nor in the count; its team is."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from core import sealing
from farm import withdrawal_gate
from farm.health import read
from farm.models import Treatment

from ..models import Member
from . import world
from .test_batch_survival_sealed import page


class SealedLastDayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        with withdrawal_gate.opened('test fixture: a course of the trial planned ahead'):
            Treatment.all_objects.filter(pk=cls.treatment.pk).update(created_at=timezone.now() - timedelta(days=9))

    def test_the_trials_course_is_asked_about_among_its_team_alone(self):
        for user, waits in ((self.outsider, []), (self.member, [self.treatment.pk])):
            with self.subTest(user=user.get_username()):
                with sealing.as_viewer(user):
                    self.assertEqual([treatment.pk for treatment in read.last_days_open()], waits)
                for look in ('classic', 'next'):
                    listed = page(self, user, 'farm:treatments', look, show='last-day')
                    self.assertEqual('XQZ treatment' in listed, bool(waits))
                    self.assertEqual('Given as planned?' in listed, bool(waits))
