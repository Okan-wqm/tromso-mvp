"""A device's Last message (sensors/heard.py) to who may not see a hidden trial one of its channels measures: the same, word
for word, as of a device that never had that channel."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.tests.helpers import role
from sensors import heard
from sensors.models import Channel, ChannelState, Device, DeviceListening, DeviceState, IngestStatus

from . import world


class HeardSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        cls.now = timezone.now()
        IngestStatus.objects.create(connection_id=cls.device.connection_id, heartbeat_at=cls.now, connected=True)
        rights = role('Sets devices up', 'view_device', 'change_device', 'view_reading', 'view_deadletter')
        for person in (cls.lead, cls.researcher):
            person.groups.add(rights)

    def heard(self, ago):
        """The device's last message, that long ago, held the hidden trial's channel (77.7) and no other."""
        at = self.now - ago
        DeviceState.objects.update_or_create(device_id=self.device.pk, defaults={'last_message_at': at})
        ChannelState.objects.update_or_create(channel_no=self.sealed_channel.channel_no, defaults={
            'last_seen_at': at, 'last_good_at': at, 'last_value': 77.7, 'last_value_ts': at, 'last_quality': 0,
            'anchor_ts': at, 'anchor_value': 77.7, 'anchor_quality': 0})

    def said(self, user):
        with sealing.as_viewer(user):
            found = heard.said(Device.objects.get(pk=self.device.pk), user, self.now)
            return {**found, 'rows': [(row['channel'].code, row['value'], row['state'], row['sub']) for row in found['rows']]}

    def test_the_page_names_it_to_who_may_see_the_trial_only(self):
        self.heard(timedelta(0))
        for user, seen in ((self.lead, True), (self.researcher, False)):
            self.client.force_login(user)
            for look in ('classic', 'next'):
                with self.subTest(user=user.username, look=look):
                    page = self.client.get(reverse('sensors:device_edit', args=[self.device.pk]), {'ui': look}).content.decode()
                    self.assertIn('Last message', page)
                    self.assertEqual(('XQZ' in page, '77.7' in page), (seen, seen))

    def test_it_reads_as_if_the_channel_had_never_been(self):
        for ago in (timedelta(0), timedelta(days=1)):              # sending, and silent
            self.heard(ago)
            with_it = self.said(self.researcher)
            self.assertNotEqual(self.said(self.lead)['rows'], with_it['rows'])
            Channel.all_objects.filter(pk=self.sealed_channel.pk).update(is_deleted=True)
            self.assertEqual(with_it, self.said(self.researcher))
            Channel.all_objects.filter(pk=self.sealed_channel.pk).update(is_deleted=False)

    def test_the_message_itself_is_for_who_sees_every_channel_of_the_device(self):
        """A message holds every channel's value at once: who may not see one of them, deleted here and still sent too, may
        not listen, is refused as anybody without the right, and finds no word of it on the page."""
        self.heard(timedelta(0))
        DeviceListening.objects.create(device_id=self.device.pk, until=self.now + timedelta(minutes=5),
                                       payload=b'{"XQZ": 77.7}', payload_len=13, received_at=self.now)
        part, listen = (reverse(f'sensors:{name}', args=[self.device.pk]) for name in ('device_listening_part', 'device_listen'))
        for deleted in (False, True):
            Channel.all_objects.filter(pk=self.sealed_channel.pk).update(is_deleted=deleted)
            for user, seen in ((self.lead, True), (self.researcher, False)):
                self.client.force_login(user)
                with self.subTest(user=user.username, deleted=deleted):
                    answer = self.client.get(part)
                    self.assertEqual((answer.status_code, '77.7' in answer.content.decode()), (200, True) if seen else (403, False))
                    self.assertEqual(self.client.post(listen).status_code, 302 if seen else 403)
                    for look in ('classic', 'next'):
                        page = self.client.get(reverse('sensors:device_edit', args=[self.device.pk]), {'ui': look})
                        self.assertEqual('listening' in page.content.decode(), seen)
