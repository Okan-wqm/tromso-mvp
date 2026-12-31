"""What a water limit would change now (farm/water/effect.py; the owner's suggestions, A10) and a confidential trial: its tanks and
their water are counted for its readers alone; whoever may not read them is told what they would be told without the trial."""
from decimal import Decimal

from django.test import TestCase

from core import sealing
from farm.models import WaterLimit
from farm.water import effect

from ..models import Member
from . import world


class SealedEffectTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)

    def said(self, user):
        limit = WaterLimit(species=self.open_batch.species, parameter='temperature_c', water_type='any', critical_high=Decimal('1'))
        with sealing.as_viewer(user):
            return effect.of(limit).said()

    def test_the_trials_tanks_are_counted_for_its_readers_alone(self):
        before = self.said(self.outsider)
        self.assertIn('by the water as it is now', before)
        world.build_sealed(self, mixed=False)
        Member.objects.create(experiment=self.experiment, user=self.member)
        self.assertEqual(self.said(self.outsider), before)
        self.assertNotEqual(self.said(self.member), before)
