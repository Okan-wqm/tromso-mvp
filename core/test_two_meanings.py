"""One English word, two things (docs/i18n.md): the pages, read in Norwegian and Turkish, say the one that is meant. The
condition of an alarm, a sensor or a person at work is no county (UI-C5, HR-C7); a job's title is no heading and a day off
no leave (HR-C7). Read on the pages themselves, both looks, so it holds whichever of the label, its context or the
catalog is at fault. The words of a choice and of the activity log: core/tests_log_words.py."""
import json
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from alarms import services as alarm_services
from alarms.models import Alarm, RecipientRule
from farm.models import Site
from hr.models import Posting

from .pagesays import says, strings
from .test_world import MOMENT, sensors_world, world
from .testing import FrozenClock

CONDITION = {'nb': 'Status', 'tr': 'Durum'}
COUNTY = {'nb': 'Fylke', 'tr': 'Eyalet / il'}
JOB_TITLE = {'nb': 'Stilling', 'tr': 'Unvan'}
HEADING = {'nb': 'Tittel', 'tr': 'Başlık'}
DAY_OFF = {'nb': 'Fri', 'tr': 'Boş gün'}
ON_LEAVE = {'nb': 'Permisjon', 'tr': 'İzinli'}          # what the day off said, beside "İzinde" for a real leave


class TwoMeaningsTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        sensors_world(cls.admin)

    def setUp(self):
        self.client.force_login(self.admin)

    def words(self, address, language, look):
        """Every run of text the page says, its islands' payloads read too."""
        self.client.cookies['django_language'] = language
        page = self.client.get(address, {'ui': look}, follow=True)
        self.assertEqual(page.status_code, 200, address)
        html = page.content.decode()
        found = {value for kind, value in says(html) if kind == 'text'}
        for payload in re.findall(r'<script id="island-[\w-]+" type="application/json">(.*?)</script>', html, re.S):
            found |= set(strings(json.loads(payload), keys=False))
        return found

    def each(self, addresses, meant, never):
        for address in addresses:
            for language in ('nb', 'tr'):
                for look in ('classic', 'next'):
                    with self.subTest(address=address, language=language, look=look):
                        words = self.words(address, language, look)
                        self.assertEqual((meant[language] in words, never[language] in words), (True, False),
                                         f'meant {meant[language]!r}, never {never[language]!r}')

    def test_a_condition_is_never_called_a_county(self):
        alarm = Alarm.objects.latest('opened_at')
        RecipientRule.objects.create(level=0, user=self.admin)
        alarm_services.worker_running('alarms', started_at=MOMENT, heartbeat_at=MOMENT, stale_after_seconds=90)
        self.each([reverse('alarms:alarm_list'), reverse('alarms:alarm_detail', args=[alarm.pk]),
                   reverse('alarms:recipientrule_list'), reverse('sensors:connection_list'), reverse('sensors:device_list'), reverse('sensors:channel_list'),
                   reverse('sensors:credential_list'), reverse('sensors:alarmrule_list'), reverse('sensors:live'),
                   reverse('hr:today')], CONDITION, COUNTY)

    def test_the_state_of_an_address_is_the_county(self):
        site = Site.objects.first()
        Site.objects.filter(pk=site.pk).update(state='Troms')
        for address in (reverse('farm:site_edit', args=[site.pk]), reverse('farm:site_detail', args=[site.pk])):
            for language in ('nb', 'tr'):
                with self.subTest(address=address, language=language):
                    self.assertIn(COUNTY[language], self.words(address, language, 'classic'))

    def test_a_job_title_is_not_a_heading(self):
        person = Posting.objects.get(title='Test coordinator').employee
        self.each([reverse('hr:employee_list'), reverse('hr:employee_detail', args=[person.pk]),
                   reverse('hr:employee_edit', args=[person.pk])], JOB_TITLE, HEADING)

    def test_a_day_off_is_not_a_leave(self):
        self.each([reverse('hr:overview'), reverse('hr:shiftassignment_list')], DAY_OFF, ON_LEAVE)
