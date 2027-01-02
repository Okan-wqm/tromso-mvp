"""Whether the ingest works, said by one reader (sensors.read.ingest_state) wherever it is asked: the overview's tile and
Sensors > Connections, in both looks (the alarm worker's dead man: alarms/tests/test_ingest_dead_man.py). XCK-4 of the
cross-check of 2026-12-27: the ingest wrote that its broker connection was down, no page read it, and with a fresh
heartbeat every page said "Alive"."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.dates import company_zone
from core.island_props import props_of
from sensors import read
from sensors.models import Connection, IngestStatus

from . import SensorsCase, make_connection


class IngestCase(SensorsCase):
    def setUp(self):
        self.now = timezone.now()
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))

    def beat(self, connection=None, seconds=3, **fields):
        IngestStatus.objects.update_or_create(connection_id=(connection or self.connection).pk, defaults={
            'heartbeat_at': self.now - timedelta(seconds=seconds), 'connected': True, 'version': '0.7.1', **fields})


class ReasonTests(IngestCase):
    def reason(self):
        return read.ingest_state(self.now).reason

    def test_each_way_it_does_not_work_has_its_own_reason_and_one_only(self):
        self.assertEqual(self.reason(), read.NEVER)
        self.beat()
        self.assertEqual(self.reason(), '')
        self.beat(connected=False)
        self.assertEqual(self.reason(), read.CUT)
        self.beat(seconds=89)
        self.assertEqual(self.reason(), '')
        for connected in (True, False):                       # an old heartbeat's `connected` says nothing of now
            self.beat(seconds=91, connected=connected)
            self.assertEqual(self.reason(), read.DOWN)
        self.beat(seconds=-3600)                              # stamped by a clock set back since: no sign of life (ALM-4)
        self.assertEqual(self.reason(), read.DOWN)

    def test_the_worst_of_the_active_connections_decides_and_an_inactive_one_does_not_count(self):
        other = make_connection('Quay broker')
        self.beat()
        self.assertEqual(self.reason(), read.DOWN)            # one never heard beside one that is
        self.beat(other, connected=False)
        found = read.ingest_state(self.now)
        self.assertEqual((found.reason, found.of(self.connection.pk), found.of(other.pk)), (read.CUT, '', read.CUT))
        self.beat(seconds=300)
        self.assertEqual(self.reason(), read.DOWN)
        self.beat()
        Connection.objects.filter(pk=other.pk).update(is_active=False)
        self.assertEqual(self.reason(), '')
        Connection.objects.update(is_active=False)
        self.assertEqual(self.reason(), read.NO_CONNECTION)


class PagesTests(IngestCase):
    def tile(self):
        old = self.client.get(reverse('sensors:home'), {'ui': 'classic'})
        (classic,) = [tile for tile in old.context['state_tiles'] if tile['key'] == 'ingest']
        new = self.client.get(reverse('sensors:home'), {'ui': 'next'}).content.decode()
        (tile,) = [tile for tile in props_of(new, 'sensors-home')['state']['tiles'] if tile['key'] == 'ingest']
        self.assertEqual(str(classic['text']), tile['figure'])
        self.assertContains(old, tile['figure'])
        return tile['figure'], tile['status']

    def states(self):
        """{connection: the words of its State} on the list, the same in both looks."""
        new = self.client.get(reverse('sensors:connection_list'), {'ui': 'next'}).content.decode()
        found = {}
        for row in props_of(new, 'list-page')['table']['rows']:
            state = row['cells']['state']
            found[row['cells']['connection']['text']] = [
                *[chip['text'] for chip in [state['chip'], *state['chips']] if chip], *state['sub']]
        old = self.client.get(reverse('sensors:connection_list'), {'ui': 'classic'})
        for words in found.values():
            for word in words:
                self.assertContains(old, word)
        return found

    def test_the_tile_says_not_connected_to_the_broker_though_the_heartbeat_is_fresh(self):
        self.beat()
        self.assertEqual(self.tile(), ('Alive', None))
        self.beat(connected=False)
        self.assertEqual(self.tile(), ('Not connected to the message server', 'critical'))
        self.beat(seconds=300, connected=False)
        self.assertEqual(self.tile(), ('Down', 'critical'))

    def test_the_list_says_each_connections_state_its_heartbeat_its_version_and_the_queue(self):
        stored = self.now - timedelta(hours=2)
        names = ('Cut', 'Cut, nothing stored', 'Silent', 'Never', 'Off')
        cut, empty, silent, _never, off = (make_connection(name, is_active=name != 'Off') for name in names)
        self.beat(queue_depth=12)
        self.beat(cut, connected=False, queue_depth=12, last_commit_at=stored)
        self.beat(empty, connected=False, queue_depth=1)
        self.beat(silent, seconds=3600, queue_depth=12)
        self.beat(off, connected=False, queue_depth=12)

        def when(moment):
            return moment.astimezone(company_zone()).strftime('%d.%m.%Y %H:%M')
        beat = f'Last heard {when(self.now - timedelta(seconds=3))} · version 0.7.1'
        self.assertEqual(self.states(), {
            'Hall broker': ['Active', 'Connected', beat, 'Messages waiting in the sensor service: 12'],
            'Cut': ['Active', 'Not connected to the message server', f'Last message stored {when(stored)}', beat,
                    'Messages waiting in the sensor service: 12'],
            'Cut, nothing stored': ['Active', 'Not connected to the message server', 'No message stored yet', beat,
                                    'Messages waiting in the sensor service: 1'],
            # nothing of an old heartbeat's queue: it says nothing of now
            'Silent': ['Active', 'Not heard from', f'Last heard {when(self.now - timedelta(hours=1))} · version 0.7.1'],
            'Never': ['Active', 'Not heard yet'],
            'Off': ['Inactive']})
