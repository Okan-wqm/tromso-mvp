"""The units that wait for their lice count this week (farm/health/lice_due.py; the owner's suggestions, C8) and a confidential trial on
the site: whoever may not read the trial's counts is not told that its unit waits, nor by which day, since the team may have counted
it; its readers are."""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from django.test import TestCase

from core import sealing
from core.testing import FrozenClock
from farm.health import lice_due
from farm.models import LiceCount, Site, Species

from ..models import Member
from . import world
from .test_batch_survival_sealed import page


def next_wednesday():
    """Noon of the Wednesday to come: the trial of the world began five days ago and its fish came four days ago, so on a Friday, a
    Saturday or a Sunday they came this week and wait for no count of it. Ahead of the database's clock, never behind it."""
    today = datetime.now(timezone.utc).date()
    return datetime.combine(today + timedelta(days=(2 - today.weekday()) % 7 or 7), time(12), tzinfo=timezone.utc)


class SealedWaitingTests(FrozenClock, TestCase):
    NOW = next_wednesday()

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        Site.objects.filter(pk=cls.site.pk).update(type=Site.Type.SEA_CAGE, latitude=Decimal('60.1'), longitude=Decimal('5.2'))
        cls.site.refresh_from_db()
        Species.objects.filter(pk=cls.salmon.pk).update(official_code='SAL')
        LiceCount.objects.filter(unit=cls.open_tank).update(date=cls.today - timedelta(days=cls.today.weekday() + 1))  # due Sunday
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        cls.overseer = world.person('overseer', *rights, 'experiments.oversee_experiment')

    def this_week(self, user):
        with sealing.as_viewer(user):
            return [(each.site.pk, each.lines, [(row.unit.code, row.counted, row.by) for row in each.rows])
                    for each in lice_due.this_week([self.site])]

    def test_the_trials_unit_is_named_to_its_readers_alone(self):
        before = self.this_week(self.outsider)
        self.assertEqual([code for code, *_rest in before[0][2]], ['T-01'])
        world.build_sealed(self, mixed=False)
        Member.objects.create(experiment=self.experiment, user=self.member)
        LiceCount.all_objects.filter(pk=self.lice.pk).update(date=self.today - timedelta(days=self.today.weekday() + 2))
        self.assertEqual(self.this_week(self.outsider), before)
        for reader in (self.member, self.overseer):
            with self.subTest(reader=reader.get_username()):
                self.assertEqual({code for code, *_rest in self.this_week(reader)[0][2]},
                                 {'T-01', *(tank.code for tank in self.sealed_tanks[:2])})           # the third holds no fish
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                told, whole = (page(self, user, 'farm:lice_counts', look).split('Waiting for this week')[1]
                               for user in (self.outsider, self.member))
                self.assertNotIn(self.sealed_tanks[0].code, told)
                self.assertIn(self.sealed_tanks[0].code, whole)
