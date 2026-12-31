"""A hidden trial's probe to calibrate (sensors.read.calibrations_due) is said to who may see the trial only: on no list, in no
count, and no sign that a channel has a calibration day."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.tests.helpers import role
from sensors import read
from sensors.models import Calibration, Channel

from . import world


class CalibrationSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        Channel.objects.filter(pk=cls.sealed_channel.pk).update(calibrate_every_days=30)
        Calibration.objects.create(channel=cls.sealed_channel, valid_from=timezone.now() - timedelta(days=31))
        keeps = role('Keeps the probes', 'view_channel', 'change_channel')
        for person in (cls.lead, cls.researcher):
            person.groups.add(keeps)

    def test_who_may_not_see_the_trial_sees_no_sign_of_it(self):
        for user, seen in ((self.lead, True), (self.researcher, False)):
            self.client.force_login(user)
            with sealing.as_viewer(user):
                self.assertEqual([found.channel.pk for found in read.calibrations_due()], [self.sealed_channel.pk] if seen else [])
            for look in ('classic', 'next'):
                with self.subTest(user=user.username, look=look):
                    home = self.client.get(reverse('sensors:home'), {'ui': look}).content.decode()
                    self.assertEqual('Probes to calibrate' in home, seen)
                    overview = self.client.get(reverse('production_home'), {'ui': look}).content.decode()
                    self.assertEqual('1 probe to calibrate' in overview, seen)
                    listed = self.client.get(reverse('sensors:channel_list'), {'ui': look}).content.decode()
                    self.assertEqual(('XQZ' in listed, 'To calibrate' in listed, 'Calibration was due' in listed), (seen,) * 3)
                    due = self.client.get(reverse('sensors:channel_list'), {'ui': look, 'calibration': 'due'}).content.decode()
                    self.assertEqual('XQZ' in due, seen)
