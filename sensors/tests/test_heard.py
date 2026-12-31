"""What a device was last heard to send and why it is silent (sensors/heard.py, "Last message" on its form): each reason alone
and in its order, each channel's part in the last message, and nothing for who may not read it."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from core.tests_formprops import props_of
from farm.tests.helpers import role
from sensors import heard, quality
from sensors.models import Channel, ChannelState, Connection, Credential, DeadLetter, Device, DeviceState, IngestStatus

from . import make_channel, make_device
from .test_pages import PagesCase, url
from .test_pages_next import MANIFEST

HASH = '$7$101$c2FsdA==$aGFzaA=='
MINUTE = timedelta(minutes=1)


class HeardCase(PagesCase):
    def setUp(self):
        super().setUp()
        self.keeper.groups.add(role('Reads', 'view_reading', 'view_deadletter'))
        self.now = timezone.now()
        self.credential = Credential.objects.create(username='gateway-1', password_hash=HASH)
        Device.objects.filter(pk=self.device.pk).update(expected_interval_s=60, credential=self.credential)
        Channel.objects.filter(pk=self.channel.pk).update(heartbeat_s=60)
        self.beat()

    def beat(self, seconds=3, **fields):
        IngestStatus.objects.update_or_create(connection_id=self.connection.pk, defaults={
            'heartbeat_at': self.now - timedelta(seconds=seconds), 'connected': True, **fields})

    def message(self, ago=timedelta(0), device=None):
        """The device's last message came `ago` before now."""
        DeviceState.objects.update_or_create(device_id=(device or self.device).pk, defaults={'last_message_at': self.now - ago})

    def carried(self, channel=None, ago=timedelta(0), value=13.0, bad=0):
        """The channel was last carried `ago` before now, with a good value or one of these bad bits."""
        at = self.now - ago
        ChannelState.objects.update_or_create(channel_no=(channel or self.channel).channel_no, defaults={
            'last_seen_at': at, 'anchor_ts': at, 'anchor_value': value, 'anchor_quality': bad,
            **({} if bad else {'last_good_at': at, 'last_value': value, 'last_value_ts': at, 'last_quality': 0})})

    def refused(self, reason='missing_value', ago=timedelta(0), device=None, **fields):
        at = self.now - ago
        return DeadLetter.objects.create(**{
            'connection_id': self.connection.pk, 'device_id': (device or self.device).pk, 'topic': self.device.topic,
            'reason': reason, 'payload': b'{"ZQX": 1}', 'payload_len': 10, 'first_at': at, 'last_at': at,
            'payload_sha256': f'{DeadLetter.objects.count():064x}', **fields})

    def said(self):
        return heard.said(Device.objects.get(pk=self.device.pk), self.keeper, self.now)

    def why(self):
        return self.said()['why']


class WhyTests(HeardCase):
    def test_what_stops_everything_is_said_alone_and_the_first_to_look_at_first(self):
        """Taken away one by one, from all of them at once: each time one sentence, of what is to be looked at next."""
        Device.objects.filter(pk=self.device.pk).update(is_active=False, credential=None)
        Connection.objects.filter(pk=self.connection.pk).update(is_active=False)
        self.beat(seconds=600)
        expected = []
        for undo, start in (
                (None, 'This device is switched off'),
                (lambda: Device.objects.filter(pk=self.device.pk).update(is_active=True), 'Its connection Hall broker is'),
                (lambda: Connection.objects.filter(pk=self.connection.pk).update(is_active=True), 'The ingest service does'),
                (lambda: self.beat(connected=False), 'The ingest is not connected to the broker of Hall broker')):
            if undo:
                undo()
            found = self.why()
            expected.append((len(found), found[0].startswith(start), found[0]))
        self.assertEqual([each[:2] for each in expected], [(1, True)] * 4, expected)
        IngestStatus.objects.all().delete()
        self.assertEqual([each[:23] for each in self.why()], ['The ingest service does'])
        self.beat()
        self.assertEqual([each[:20] for each in self.why()], ['It has no credential', 'Nothing has arrived '])

    def test_a_device_in_order_is_said_to_send_and_nothing_else(self):
        self.message()
        self.carried()
        found = self.said()
        self.assertEqual((found['status'], found['why']), (('ok', 'Sending'), []))
        self.message(3 * MINUTE)                                  # three intervals, the platform's own limit
        self.assertEqual((self.said()['status'], self.why()), (('ok', 'Sending'), []))

    def test_nothing_ever_arrived_and_nothing_arrived_since(self):
        found = self.said()
        self.assertEqual((found['status'], found['when'], found['counts']), (('nodata', 'No message yet'), '', []))
        (why,) = found['why']
        self.assertIn('Nothing has arrived on its topic yet: farm/hall/probe-1.', why)
        self.message(4 * MINUTE)
        found = self.said()
        self.assertEqual(found['status'], ('warning', 'Silent'))
        self.assertIn('4\xa0minutes ago', found['when'])
        (why,) = found['why']
        self.assertTrue(why.startswith('It sends every 60 seconds, and nothing has arrived since'), why)

    def test_without_a_channel_in_use_nothing_is_listened_to(self):
        for fields in ({'state': 'retired'}, {'is_deleted': True}):
            Channel.objects.filter(pk=self.channel.pk).update(**fields)
            (why,) = self.why()
            self.assertTrue(why.startswith('It has no channel in use'), why)

    def test_a_credential_the_broker_refuses(self):
        for fields, start in (({'is_enabled': False}, 'Its credential gateway-1 is switched off'),
                              ({'is_enabled': True, 'password_hash': ''}, 'Its credential gateway-1 is switched off')):
            Credential.objects.filter(pk=self.credential.pk).update(**fields)
            self.assertTrue(self.why()[0].startswith(start), self.why())
        Credential.objects.filter(pk=self.credential.pk).update(password_hash=HASH)
        self.assertEqual(len(self.why()), 1)

    def test_a_topic_whose_messages_are_taken_as_anothers(self):
        """The ingest's own rule (config.rs `route`): the fewest "+" first, then the first code; and only a device that is
        listened to is given any."""
        Device.objects.filter(pk=self.device.pk).update(topic='farm/+/t1')
        cases = (('EXACT', 'farm/a/t1', True), ('APART', 'farm/a/t2', False), ('A-ALIKE', '+/hall/t1', True),
                 ('Z-ALIKE', 'farm/hall/+', False))
        for code, topic, _taken in cases:
            make_channel(make_device(self.connection, self.format, self.site, code, topic=topic, credential=self.credential))
        make_device(self.connection, self.format, self.site, 'NO-CHANNEL', topic='farm/b/t1', credential=self.credential)
        off = make_device(self.connection, self.format, self.site, 'OFF', topic='farm/c/t1', credential=self.credential)
        make_channel(off)
        Device.objects.filter(pk=off.pk).update(is_active=False)
        self.assertEqual(heard.taken_first(Device.objects.get(pk=self.device.pk)),
                         sorted((code, topic) for code, topic, taken in cases if taken))
        self.assertIn('A message on the topic farm/a/t1 is taken as one of EXACT, not of this device.', self.why())

    def test_a_refused_message_and_its_reason(self):
        self.message()
        self.refused('missing_value')
        self.refused('bad_time', 2 * MINUTE)
        self.refused('not_json', 5 * MINUTE)                       # the messages since came: not of now
        self.refused('bad_value', resolved_at=self.now)            # a person dealt with it
        self.refused('oversize', device=make_device(self.connection, self.format, self.site, 'OTHER'))
        found = self.said()
        self.assertEqual([why.split(': ')[-1] for why in found['why']], ['The value is missing.', 'The time cannot be read.'])
        self.assertEqual(found['letters'], '/sensors/dead-letters/')
        self.message(10 * MINUTE)                                  # silent now, and its last message was refused too
        DeadLetter.objects.all().delete()
        self.refused('no_channel_match', 10 * MINUTE)
        self.assertEqual(self.why()[0][:20], 'It sends every 60 se')
        self.assertIn('No channel of the device matches.', self.why()[-1])

    def test_a_clock_far_off_is_said_in_the_alarms_own_words_and_once(self):
        self.message()
        self.carried()
        ChannelState.objects.update(last_value_ts=self.now - timedelta(hours=3))
        self.assertEqual(self.why(), ['Device clock is 180 min behind'])
        ChannelState.objects.all().delete()
        self.refused('too_old')
        (why,) = self.why()
        self.assertIn('Messages older than the late limit (60 days) are refused', why)


class ChannelTests(HeardCase):
    def rows(self):
        return {row['channel'].code: row for row in self.said()['rows']}

    def test_each_channels_part_in_the_last_message(self):
        self.message()
        made = {name: make_channel(self.device, 'temperature_c', name, value_path=f'/{name.lower()}', heartbeat_s=60)
                for name in ('BAD', 'EARLIER', 'NEVER', 'RETIRED')}
        self.carried(value=13.04)
        self.carried(made['BAD'], value=99.0, bad=quality.OUT_OF_RANGE)
        self.carried(made['EARLIER'], MINUTE, value=7.0)
        Channel.objects.filter(pk=made['RETIRED'].pk).update(state='retired')
        rows = self.rows()
        self.assertEqual({code: (*row['state'], row['value']) for code, row in rows.items()}, {
            'TEMPERATURE-C': ('ok', 'Fresh', '13.0'), 'BAD': ('warning', 'Read, not used', '99.0'),
            'EARLIER': ('neutral', 'Not in the last message', '7.0'), 'NEVER': ('nodata', 'No value yet', '—'),
            'RETIRED': ('neutral', 'Retired', '—')})
        self.assertEqual(rows['BAD']['sub'], ['Outside the channel’s range: kept as evidence, not used.'])
        self.assertEqual(rows['NEVER']['sub'], ['No message has held it. Looked for at /never.'])

    def test_an_old_message_is_never_shown_as_of_now(self):
        self.message(timedelta(hours=2))
        self.carried(ago=timedelta(hours=2))
        row = self.rows()['TEMPERATURE-C']
        self.assertEqual((row['state'], row['age']), (('stale', 'Stale'), '2\xa0hours ago'))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class PageTests(HeardCase):
    def pages(self, *rights):
        """{look: the device's form} for a person with the right to edit devices and `rights`."""
        person = get_user_model().objects.create_user(f'person{get_user_model().objects.count()}', None, 'x')
        person.groups.add(role(f'R{person.pk}', 'view_device', 'change_device', *rights))
        self.client.force_login(person)
        return {look: self.client.get(url('device', 'edit', self.device.pk), {'ui': look}).content.decode()
                for look in ('classic', 'next')}

    def setUp(self):
        super().setUp()
        self.message()
        self.carried(value=83.44)
        self.refused('missing_value')

    def panel(self, page):
        return next(each for each in props_of(page, 'record-form')['panels'] if each['key'] == 'heard')

    def test_both_looks_say_it(self):
        pages = self.pages('view_reading', 'view_deadletter')
        for said in (pages['classic'], str(self.panel(pages['next']))):
            for text in ('Last message', 'Sending', '83.4', '(°C)', 'The value is missing', 'Messages refused', 'As it was at',
                         '/sensors/dead-letters/'):
                self.assertIn(text, said)
        self.assertEqual([block['kind'] for block in self.panel(pages['next'])['blocks']],
                         ['status', 'help', 'help', 'notice', 'table', 'link', 'help'])

    def test_who_may_not_read_values_or_dead_letters_sees_neither(self):
        for page in self.pages().values():
            self.assertIn('A message was refused at', page)
            for text in ('83.4', 'The value is missing', '/sensors/dead-letters/'):
                self.assertNotIn(text, page)

    def test_no_message_no_secret_and_no_other_devices_message(self):
        other = make_device(self.connection, self.format, self.site, 'OTHER')
        self.refused('oversize', device=other)
        for page in self.pages('view_reading', 'view_deadletter').values():
            for text in ('ZQX', HASH, 'mqtt_ingest', 'The message is too large'):
                self.assertNotIn(text, page)

    def test_a_new_device_has_no_last_message(self):
        self.client.force_login(self.keeper)
        for look in ('classic', 'next'):
            self.assertNotIn('Last message', self.client.get(url('device', 'create'), {'ui': look}).content.decode())
