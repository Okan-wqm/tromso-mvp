"""The platform's clock ran an hour fast and was set back (audit of 2026-12-26, ALM-4): every wait the alarms had begun
was counted from a time still to come, so it lasted an hour more. An escalation came 65 minutes late, a failed message
was tried again after an hour, a dead worker read as well, and a snooze of ten minutes came into force an hour later.
Each is judged at the first pass after the clock is right again: what would be told goes at once, what would end waits
its whole time from then."""
from datetime import timedelta

from django.test import override_settings

from core.testing import database_now
from farm.tests.helpers import may_record

from .. import outbox, read, services, sources, watch
from ..models import (AlarmWorkerStatus, DeliveryAttempt, Escalation, Notification, NotificationKind,
                      SeverityPolicy, WorkerState)
from . import AlarmsCase

FAST = 60                              # minutes the clock ran ahead
FAILING = {'push': 'alarms.tests.doubles.FailingTransport'}


class SetBackTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        self.now -= timedelta(hours=12)

    def at(self, minutes=0, seconds=0):
        return self.now + timedelta(minutes=minutes, seconds=seconds)

    def test_an_alarm_told_by_the_fast_clock_escalates_at_once_and_one_level_only(self):
        self.rule()
        self.rule(level=1, user=self.manager)
        self.rule(level=2, user=self.keeper)
        self.sample(5.5)
        self.loop(minutes=FAST)
        self.assertFalse(Escalation.objects.exists())
        self.loop(seconds=5)
        self.assertEqual(list(Escalation.objects.values_list('level', flat=True)), [1])
        self.assertTrue(Notification.objects.filter(recipient=self.manager, level=1).exists())
        self.loop(minutes=4)
        self.assertEqual(Escalation.objects.count(), 1)               # from here the rule's five minutes hold again
        self.loop(minutes=6)
        self.assertEqual(Escalation.objects.count(), 2)

    @override_settings(ALARM_TRANSPORTS=FAILING)
    def test_a_message_that_failed_by_the_fast_clock_is_tried_at_once_and_then_after_its_wait(self):
        self.rule()
        self.sample(5.5)
        self.loop(minutes=FAST)
        attempts = DeliveryAttempt.objects.filter(notification__alarm=self.critical())
        self.assertEqual(attempts.count(), 1)
        outbox.send_due(self.at(seconds=5))
        self.assertEqual(attempts.count(), 2)
        for seconds in (6, 7, 20):
            outbox.send_due(self.at(seconds=seconds))
        self.assertEqual(attempts.count(), 2)                         # never one a round
        outbox.send_due(self.at(minutes=2))
        self.assertEqual(attempts.count(), 3)
        rules = outbox.alarm_rules.current()
        self.assertEqual(len(outbox.stuck(rules, self.at(minutes=2))), outbox.send_due(self.at(minutes=2)).undeliverable)

    def test_an_alarm_that_was_ending_waits_its_whole_off_delay_again_and_no_longer(self):
        self.sample(5.5)
        self.loop()
        self.sample(7.0, hours=0.5)
        self.loop(minutes=FAST)
        self.assertTrue(read.is_open(self.critical()))
        self.loop(seconds=10)
        self.assertTrue(read.is_open(self.critical()))                # never at once: its delay is not over
        self.loop(seconds=45)
        self.assertFalse(read.is_open(self.critical()))

    def test_a_warning_waiting_to_be_raised_is_raised(self):
        SeverityPolicy.objects.filter(severity='warning').update(on_delay_seconds=60)
        rules = outbox.alarm_rules.current()
        state = sources.AlarmSubjectState(key='x')
        sources.advance(state, True, False, self.at(FAST), 'warning', rules, self.at(FAST))
        self.assertFalse(sources.advance(state, True, False, self.at(FAST), 'warning', rules, self.at(FAST, 30)).raise_alarm)
        self.assertTrue(sources.advance(state, True, False, self.at(), 'warning', rules, self.at()).raise_alarm)

    def test_a_snooze_by_the_fast_clock_has_ended_is_said_once_and_never_begins_again(self):
        self.rule()
        self.sample(5.5)
        self.loop()
        alarm = self.critical()
        services.shelve(alarm, may_record(self.manager, 'add_alarmshelve'), 10, 'cleaning', at=self.at(FAST))
        self.assertIn(alarm.pk, read.snoozes([alarm.pk], self.at(FAST, 1)))
        for seconds in (5, 10):
            self.loop(seconds=seconds)
            self.assertEqual(read.snoozes([alarm.pk], self.at(seconds=seconds)), {})
        reminded = Notification.objects.filter(alarm=alarm, kind=NotificationKind.RESUMED)
        self.assertEqual([row.recipient for row in reminded], [self.operator])
        for minutes in (FAST + 1, FAST + 5, FAST + 11):               # the clock reaches the time it was stamped with
            self.assertEqual(read.snoozes([alarm.pk], self.at(minutes)), {})
            self.loop(minutes=minutes)
        self.assertEqual(reminded.count(), 1)


class WatchTests(AlarmsCase):
    def row(self, **minutes):
        now = database_now()                                         # the clock the watch reads the row by
        AlarmWorkerStatus.objects.update_or_create(name='alarms', defaults={
            'state': WorkerState.RUNNING, 'stale_after_seconds': 60,
            **{field: now + timedelta(minutes=minutes.get(field, 0))
               for field in ('started_at', 'heartbeat_at', 'last_pass_at', 'last_ok_pass_at', 'last_send_at')}})
        return watch.state().reason

    def test_a_worker_whose_last_sign_of_life_is_still_to_come_is_not_well(self):
        self.assertEqual(self.row(), '')
        self.assertEqual(self.row(last_pass_at=FAST, last_ok_pass_at=FAST, last_send_at=FAST, started_at=-5), watch.STALE)
        self.assertEqual(self.row(last_ok_pass_at=FAST, last_send_at=0, started_at=-5), watch.FAILING)
        self.assertEqual(self.row(last_send_at=FAST, started_at=-5), watch.SENDER)

    def test_one_started_by_the_fast_clock_that_goes_on_is_well(self):
        self.assertEqual(self.row(started_at=FAST), '')
