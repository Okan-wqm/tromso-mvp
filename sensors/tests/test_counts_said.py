"""What the ingest counts of a device and what is known of a dead letter is said on their pages, in both looks (XCK-11 of
the cross-check of 2026-12-27: stored and shown nowhere): the messages a device sent, taken, late, sent again and refused, on
Sensors > Devices; when a dead letter first came, and who resolved it when."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.dates import company_zone
from core.island_props import props_of
from sensors.models import DeadLetter, DeviceState

from . import SensorsCase, make_device


class CountsSaidTests(SensorsCase):
    def setUp(self):
        self.now = timezone.now()
        self.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x', first_name='Kari',
                                                              last_name='Nordmann')
        self.client.force_login(self.root)

    def lines(self, route, column, title, **query):
        """{the row's title: the lines under its `column`} in the new look; the classic page says each of them too."""
        new = self.client.get(reverse(route), {**query, 'ui': 'next'}).content.decode()
        found = {row['cells'][title]['text']: row['cells'][column]['sub'] for row in props_of(new, 'list-page')['table']['rows']}
        old = self.client.get(reverse(route), {**query, 'ui': 'classic'})
        for said in found.values():
            for line in said:
                self.assertContains(old, line)
        return found

    def test_a_devices_messages_are_counted_on_its_row(self):
        make_device(self.connection, self.format, self.site, code='PROBE-2')
        DeviceState.objects.create(device_id=self.device.pk, last_message_at=self.now, accepted_total=12345, late_total=6,
                                   dead_total=7, ignored_total=8)
        self.assertEqual(self.lines('sensors:device_list', 'state', 'device'), {
            'Probe PROBE-1': ['Messages taken: 12,345 (late: 6, sent again: 8)', 'Messages refused: 7'],
            'Probe PROBE-2': ['No message yet']})

    def test_a_dead_letter_says_when_it_first_came_and_who_resolved_it_when(self):
        first, last, resolved = (self.now - timedelta(days=days) for days in (3, 2, 1))
        for number, (topic, fields) in enumerate({
                'farm/open': {}, 'farm/resolved': {'resolved_at': resolved, 'resolved_by': self.root},
                'farm/by-nobody': {'resolved_at': resolved}}.items()):
            DeadLetter.objects.create(connection_id=self.connection.pk, topic=topic, reason='not_json', payload=b'x',
                                      payload_sha256=str(number) * 64, payload_len=1, first_at=first, last_at=last, **fields)

        def when(moment):
            return moment.astimezone(company_zone()).strftime('%d.%m.%Y %H:%M')
        came = f'First {when(first)}'
        self.assertEqual(self.lines('sensors:dead_letters', 'last', 'topic', show='all'), {
            'farm/open': [came], 'farm/resolved': [came, f'Resolved by Kari Nordmann, {when(resolved)}'],
            'farm/by-nobody': [came, f'Resolved {when(resolved)}']})       # its person's account is gone
