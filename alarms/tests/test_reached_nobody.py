"""A critical alarm that reaches nobody is said, every one of them, to somebody (audit of 2026-12-26: ALM-2, ALM-5,
ALM-11 and HR-V1): an alarm of the alarm system of its own per critical nobody was told of, and per critical whose
notifications cannot be delivered; to everybody the rules name when they name those on shift and nobody is; never
snoozed; a person since deactivated was not told; and when even that reaches nobody, the pages' notice, the health check
and the dead man."""
from datetime import date, datetime, time, timedelta, timezone as tz
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import override_settings

from core.testing import database_now
from farm.tests.helpers import may_record, point_of, stock_fish
from farm.tests.test_stock import make_unit

from .. import outbox, read, routing, services, sources, watch
from ..health import OWN_HEALTH
from ..models import (Alarm, AlarmWorkerStatus, DeliveryAttempt, Notification, OutboxEntry,
                      WorkerState)
from . import AlarmsCase
from .doubles import RecordingTransport

FAILING = {'push': 'alarms.tests.doubles.FailingTransport'}


class NobodyCase(AlarmsCase):
    reaches_nobody = 'its worlds reach nobody on purpose'

    def setUp(self):
        super().setUp()
        self.t2 = make_unit('T-02', self.hall, system=self.ras)
        stock_fish(self.keeper, self.t2, 1000, '50', 10, species=self.salmon)
        self.now -= timedelta(hours=12)                       # some of them go on for hours
        self.sample(7, hours=2, point=point_of(self.t2))

    def at(self, minutes=0, seconds=0):
        return self.now + timedelta(minutes=minutes, seconds=seconds)

    def second_critical(self):
        return self.sample(5.4, hours=0.5, point=point_of(self.t2))

    def said(self, parameter=routing.UNREACHED):
        return [alarm for alarm in Alarm.objects.filter(source='system', parameter=parameter).order_by('opened_at', 'id')
                if read.is_open(alarm)]

    def nobody_on_shift(self):
        patch = mock.patch('hr.read.on_shift', return_value=set())
        patch.start()
        self.addCleanup(patch.stop)


class EveryOneIsSaidTests(NobodyCase):
    """The rules tell the operators of Oslo's alarms only; those of the alarm system reach them too (cross review F8)."""

    def setUp(self):
        super().setUp()
        self.rule(site=self.oslo)

    def test_a_second_critical_nobody_hears_of_is_said_though_the_first_ones_alarm_is_open_or_acknowledged(self):
        may_record(self.manager, 'change_alarm')
        for acknowledged in (False, True):
            with self.subTest(acknowledged=acknowledged):
                self.sample(5.5)
                self.loop()
                self.loop(seconds=10)
                first = self.said()
                self.assertEqual(len(first), 1)
                told = len(RecordingTransport.sent)
                self.assertGreaterEqual(told, 1)
                if acknowledged:
                    services.acknowledge(first[0], self.manager, at=self.at(seconds=11))
                self.second_critical()
                self.loop(seconds=20)
                self.loop(seconds=30)
                self.assertEqual(len(self.said()), 2)
                self.assertEqual({row.alarm for row in RecordingTransport.sent[told:]}, {self.said()[1]})
                # both recover for the next case
                self.now += timedelta(hours=2)
                for unit in (self.t1, self.t2):
                    self.sample(7, hours=0.5, point=point_of(unit))
                self.loop()
                self.loop(minutes=2)
                self.loop(minutes=3)
                self.assertEqual(self.said(), [])
                self.now += timedelta(hours=2)
                RecordingTransport.sent.clear()

    def test_it_ends_when_somebody_was_told_or_has_seen_the_alarm_and_names_nothing_of_it(self):
        self.sample(5.5)
        self.second_critical()
        self.loop()
        self.assertEqual(len(self.said()), 2)
        for alarm in self.said():
            self.assertNotIn('T-0', alarm.summary)
            self.assertIsNone(alarm.unit_id)
        may_record(self.manager, 'change_alarm')
        services.acknowledge(Alarm.objects.get(source='water_limit', severity='critical', unit=self.t1), self.manager,
                             at=self.at(seconds=5))
        self.loop(seconds=10)
        self.loop(minutes=1)
        self.assertEqual(len(self.said()), 1)                     # T-01's was seen; T-02's still reached nobody
        self.rule()
        self.loop(minutes=2)
        self.loop(minutes=3)
        self.assertEqual(self.said(), [])
        self.assertEqual({alarm.clearance.cause for alarm in Alarm.objects.filter(parameter=routing.UNREACHED)},
                         {'restored'})

    def test_the_one_alarm_for_the_whole_farm_from_before_ends_once_each_has_its_own(self):
        self.sample(5.5)
        (old,) = services.raise_many([(f'system:{routing.UNREACHED}', {
            'at': self.at(-10), 'severity': 'critical', 'summary': 'One or more critical alarms reached nobody',
            'source': 'system', 'parameter': routing.UNREACHED, 'farm_wide': True})]).values()
        self.loop()
        self.assertIn(old, self.said())                           # its off-delay
        self.assertEqual(len(self.said()), 2)
        self.loop(minutes=1)
        self.assertNotIn(old, self.said())
        self.assertEqual(len(self.said()), 1)

    def test_it_is_never_snoozed(self):
        """ALM-5: that alarms reach nobody, that no rule or no channel is there, is the alarm system's own health."""
        may_record(self.manager, 'add_alarmshelve')
        for parameter in routing.TO_OVERSEERS:
            with self.subTest(parameter=parameter):
                self.assertIn(parameter, OWN_HEALTH)
                alarm = services.open_alarm(source='system', farm_wide=True, parameter=parameter, severity='critical',
                                            at=self.now, summary=parameter)
                with self.assertRaises(ValidationError):
                    services.shelve(alarm, self.manager, 30, 'busy', at=self.at(1))


class DeactivatedTests(NobodyCase):
    def test_a_person_deactivated_since_was_not_told(self):
        """ALM-11: the notification of someone who left counts as no one's, and leaves the queue unsent, said why."""
        self.rule(user=self.operator)
        self.rule(user=self.manager, site=self.oslo)
        self.sample(5.5)
        with override_settings(ALARM_TRANSPORTS=FAILING):
            self.loop()
        self.assertEqual(self.said(), [])
        get_user_model().objects.filter(pk=self.operator.pk).update(is_active=False)
        self.loop(seconds=10)
        self.loop(seconds=20)
        self.assertEqual(len(self.said()), 1)
        waiting = Notification.objects.get(alarm=self.critical())
        self.assertFalse(OutboxEntry.objects.filter(notification=waiting).exists())
        self.assertIn('no longer active', DeliveryAttempt.objects.filter(notification=waiting).latest('pk').detail)
        self.assertNotIn(self.operator, [row.recipient for row in RecordingTransport.sent])
        self.assertEqual(read.status(waiting), 'failed')


@override_settings(ALARM_TRANSPORTS=FAILING)
class UndeliverableTests(NobodyCase):
    def test_each_critical_that_cannot_be_delivered_is_said_and_none_about_itself(self):
        self.rule()
        self.sample(5.5)
        for minute in range(8):
            self.loop(minutes=minute)
        first = self.said(sources.UNDELIVERABLE)
        self.assertEqual(len(first), 1)
        self.second_critical()
        for minute in range(8, 40):
            self.loop(minutes=minute)
        self.assertEqual(len(self.said(sources.UNDELIVERABLE)), 2)        # its own notifications fail too: never a third
        self.assertIn(first[0], self.said(sources.UNDELIVERABLE))


class NobodyOnShiftTests(NobodyCase):
    """HR-V1: a farm whose only rule names those on shift, and nobody is."""

    def test_everybody_the_rules_name_is_told_that_a_critical_reached_nobody(self):
        self.rule(on_shift_only=True)
        self.nobody_on_shift()
        self.sample(5.5)
        self.loop()
        self.loop(seconds=10)
        self.assertFalse(Notification.objects.filter(alarm=self.critical()).exists())       # as the rule says
        self.assertEqual([(row.recipient, row.alarm.parameter) for row in RecordingTransport.sent],
                         [(self.operator, routing.UNREACHED)])

    def test_with_somebody_on_shift_only_they_are_told(self):
        self.rule(on_shift_only=True)
        self.rule(on_shift_only=True, user=self.manager)
        alarm = services.open_alarm(source='system', farm_wide=True, parameter=routing.UNREACHED, severity='critical',
                                    at=self.now, summary='A critical alarm reached nobody')
        with mock.patch('hr.read.on_shift', return_value={self.manager.pk}):
            self.assertEqual([user for user, _rule in routing.recipients(alarm, 0, self.now)], [self.manager])

    def test_the_nights_the_clocks_change_with_a_real_plan(self):
        """A night shift planned the evening before, 22:00 to 06:00 Oslo time, over both changes of 2027: the person on it
        is told of a critical all night, the alarm system's word goes out before and after it."""
        from hr.models import Shift, ShiftAssignment
        from hr.tests.helpers_people import employee, place
        self.rule(on_shift_only=True, user=self.operator, min_severity='critical')
        night = Shift.objects.create(name='Night', code='NIGHT', starts_at=time(22), ends_at=time(6))
        person = employee('E-900', '', '', user=self.operator)
        place(person, self.hall)
        oslo = ZoneInfo('Europe/Oslo')
        critical = services.open_alarm(source='water_limit', site=self.bergen, point=self.mid1, parameter='ph',
                                       severity='critical', at=self.now, summary='T-01 pH 5.5')
        own = services.open_alarm(source='system', farm_wide=True, parameter=routing.UNREACHED, severity='critical',
                                  at=self.now, summary='A critical alarm reached nobody')
        for eve, hours in ((date(2027, 3, 27), 7), (date(2027, 10, 30), 9)):      # 22:00 to 06:00 is 7 h, and 9 h
            ShiftAssignment.objects.create(employee=person, day=eve, shift=night)
            begins = datetime.combine(eve, time(22), oslo).astimezone(tz.utc)
            for minutes in range(-60, 60 * hours + 61, 30):
                at = begins + timedelta(minutes=minutes)
                with self.subTest(at=at.astimezone(oslo).isoformat()):
                    on = 0 <= minutes < 60 * hours
                    self.assertEqual([user for user, _rule in routing.recipients(critical, 0, at)],
                                     [self.operator] if on else [])
                    self.assertEqual([user for user, _rule in routing.recipients(own, 0, at)], [self.operator])


class EvenThatReachesNobodyTests(NobodyCase):
    def test_the_health_check_says_that_nobody_can_be_told(self):
        """No active rule and nobody with Oversee: the alarms saying so told nobody. After the escalation time the worker's
        row says it, which the pages' notice, the health check and the dead man read."""
        self.sample(5.5)
        self.loop()
        self.loop(seconds=10)
        self.assertEqual(outbox.send_due(self.at(4)).undeliverable, 0)
        found = outbox.send_due(self.at(6))
        self.assertEqual(found.undeliverable, len(self.said()) + len(self.said(routing.NO_RULES)))
        self.assertGreaterEqual(found.undeliverable, 2)
        self.assertEqual(found.undeliverable_since, self.now)
        with override_settings(ALARM_TRANSPORTS={}):             # no channel at all: its standing alarm says so alone
            self.assertEqual(outbox.send_due(self.at(6)).undeliverable, 0)
        self.rule()
        self.loop(minutes=7)
        self.assertEqual(outbox.send_due(self.at(8)).undeliverable, 0)

    def test_the_workers_row_is_what_the_watch_says(self):
        now = database_now()                                         # the clock the watch reads the row by
        AlarmWorkerStatus.objects.create(name='alarms', state=WorkerState.RUNNING, started_at=now, heartbeat_at=now,
                                         last_pass_at=now,
                                         last_ok_pass_at=now, last_send_at=now, stale_after_seconds=60,
                                         undeliverable=1, undeliverable_since=now - timedelta(minutes=6))
        self.assertEqual(watch.state().reason, watch.UNDELIVERABLE)
