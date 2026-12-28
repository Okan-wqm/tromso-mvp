"""Two samples taken at one point in the same minute (UI-V1 of the audit of 26.12.2026): the worst of the minute counts,
whichever was entered last, as the judge has it for a worked-out value (farm/water/judge.py). Before, the read kept the
one entered last: 4.3 mg/L typed first and 8.6 after it made the tank OK, on every page and with no alarm; the same two
typed the other way round were critical (alarms/tests/test_same_minute.py asks the alarms)."""
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..water import read, services
from ..water.evaluate import Status
from .helpers import point_of
from .test_water import WaterTestCase

D = Decimal
LOW, HIGH = '4.3', '8.6'
O2 = 'oxygen_mg_l'


class SameMinuteTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(O2, critical_low='6', warning_low='7')

    def at(self, moment, value, point=None, source='manual', **more):
        return services.record(self.user, point=point or self.mid1, measured_at=moment, source=source, notes='',
                               values={O2: D(value), 'temperature_c': D('8.0'), **more})

    def latest(self, point=None, now=None):
        point = point or self.mid1
        return read.latest([point], now=now or self.now)[point.pk]

    def test_the_worst_of_the_minute_counts_whichever_was_entered_last(self):
        for days, (first, second) in enumerate(((LOW, HIGH), (HIGH, LOW)), 1):
            now = self.now - timedelta(days=5 - days)
            for value in (first, second):
                self.at(now - timedelta(hours=1), value)
            with self.subTest(entered=(first, second)):
                water = self.latest(now=now)
                reading = water.readings[O2]
                self.assertEqual((reading.value, reading.status, reading.judged), (D(second), 'critical', 'critical'))
                self.assertEqual((water.status, water.point_status), ('critical', 'critical'))

    def test_what_decided_it_and_what_ends_it_are_said(self):
        self.at(self.ago(hours=1), LOW)
        self.at(self.ago(hours=1), HIGH, source='lab')
        reading = self.latest().readings[O2]
        self.assertEqual((reading.worse.value, reading.own_judged), (D(LOW), 'ok'))
        self.assertIn('T-01 › Middle reads 4.30: of one minute the worst counts, until the wrong one is voided or a later '
                      'sample comes.', reading.note)

    def test_the_wrong_one_voided_or_a_later_sample_ends_it(self):
        wrong = self.at(self.ago(hours=2), LOW)
        self.at(self.ago(hours=2), HIGH)
        services.void(self.user, wrong, 'typed 4.3 for 8.4')
        self.assertEqual(self.latest().status, 'ok')
        self.at(self.ago(hours=2), LOW)
        self.assertEqual(self.latest().status, 'critical')
        self.at(self.ago(hours=2) + timedelta(minutes=1), HIGH)
        reading = self.latest().readings[O2]
        self.assertEqual((reading.status, reading.note.count('of one minute')), ('ok', 0))

    def test_seconds_apart_in_one_minute_is_one_minute(self):
        minute = self.ago(hours=1).replace(second=0)
        self.at(minute + timedelta(seconds=5), LOW)
        self.at(minute + timedelta(seconds=50), HIGH)
        self.assertEqual(self.latest().status, 'critical')

    def test_an_old_critical_of_the_minute_is_never_forgotten_either(self):
        # Both stale: the unit stays "critical, no recent data", as it is where the critical one was entered last.
        for value in (LOW, HIGH):
            self.at(self.ago(days=3), value)
        water = self.latest()
        reading = water.readings[O2]
        self.assertEqual((reading.status, reading.judged, reading.old_alert), (Status.STALE, 'critical', 'critical'))
        self.assertEqual((water.status, water.point_status), ('critical', 'critical'))

    def test_a_sample_without_the_parameter_in_the_same_minute_hides_nothing(self):
        self.at(self.ago(hours=1), LOW)
        services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual', notes='',
                        values={'ph': D('7.0')})
        self.assertEqual(self.latest().readings[O2].status, 'critical')

    def test_three_in_one_minute(self):
        for value in (LOW, HIGH, '8.4'):
            self.at(self.ago(hours=1), value)
        self.assertEqual(self.latest().readings[O2].worse.value, D(LOW))

    def test_a_loops_minute_counts_for_the_units_it_stands_in_for(self):
        for value in (LOW, HIGH):
            self.at(self.ago(hours=1), value, point=self.loop)
        water = self.unit_water()
        self.assertEqual((water.status, water.readings[O2].worse.value), ('critical', D(LOW)))

    def test_the_units_own_last_minute_holds_behind_its_systems_value(self):
        # The unit's own newest minute, stale, had a critical in it; the loop's OK value stands in: measure the unit.
        for value in (LOW, HIGH):
            self.at(self.ago(days=2), value)
        self.at(self.ago(hours=1), HIGH, point=self.loop)
        reading = self.unit_water().readings[O2]
        self.assertEqual((reading.status, reading.last_own.value), ('critical', D(LOW)))

    def test_no_query_more_unless_a_minute_is_shared(self):
        points = [self.mid1, point_of(self.t2), self.loop]

        def asked():
            with CaptureQueriesContext(connection) as queries:
                read.latest(points, now=self.now)
            return [query['sql'] for query in queries if 'water_measurements' in query['sql']]
        for point in points:
            self.at(self.ago(hours=2), HIGH, point=point)
            self.at(self.ago(hours=1), HIGH, point=point)
        before = len(asked())
        for point in points:
            self.at(self.ago(hours=1), LOW, point=point)
        self.assertEqual(len(asked()), before + 1)
