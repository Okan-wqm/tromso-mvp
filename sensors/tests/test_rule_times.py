"""When an "above", "below" or rate rule with a time opens (audit of 2026-12-26, ALM-3 and MON-5): a channel's value is a
step function of its clean readings by device time, so "below 10 for 60 s" opens 60 s after the value went below, however
seldom the channel stores one. A pump is played second by second through what the ingest does (every value into the
channel's state, one stored when it moved by the deadband or its heartbeat came), a pass every five seconds."""
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.utils import timezone

from farm.models import System
from sensors import alarms, bindings
from sensors.models import AlarmEvent, AlarmRule, AlarmRuleWatch, Channel, ChannelState

from .test_alarms import AlarmCase

DEADBAND, HEARTBEAT = 10, 300


class Times(AlarmCase):
    def setUp(self):
        super().setUp()
        self.start = timezone.now().replace(microsecond=0) - timedelta(hours=12)
        Channel.objects.filter(pk=self.flow.pk).update(reduction='deadband', deadband=DEADBAND, heartbeat_s=HEARTBEAT)
        self.flow.refresh_from_db()

    def rule(self, for_s, kind='low', threshold=10, **fields):
        return AlarmRule.objects.create(kind=kind, severity='critical', channel=self.flow, threshold=threshold,
                                        for_s=for_s, **fields)

    def store(self, rows):
        with connection.cursor() as cursor:
            cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)',
                               [(self.flow.channel_no, self.at(second), value) for second, value in rows])

    def at(self, second):
        return self.start + timedelta(seconds=second)

    def live(self, second, value, received=None):
        ChannelState.objects.update_or_create(channel_no=self.flow.channel_no, defaults={
            'last_value': value, 'last_value_ts': self.at(second), 'last_good_at': self.at(received or second),
            'last_seen_at': self.at(received or second)})

    def opened(self):
        return AlarmEvent.objects.filter(closed_at__isnull=True).exists()

    def play(self, pump, until, first=0, step=5):
        """[(second, whether an event is open)] at each change, of a pump whose value at a second is `pump(second)`,
        read every second from `first` on and judged every `step` seconds."""
        changes, last = [], None                    # last: (second, value) stored
        for second in range(first, until + 1):
            value = pump(second)
            if last is None or abs(value - last[1]) >= DEADBAND or second - last[0] >= HEARTBEAT:
                last = (second, value)
                self.store([last])
            if second >= 0 and second % step == 0:
                self.live(second, value)
                alarms.evaluate(self.at(second))
                if self.opened() != (changes[-1][1] if changes else False):
                    changes.append((second, self.opened()))
        return changes


class ForATimeTests(Times):
    def test_a_pump_that_stops_is_said_once_the_time_has_passed(self):
        for for_s in (60, 120, 300, 360, 600):
            with self.subTest(for_s=for_s):
                AlarmRule.objects.filter(channel=self.flow).update(is_active=False)      # its event closes at 0
                self.start += timedelta(hours=1)
                self.rule(for_s)
                self.assertEqual(self.play(lambda second: 50 if second < 100 else 0, 100 + for_s + 20, first=-300),
                                 [(100 + for_s, True)])

    def test_a_reading_stored_a_second_before_changes_nothing(self):
        self.rule(60)
        self.assertEqual(self.play(lambda second: 50 if second < 104 else 0, 200, first=-197), [(165, True)])

    def test_a_dip_shorter_than_the_time_is_never_said(self):
        self.rule(60)
        self.assertEqual(self.play(lambda second: 0 if 100 <= second < 120 else 50, 500, first=-300), [])

    def test_above_is_the_same_rule(self):
        self.rule(60, kind='high', threshold=60)
        self.assertEqual(self.play(lambda second: 50 if second < 100 else 90, 200, first=-300), [(160, True)])

    def test_a_gateway_that_sends_every_ten_minutes_is_judged_by_its_readings_own_times(self):
        """Its first batch after the pump stopped says it: ten minutes of 0 are longer than a minute."""
        self.rule(60)
        for batch, value in ((0, 50), (600, 0), (1200, 0)):
            self.store([(second, value) for second in range(batch - 540, batch + 1, 60)])
            self.live(batch, value)
            alarms.evaluate(self.at(batch + 1))
            self.assertEqual(self.opened(), batch > 0, batch)

    def test_readings_a_minute_and_a_half_late_are_judged_as_they_come(self):
        self.rule(60)
        seen = {}
        for second in range(0, 601, 30):                        # measured at `second`, here 90 s later
            value = 50 if second < 300 else 0
            self.store([(second, value)])
            self.live(second, value, received=second + 90)
            alarms.evaluate(self.at(second + 90))
            seen[second + 90] = self.opened()
        self.assertEqual(min(at for at, opened in seen.items() if opened), 390)      # its first 0 is 90 s old then

    def test_a_late_reading_that_is_not_past_stops_the_time_and_one_that_is_past_counts_from_its_own(self):
        self.rule(60)
        self.store([(-200, 0), (40, 50)])                       # 50 came late: the water was not low at 40 s
        self.live(70, 0)
        alarms.evaluate(self.at(70))
        self.assertFalse(self.opened())
        self.store([(45, 0)])
        self.live(105, 0)
        alarms.evaluate(self.at(105))
        self.assertTrue(self.opened())

    def test_a_reading_stamped_ahead_of_the_pass_neither_raises_nor_blocks(self):
        self.rule(60)
        self.store([(-200, 0), (0, 0), (50, 80)])               # 80 is stamped 50 s ahead of the pass
        self.live(0, 0)
        alarms.evaluate(self.at(0))
        self.assertTrue(self.opened())


class RateTests(Times):
    def test_a_move_across_an_outage_is_no_rate(self):
        """100, then twenty hours of silence, then 50: no one knows how fast it moved."""
        self.rule(60, kind='rate', threshold=20)
        self.store([(-72000, 100), (0, 50)])
        self.live(0, 50)
        alarms.evaluate(self.at(0))
        self.assertFalse(self.opened())

    def test_a_move_from_a_value_still_fresh_then_is_one(self):
        """The value then was stored a heartbeat before: a steady channel stores no more often."""
        self.rule(60, kind='rate', threshold=20)
        self.store([(-HEARTBEAT, 100), (0, 50)])
        self.live(0, 50)
        alarms.evaluate(self.at(0))
        self.assertTrue(self.opened())

    def test_the_furthest_value_of_a_fall_is_its_lowest_and_of_a_rise_its_highest(self):
        """MON-11: 80, 40, 10 kept 40 as the furthest. It is the value furthest from the one the move began at, and the
        water coming back does not lose it."""
        for values, furthest in (((80, 40, 10, 45), 10), ((10, 50, 90, 60), 90)):
            with self.subTest(values=values):
                AlarmEvent.objects.all().delete()
                AlarmRule.objects.filter(channel=self.flow).update(is_active=False)
                self.start += timedelta(hours=1)
                self.rule(60, kind='rate', threshold=20)
                for second, value in zip((0, 60, 70, 80), values):
                    self.store([(second, value)])
                    self.live(second, value)
                    alarms.evaluate(self.at(second))
                self.assertEqual(AlarmEvent.objects.get().peak, furthest)


class UnstoredCrossingTests(Times):
    """A crossing smaller than the deadband is not stored until the heartbeat (up to a day later by a channel's own
    setting): the passes, which see every value, remember it (AlarmRuleWatch)."""

    def test_a_fall_inside_the_deadband_is_said_once_the_time_has_passed(self):
        """14 to 8 at 104 s: 6 is under the deadband of 10, so 8 is stored at 300 s only."""
        self.rule(60)
        self.assertEqual(self.play(lambda second: 14 if second < 104 else 8, 200, first=0), [(165, True)])

    def test_a_channel_that_stores_once_a_day_waits_no_day(self):
        Channel.objects.filter(pk=self.flow.pk).update(heartbeat_s=86400)
        self.rule(60)
        self.store([(-3600, 14)])
        for second in range(0, 121, 5):
            self.live(second, 14 if second < 30 else 8)
            alarms.evaluate(self.at(second))
            self.assertEqual(self.opened(), second >= 90, second)

    def test_a_value_that_keeps_coming_back_is_never_said(self):
        """8 with ten seconds back at 12 every minute was never low for a minute, though every stored reading says 8."""
        self.rule(60)
        self.assertEqual(self.play(lambda second: 14 if second < 20 else 12 if second % 60 >= 50 else 8, 900), [])

    def test_a_worker_that_was_stopped_goes_on_from_what_it_saw(self):
        self.rule(60)
        self.store([(0, 14)])
        for second, value in ((0, 14), (10, 8), (500, 8)):
            self.live(second, value)
            alarms.evaluate(self.at(second))
        self.assertTrue(self.opened())

    def test_an_edited_threshold_starts_the_time_again(self):
        rule = self.rule(60)
        self.store([(0, 14)])
        for second, value, open_ in ((0, 14, False), (10, 8, False), (60, 8, False)):
            self.live(second, value)
            alarms.evaluate(self.at(second))
            self.assertEqual(self.opened(), open_, second)
        AlarmRule.objects.filter(pk=rule.pk).update(threshold=5)
        self.live(65, 4)
        alarms.evaluate(self.at(65))
        self.live(75, 4)
        alarms.evaluate(self.at(75))
        self.assertFalse(self.opened())                      # below 5 for ten seconds, though below 10 since 10 s

    def test_the_watch_is_written_only_when_the_value_crosses(self):
        self.rule(60)
        self.store([(-100, 14)])
        with mock.patch.object(alarms, '_write', wraps=alarms._write) as write:
            for second in range(0, 100, 5):
                self.live(second, 14 if second < 50 else 8)
                alarms.evaluate(self.at(second))
        self.assertEqual(write.call_count, 2)                # first seen inside, then past
        watch = AlarmRuleWatch.objects.get()
        self.assertEqual((watch.clear_at, watch.past_since), (self.at(0), self.at(50)))

    def test_a_channel_moved_to_another_place_starts_there(self):
        self.rule(60)
        self.store([(0, 8)])
        self.live(0, 8)
        alarms.evaluate(self.at(0))
        hall = System.objects.create(name='RAS 2', code='R2', site=self.site, production_department=self.hall)
        bindings.move(self.user, self.flow, self.at(30), system=hall)
        for second, open_ in ((40, False), (80, False), (100, True)):
            self.live(second, 8)
            alarms.evaluate(self.at(second))
            self.assertEqual(self.opened(), open_, second)


class ClearingTests(Times):
    """An event closes once its rule has been over for its severity's "Clear after" (audit of 2026-12-26, section D)."""

    def go(self, second, value, delay=30):
        self.live(second, value)
        alarms.evaluate(self.at(second), off_delay=lambda severity: {'critical': timedelta(seconds=delay)}[severity])
        return self.opened()

    def test_a_value_on_its_threshold_is_one_alarm_that_ends_after_the_delay(self):
        self.rule(0, threshold=50)
        for second in range(0, 200, 5):
            self.assertTrue(self.go(second, 49.9 if second % 10 == 0 else 50.1), second)
        self.assertEqual(AlarmEvent.objects.count(), 1)
        self.assertTrue(self.go(220, 60))                            # over since 195 s
        self.assertFalse(self.go(225, 60))
        self.assertEqual(AlarmEvent.objects.get().closed_at, self.at(225))

    def test_it_opens_at_once_and_closes_at_once_when_the_rule_says_no_delay(self):
        self.rule(0, threshold=50)
        self.assertTrue(self.go(0, 40, delay=0))
        self.assertFalse(self.go(5, 60, delay=0))
        self.assertTrue(self.go(10, 40, delay=0))

    def test_a_device_switched_off_waits_for_nothing(self):
        self.rule(0, threshold=50)
        self.assertTrue(self.go(0, 40))
        type(self.device).objects.filter(pk=self.device.pk).update(is_active=False)
        self.assertFalse(self.go(5, 40))

    def test_a_clock_set_back_begins_the_wait_again(self):
        self.rule(0, threshold=50)
        self.go(0, 40)
        self.assertTrue(self.go(3600, 60))                           # an hour fast: over since then
        self.assertTrue(self.go(5, 60))
        self.assertFalse(self.go(35, 60))
