"""The alarm worker's dead man counts an ingest that is not connected to its broker as it counts one whose heartbeat is
missing (XCK-4 of the cross-check of 2026-12-27): once it has lasted as long, and the critical alarms' own "Raise after"
on top, so a reconnect of seconds does not stop the asks."""
from unittest import mock

from django.utils import timezone

from sensors.models import IngestStatus
from sensors.tests import make_connection

from .. import engine
from ..models import SeverityPolicy
from .test_review_fixes import Case
from .test_worker import make


class DeadManTests(Case):
    def asked(self, cut, count=30, connections=1):
        """When the dead man was asked (seconds, a pass each 10 s) with connection n not connected while `cut(n, seconds)`."""
        rows = [make_connection(f'Broker {number}').pk for number in range(connections)]
        for pk in rows:
            IngestStatus.objects.create(connection_id=pk, heartbeat_at=timezone.now(), connected=True)
        asked = []
        made = make(count, deadman_url='https://dead-man.invalid/ping', deadman_every=30.0, deadman_timeout=5.0, sweep=10.0,
                    tick=10.0)

        def a_pass(**kwargs):
            for number, pk in enumerate(rows):
                IngestStatus.objects.filter(pk=pk).update(connected=not cut(number, made.clock() - 1000))
            return engine.Summary()
        made.run_pass = mock.Mock(side_effect=a_pass)
        made.ping = lambda url, timeout: asked.append(made.clock() - 1000)
        made.spawn = lambda target, args: target(*args)
        made.run()
        return asked

    def test_a_connection_that_stays_down_stops_the_asks_and_they_begin_again_when_it_is_back(self):
        with self.assertLogs('alarms.worker', 'WARNING') as logged:
            asked = self.asked(lambda _number, at: 20 <= at < 200)
        self.assertEqual(asked, [0, 30, 60, 90, 200, 230, 260, 290])          # 110 is 90 s after 20: not from 120 on
        self.assertIn('does not ask its dead man', logged.output[0])

    def test_reconnects_of_seconds_and_two_connections_in_turn_do_not(self):
        every = [0, 30, 60, 90, 120, 150, 180, 210, 240, 270]
        self.assertEqual(self.asked(lambda _number, at: at % 80 < 60 and at > 0), every)
        IngestStatus.objects.all().delete()
        from sensors.models import Connection
        Connection.objects.all().delete()
        self.assertEqual(self.asked(lambda number, at: (at // 80) % 2 == number, connections=2), every)

    def test_the_critical_alarms_raise_after_is_waited_too(self):
        SeverityPolicy.objects.filter(severity='critical').update(on_delay_seconds=10)
        with self.assertLogs('alarms.worker', 'WARNING'):
            self.assertEqual(self.asked(lambda _number, at: at >= 20, count=20), [0, 30, 60, 90, 120])
