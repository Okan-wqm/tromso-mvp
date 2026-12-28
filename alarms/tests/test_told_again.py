"""An alarm nobody acknowledged though its last level was told is told to that level again and again (audit of 2026-12-26,
section D; alarms/engine.py `_repeat`): every "Tell again after" of its severity, until somebody acknowledges it, it is
snoozed or it clears."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

from farm.tests.helpers import may_record

from .. import outbox, services
from ..models import DeliveryAttempt, Notification, OutboxEntry, SeverityPolicy
from . import AlarmsCase
from .doubles import RecordingTransport

PUSH = {'push': 'alarms.tests.doubles.RecordingTransport'}


@override_settings(ALARM_TRANSPORTS=PUSH)
class ToldAgainTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        self.now -= timedelta(hours=12)
        self.rule()
        may_record(self.manager, 'change_alarm', 'add_alarmshelve')
        self.second = get_user_model().objects.create_user('second', 'second@example.com')
        self.rule(level=1, user=self.second)
        self.sample(5.5, hours=0)
        self.loop()

    def told(self, kind='repeated'):
        return [(row.recipient.username, row.level, row.round, int((row.queued_at - self.now).total_seconds() // 60))
                for row in Notification.objects.filter(kind=kind, alarm__source='water_limit',
                                                       alarm__severity='critical').order_by('pk')]

    def test_the_last_level_is_told_again_every_interval_and_no_other_level(self):
        for minute in range(1, 52):
            self.loop(minutes=minute)
        self.assertEqual([row[1:] for row in self.told('alarm')], [(0, 0, 0), (1, 0, 5)])
        self.assertEqual(self.told(), [('second', 1, 1, 20), ('second', 1, 2, 35), ('second', 1, 3, 50)])
        self.client.force_login(self.second)                         # (told of it: may open it, ALM-8)
        self.assertIn('Critical, still open and not acknowledged (opened ', RecordingTransport.sent[-1].text)
        self.assertContains(self.client.get(reverse('alarms:alarm_detail', args=[self.critical().pk])), 'Told again; the alarm is still open',
                            count=3)

    def test_the_interval_is_the_farms(self):
        SeverityPolicy.objects.filter(severity='critical').update(repeat_minutes=60)
        for minute in (5, 20, 64, 65):
            self.loop(minutes=minute)
        self.assertEqual([row[2:] for row in self.told()], [(1, 65)])

    def test_an_acknowledgement_ends_it_and_a_word_still_waiting_is_not_sent(self):
        self.loop(minutes=5)
        with override_settings(ALARM_TRANSPORTS={'push': 'alarms.tests.doubles.FailingTransport'}):
            self.loop(minutes=20)
        services.acknowledge(self.critical(), self.manager, app='web', at=self.now + timedelta(minutes=21))
        sent = len(RecordingTransport.sent)
        for minute in (22, 40, 60):
            self.loop(minutes=minute)
        self.assertEqual(len(self.told()), 1)
        self.assertEqual(len(RecordingTransport.sent), sent)
        self.assertFalse(OutboxEntry.objects.exists())
        self.assertEqual(DeliveryAttempt.objects.order_by('-pk')[0].detail, outbox.STALE_WORD)

    def test_a_snooze_holds_it(self):
        self.loop(minutes=5)
        services.shelve(self.critical(), self.manager, 30, 'Working on it', at=self.now + timedelta(minutes=6))
        for minute in (20, 35):
            self.loop(minutes=minute)
        self.assertEqual(self.told(), [])
        for minute in (36, 50, 51):
            self.loop(minutes=minute)
        self.assertEqual(self.told(), [('second', 1, 1, 51)])        # told at 36 that it is still open after its snooze

    def test_nothing_piles_up_while_no_transport_is_connected(self):
        with override_settings(ALARM_TRANSPORTS={}):
            for minute in (5, 30, 60, 90):
                self.loop(minutes=minute)
        self.assertEqual((self.told(), OutboxEntry.objects.filter(
            notification__alarm=self.critical()).count()), ([], 1))
        for minute in (91, 92, 105, 106):                            # connected: sent at 91, again 15 min after that
            self.loop(minutes=minute)
        self.assertEqual(self.told(), [('second', 1, 1, 106)])

    def test_a_warning_is_told_again_only_when_the_farm_says_so(self):
        self.sample(6.4, hours=-1)                                   # a warning now: its critical clears
        for minute in (62, 64, 100, 200):
            self.loop(minutes=minute)
        warnings = Notification.objects.filter(alarm__severity='warning', kind='repeated')
        self.assertFalse(warnings.exists())
        SeverityPolicy.objects.filter(severity='warning').update(repeat_minutes=60)
        self.loop(minutes=201)
        self.assertTrue(warnings.exists())
