"""Who an alarm of a tank reaches before, inside and after a hidden trial's days in it: on the farm's days everyone the
recipient rules name, as if there were no trial; inside them the trial's own people. An alarm still open when those days
begin or end goes on to who keeps the tank now (alarms.sources.hand_over), and never says what was measured in the trial."""
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from alarms import engine, services
from alarms.models import Alarm, AlarmClearance, ClearCause, Notification, RecipientRule, Source
from core import sealing
from core.models import AuditLog
from core.testing import CLOCK
from farm import withdrawal_gate
from farm.models import WaterLimit, WaterMeasurement
from farm.models.site import zone_of
from farm.tests.helpers import point_of
from sensors.models import AlarmEvent, AlarmRule, Binding, ChannelState
from sensors.tests import make_channel

from ..models import Member
from . import world

LOW, LATER_LOW = 3.21, 3.43                          # what the probe measures inside the trial, and after it


def send(channel, value, at):
    """The probe's newest value, measured and received at `at`, as the ingest writes it."""
    ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults={
        'last_value': value, 'last_value_ts': at, 'last_good_at': at, 'last_seen_at': at})
    with connection.cursor() as cursor:
        cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)', [channel.channel_no, at, value])


@override_settings(ALARM_TRANSPORTS={'push': 'alarms.tests.doubles.RecordingTransport'})
class HandedOverTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_feed(cls)
        world.build_standing(cls)
        # the world's today on its site's clock, the one a cell's days are read on
        cls.midnight, cls.noon = (datetime.combine(cls.today, time(hour), zone_of(cls.site)).astimezone(UTC) for hour in (0, 12))
        WaterLimit.objects.create(species=cls.salmon, parameter='oxygen_mg_l', water_type='any', critical_low=Decimal(6))
        cls.oxygen = make_channel(cls.device, 'oxygen_mg_l', code='O2')
        Binding.objects.create(channel=cls.oxygen, role='primary', valid_from=cls.noon - timedelta(days=40),
                               point=point_of(cls.standing_tank))
        AlarmRule.objects.create(channel=cls.oxygen, kind='low', threshold=6, for_s=0, severity='critical')
        # staff keeps the tank and may not see the trial; the lead is on no rule
        RecipientRule.objects.create(site=cls.site, min_severity='warning', level=0, channel='push', user=cls.staff)

    def days(self, count):
        return self.today + timedelta(days=count)

    def run_at(self, at, times=1):
        """`times` passes, the first at `at`, ten minutes apart (past every on-delay)."""
        for turn in range(times):
            with mock.patch(CLOCK, return_value=at + timedelta(minutes=10 * turn)):
                self.assertEqual(engine.run_once(at + timedelta(minutes=10 * turn)).failed_steps, [])

    def open(self):
        """{source: (its text, who was told of it, whether staff sees it)} of T-07's open critical alarms (its warning waits
        for the critical)."""
        found = {}
        with sealing.as_viewer(self.staff):
            seen = set(Alarm.objects.values_list('pk', flat=True))
        for alarm in Alarm.objects.filter(clearance__isnull=True, severity='critical', summary__contains='T-07'):
            self.assertNotIn(alarm.source, found)
            told = set(Notification.objects.filter(alarm=alarm).values_list('recipient__username', flat=True))
            found[alarm.source] = alarm.summary, told, alarm.pk in seen
        return found

    def assertToldOf(self, name, seen, sources=(Source.SENSOR_RULE, Source.WATER_LIMIT)):
        found = self.open()
        self.assertLessEqual(set(sources), set(found))
        for key, (text, told, staff_sees) in found.items():
            with self.subTest(alarm=key, text=text):
                self.assertEqual((told, staff_sees), ({name}, seen))
        return [text for text, _told, _sees in found.values()]

    def kept(self):
        """All that is kept of T-07's open alarms, as text: every column of their rows (what they say in parts beside it,
        Alarm.words), what they say in each language, and the log's entries of them."""
        alarms = Alarm.objects.filter(clearance__isnull=True, summary__contains='T-07')
        entries = AuditLog.objects.filter(entity_type='alarm', entity_id__in=[str(alarm.pk) for alarm in alarms])
        self.assertTrue(all(alarm.words for alarm in alarms) and entries)
        said = []
        for language in ('en', 'nb', 'tr'):
            with translation.override(language):
                said += [alarm.said for alarm in alarms] + [str(entry.shown_changes()) for entry in entries]
        return ' '.join([*said, str(list(alarms.values())), str(list(entries.values('entity_label', 'changes')))])

    def test_on_the_farms_days_the_tanks_people_are_told_as_without_a_trial(self):
        for name, first, last in (('booked', 3, 30), ('over', -20, -5)):
            with self.subTest(trial=name):
                world.build_standing_trial(self, self.days(first), self.days(last))
        send(self.oxygen, LATER_LOW, self.noon - timedelta(minutes=1))
        self.run_at(self.noon, times=2)
        self.assertTrue(all('3.43' in text for text in self.assertToldOf(self.staff.username, seen=True)))
        self.assertRegex(self.kept(), '3,43.*3[.]43')

    def test_a_value_low_in_the_trial_and_since_reaches_the_tanks_people_once_it_is_over(self):
        world.build_standing_trial(self, self.days(-20), self.days(-1))
        yesterday = self.noon - timedelta(days=1)
        send(self.oxygen, LOW, yesterday - timedelta(minutes=1))
        self.run_at(yesterday, times=2)
        self.assertTrue(all('3.21' in text for text in self.assertToldOf(self.lead.username, seen=False)))
        before = set(Alarm.objects.filter(clearance__isnull=True, summary__contains='T-07').values_list('pk', flat=True))
        send(self.oxygen, LOW, self.midnight - timedelta(minutes=2))
        self.run_at(self.midnight + timedelta(minutes=1), times=2)
        for text in self.assertToldOf(self.staff.username, seen=True):
            self.assertNotIn('3.21', text)                                    # measured inside the trial
        self.assertNotRegex(self.kept(), '3[.,]21')
        for alarm in Alarm.objects.filter(pk__in=before):
            self.assertEqual(alarm.clearance.cause, ClearCause.HANDED_OVER)
        with sealing.as_viewer(self.staff):
            self.assertFalse(Alarm.objects.filter(pk__in=before).exists())
        self.assertEqual([event.peak for event in AlarmEvent.objects.filter(closed_at__isnull=True, channel_no=self.oxygen.channel_no)],
                         [None])
        self.client.force_login(self.staff)
        with mock.patch(CLOCK, return_value=self.midnight + timedelta(minutes=20)):
            for look in ('classic', 'next'):
                page = world.page_text(self.client.get(reverse('alarms:alarm_list'), {'ui': look}))
                self.assertIn('T-07', page)
                self.assertNotIn('3.21', page)
                for alarm in Alarm.objects.filter(clearance__isnull=True, summary__contains='T-07'):
                    page = self.client.get(reverse('alarms:alarm_detail', args=[alarm.pk]), {'ui': look})
                    self.assertEqual(page.status_code, 200)
                    self.assertNotIn('3.21', world.page_text(page))
        # Nothing is raised or told twice, and its own values are the tank's people's again.
        send(self.oxygen, LATER_LOW, self.midnight + timedelta(minutes=29))
        self.run_at(self.midnight + timedelta(minutes=30))
        self.assertToldOf(self.staff.username, seen=True)
        self.assertEqual(AlarmClearance.objects.filter(cause=ClearCause.HANDED_OVER).count(), len(before))
        self.assertEqual(AlarmEvent.objects.get(closed_at__isnull=True, channel_no=self.oxygen.channel_no).peak, LATER_LOW)
        for minutes in (40, 50, 60, 70):
            send(self.oxygen, 9.0, self.midnight + timedelta(minutes=minutes - 1))
            self.run_at(self.midnight + timedelta(minutes=minutes))
        self.assertEqual(self.open(), {})

    def test_a_probe_silent_since_the_trial_reaches_the_tanks_people_once_it_is_over(self):
        world.build_standing_trial(self, self.days(-20), self.days(-1))
        yesterday = self.noon - timedelta(days=1)
        send(self.oxygen, 9.0, yesterday - timedelta(hours=3))
        self.run_at(yesterday, times=2)
        self.assertToldOf(self.lead.username, seen=False, sources=(Source.SENSOR_RULE,))
        self.run_at(self.midnight + timedelta(hours=1), times=2)
        self.assertToldOf(self.staff.username, seen=True, sources=(Source.SENSOR_RULE,))

    def test_the_alarm_systems_word_of_missing_oxygen_says_no_moment_of_the_trial(self):
        """No probe: a unit with fish whose oxygen was last measured inside the trial, by hand, its alarm opened there or
        since."""
        world.build_standing_trial(self, self.days(-20), self.days(-1))
        Binding.objects.filter(channel=self.oxygen).update(valid_to=self.noon - timedelta(days=30))
        with withdrawal_gate.opened('test fixture: a sample written straight in the database'):
            WaterMeasurement.objects.create(point=point_of(self.standing_tank), measured_at=self.noon - timedelta(days=3),
                                            source='manual', oxygen_mg_l=Decimal('9'))
        for in_the_trial in (True, False):
            with self.subTest(opened_in_the_trial=in_the_trial), transaction.atomic():
                if in_the_trial:
                    self.run_at(self.noon - timedelta(days=1), times=2)
                    [text] = self.assertToldOf(self.lead.username, seen=False, sources=(Source.SYSTEM,))
                    self.assertIn('old', text)
                self.run_at(self.noon, times=2)
                [text] = self.assertToldOf(self.staff.username, seen=True, sources=(Source.SYSTEM,))
                self.assertIn('no recent data', text)
                self.assertNotIn('old', text)
                self.assertNotIn("'age'", self.kept())                      # nor among the parts it is made of
                transaction.set_rollback(True)

    def test_an_alarm_of_the_trials_last_minutes_says_no_value_of_it(self):
        world.build_standing_trial(self, self.days(-20), self.days(-1))
        send(self.oxygen, LOW, self.midnight - timedelta(minutes=2))
        self.run_at(self.midnight + timedelta(minutes=1), times=2)
        for text in self.assertToldOf(self.staff.username, seen=True):
            self.assertNotIn('3.21', text)
        self.assertNotRegex(self.kept(), '3[.,]21')

    def test_an_answer_or_a_snooze_of_the_days_before_holds_back_nobody_who_keeps_the_tank_now(self):
        """Acknowledged or snoozed by those who kept the tank until midnight, the alarm is new to those who keep it since."""
        answers = {'acknowledged': lambda alarm, person, at: services.acknowledge(alarm, person, at=at),
                   'snoozed': lambda alarm, person, at: services.shelve(alarm, self.boss, 120, 'XQZ probe cleaned', at=at)}
        ways = {'the trial ends': ((-20, -1), self.lead, self.staff), 'the trial begins': ((0, 20), self.staff, self.lead)}
        for way, (span, before, since) in ways.items():
            for how, answer in answers.items():
                with self.subTest(way=way, how=how), transaction.atomic():
                    world.build_standing_trial(self, *map(self.days, span))
                    evening = self.midnight - timedelta(hours=1)
                    send(self.oxygen, LOW, evening - timedelta(minutes=1))
                    self.run_at(evening, times=2)
                    self.assertToldOf(before.username, seen=before == self.staff)
                    old = list(Alarm.objects.filter(clearance__isnull=True, severity='critical', summary__contains='T-07'))
                    for alarm in old:
                        answer(alarm, before, evening + timedelta(minutes=20))
                    send(self.oxygen, LOW, self.midnight - timedelta(minutes=2))
                    self.run_at(self.midnight + timedelta(minutes=1))
                    self.assertToldOf(since.username, seen=since == self.staff)
                    self.assertFalse(Notification.objects.filter(alarm__in=old, recipient=since).exists())
                    with sealing.as_viewer(since):                        # nor is the answer, or who gave it, theirs to read
                        self.assertEqual(Alarm.objects.filter(pk__in=[alarm.pk for alarm in old]).exists(),
                                         since != self.staff)
                    transaction.set_rollback(True)

    def test_a_trial_followed_by_another_hands_its_alarm_to_the_second_ones_people(self):
        world.build_standing_trial(self, self.days(-20), self.days(-1))
        second = world.build_standing_trial(self, self.today, self.days(20))
        Member.objects.filter(experiment=second).update(user=self.researcher)
        evening = self.midnight - timedelta(hours=1)
        send(self.oxygen, LOW, evening - timedelta(minutes=1))
        self.run_at(evening, times=2)
        self.assertToldOf(self.lead.username, seen=False)
        old = set(Alarm.objects.filter(clearance__isnull=True, summary__contains='T-07').values_list('pk', flat=True))
        send(self.oxygen, LOW, self.midnight - timedelta(minutes=2))
        self.run_at(self.midnight + timedelta(minutes=1), times=2)
        for text in self.assertToldOf(self.researcher.username, seen=False):
            self.assertNotIn('3.21', text)
        new = set(Alarm.objects.filter(clearance__isnull=True, summary__contains='T-07').values_list('pk', flat=True))
        for person, theirs, others in ((self.lead, old, new), (self.researcher, new, old)):
            with self.subTest(person=person.username), sealing.as_viewer(person):
                self.assertEqual(set(Alarm.objects.filter(pk__in=old | new).values_list('pk', flat=True)), theirs)
                self.assertFalse(AlarmEvent.objects.filter(alarm__in=others).exists())
        with sealing.as_viewer(self.researcher):
            self.assertNotIn(LOW, AlarmEvent.objects.values_list('peak', flat=True))

    def test_an_alarm_open_when_the_trial_begins_goes_to_the_trials_people(self):
        world.build_standing_trial(self, self.today, self.days(20))
        yesterday = self.noon - timedelta(days=1)
        send(self.oxygen, LATER_LOW, yesterday - timedelta(minutes=1))
        self.run_at(yesterday, times=2)
        self.assertToldOf(self.staff.username, seen=True)
        send(self.oxygen, LOW, self.midnight + timedelta(minutes=1))
        self.run_at(self.midnight + timedelta(minutes=2), times=2)
        self.assertToldOf(self.lead.username, seen=False)
        with sealing.as_viewer(self.staff):                       # the farm's own alarm ended as the trial began
            ended = Alarm.objects.filter(summary__contains='T-07').select_related('clearance')
            self.assertEqual({alarm.clearance.cause for alarm in ended}, {ClearCause.HANDED_OVER})
            self.assertNotIn(LOW, AlarmEvent.objects.values_list('peak', flat=True))
