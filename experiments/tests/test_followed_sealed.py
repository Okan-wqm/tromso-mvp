"""The alarm list that asks for itself again (alarms.views.alarm_list_part) is sealed as its page is: a hidden trial's alarm
is on no row, in no count and in no word for a screen reader of who may not see the trial."""
import re
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from alarms import read
from alarms.models import Alarm
from alarms.tests.test_followed import address
from core import sealing

from . import world


class FollowedSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        cls.before = Alarm.objects.count()
        world.build_sealed(cls)

    def test_the_part_says_a_hidden_alarm_to_who_sees_the_trial_only(self):
        for look in ('classic', 'next'):
            for state in ('open', 'all'):
                for user, seen in ((self.lead, True), (self.researcher, False)):
                    with self.subTest(look=look, state=state, user=user.username):
                        self.client.force_login(user)
                        page = self.client.get(reverse('alarms:alarm_list'), {'ui': look, 'state': state})
                        html = self.client.get(address(page, 'alarms:alarm_list_part')).content.decode()
                        self.assertEqual('XQZ' in html, seen)
                        self.assertEqual(bool(re.search(rf'data-key="{self.alarm.pk}"|"key": "{self.alarm.pk}"', html)), seen)

    def test_a_count_made_for_one_who_sees_the_trial_is_not_taken_for_another(self):
        with mock.patch('alarms.read.SETTLED', 0):              # every alarm there is lies in the count that travels
            with sealing.as_viewer(self.lead):
                listed = read.Listed('all')
                self.assertEqual(listed.count(), Alarm.objects.count())
            with sealing.as_viewer(self.researcher):
                self.assertEqual(read.Listed('all', listed.counted).count(), self.before)
