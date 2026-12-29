"""The places that wait for a water sample (farm/water/due.py; the owner's suggestions, C7) and a confidential trial: whoever may not
read the trial's water is not told that its tanks wait, since the team may have sampled them; its readers are."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm import withdrawal_gate
from farm.handling import check
from farm.models import WaterFreshness, WaterMeasurement
from farm.stock import services as stock_services
from farm.tests.helpers import ReadAnew, point_of
from farm.water import due, freshness

from ..models import Member, ReplicateUnit
from . import world


class SealedWaitingTests(ReadAnew, TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)

    def waits(self, user, now=None):
        with sealing.as_viewer(user):
            return [(place.owner.code, [(wait.parameter.code, wait.last) for wait in place.waits])
                    for place in due.waiting([self.site], now).places]

    def test_the_trials_tanks_are_named_to_its_readers_alone(self):
        before = self.waits(self.outsider)
        self.assertEqual([code for code, _waits in before], ['T-01'])
        world.build_sealed(self, mixed=False)
        Member.objects.create(experiment=self.experiment, user=self.member)
        self.assertEqual(self.waits(self.outsider), before)
        self.assertEqual({code for code, _waits in self.waits(self.member)}, {'T-01', 'XQZ-1', 'XQZ-2'})    # the third is empty
        for look in ('classic', 'next'):
            for user, named in ((self.outsider, False), (self.member, True)):
                with self.subTest(look=look, user=user.get_username()):
                    self.client.force_login(user)
                    page = world.page_text(self.client.get(f"{reverse('farm:water')}?view=waiting&ui={look}"))
                    self.assertIn('T-01', page)
                    self.assertEqual('XQZ-1' in page, named)

    def test_a_tank_with_a_sample_of_the_trials_days_is_left_out_until_they_no_longer_count(self):
        """The trial has left the tank and open fish came: a sample its team took 3 days ago is no "none" to anybody."""
        WaterFreshness.objects.filter(parameter='temperature_c').update(sample_days=7)
        freshness.forget()
        world.build_sealed(self, mixed=False)
        Member.objects.create(experiment=self.experiment, user=self.member)
        tank = self.sealed_tanks[2]
        with withdrawal_gate.opened('test fixture: a sample of the trial, straight in the database'):
            WaterMeasurement.objects.create(point=point_of(tank), measured_at=timezone.now() - timedelta(days=3), source='manual',
                                            temperature_c=Decimal('8'))
        ReplicateUnit.objects.filter(pk=self.placements[2].pk).update(until_on=self.today - timedelta(days=1))
        stock_services.record_transfer(
            self.boss, source=self.open_tank, batch=self.open_batch, day=self.today, legs=[(tank, 100)], reason='density',
            handling_ack=check.assess('transport', self.open_tank, self.today, self.open_batch).fingerprint)
        for user in (self.outsider, self.member):
            with self.subTest(user=user.get_username()):
                self.assertNotIn(tank.code, dict(self.waits(user)))
        # whether it was measured today (the overview asks it) is not said of a tank with the trial's fish either
        for user, told in ((self.outsider, {}), (self.member, {self.sealed_tanks[0].pk: False})):
            with self.subTest(user=user.get_username()), sealing.as_viewer(user):
                self.assertEqual(due.measured_today([self.sealed_tanks[0]], 'temperature_c').units, told)
        later = timezone.now() + timedelta(days=9)
        self.assertEqual(dict(self.waits(self.outsider, later))[tank.code], [('temperature_c', None), ('oxygen_mg_l', None)])
