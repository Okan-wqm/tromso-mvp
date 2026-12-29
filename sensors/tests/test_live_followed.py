"""Live values ask for themselves again while somebody has the page open (sensors.views.live_part, core/followed.py; the
browser's half: frontend/test/followed.browser.test.ts): the same values in the look the page was drawn in, from when they
are, read from each channel's own state and never from the readings, however many years of them there are."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.html import parse_html
from django.urls import reverse
from django.utils import timezone

from alarms.tests.test_followed import address, followed, keys
from core.testing import reads
from farm.tests.helpers import role

from ..models import ChannelState
from .test_read import READER, ReadCase


class LiveFollowedTests(ReadCase):
    def setUp(self):
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Sensor reader', *READER))
        self.client.force_login(reader)

    def say(self, value, seconds):
        at = timezone.now() - timedelta(seconds=seconds)
        ChannelState.objects.update_or_create(channel_no=self.temp.channel_no, defaults={
            'last_value': value, 'last_value_ts': at, 'last_good_at': at})

    def test_an_answer_brings_the_value_now_and_from_when_it_is(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.say(9.5, 20)
                page = self.client.get(reverse('sensors:live'), {'ui': look})
                self.assertContains(page, 'The values as they were at ')
                url = address(page, 'sensors:live_part')
                self.assertIn(f'look={look}', url)
                self.say(17.3, 3 * 3600)
                answer = self.client.get(url, headers={'X-Poll': '1'})
                html = answer.content.decode()
                self.assertIn('17.3', html)
                self.assertNotIn('9.5', html)
                self.assertIn('Stale', html)
                self.assertRegex(html, r'data-as-of="\d\d:\d\d" data-key="as-of">The values as they were at \d\d\.\d\d\.\d{4} \d\d:\d\d')
                whole = page.content.decode()
                drawn = followed(parse_html(whole[whole.index('<main'):whole.index('</main>') + 7]))
                self.assertEqual([key for key in keys(parse_html(f'<div>{html}</div>')) if key != 'props'], keys(drawn))

    def test_an_answer_reads_the_channels_states_never_the_readings(self):
        self.say(9.5, 20)
        url = address(self.client.get(reverse('sensors:live')), 'sensors:live_part')
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO sensors_reading (channel_no, ts, value) SELECT %s, now() - n * interval '1 minute', "
                           '9.5 FROM generate_series(1, 5000) n', [self.temp.channel_no])
        self.client.get(url)
        with reads() as found:
            self.assertContains(self.client.get(url), '9.5')
        self.assertEqual(found.read('sensors_reading'), 0, found.described('sensors_reading'))
        self.assertLessEqual(found.read('sensors_channel_state'), 1)
