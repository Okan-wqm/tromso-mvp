"""Company › Alarms: the alarms with their history (opened, notified, delivered or waiting, escalated, acknowledged,
cleared), the page saying plainly that nothing is sent while no transport is connected, the acknowledgement from the
console, and the recipient rules as a tab."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from core import access, navigation
from core.dates import company_zone
from core.island_props import props_of
from core.models import AuditLog
from farm.models import WaterLimit
from farm.tests.helpers import role
from sensors import bindings
from sensors.models import AlarmEvent, AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import services
from ..models import Acknowledgement, Alarm, AlarmClearance, RecipientRule
from . import NOTHING_CONNECTED, AlarmsCase
from core.testing import delete_confirmed

READER = ('view_alarm',)
DESK = ('view_alarm', 'change_alarm', 'view_recipientrule', 'add_recipientrule', 'change_recipientrule',
        'delete_recipientrule')


class PageTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        self.desk = get_user_model().objects.create_user('desk', 'desk@example.com', 'x')
        self.desk.groups.add(role('Alarm desk', *DESK))
        self.rule()
        self.sample(5.5)
        self.loop()
        self.alarm = self.critical()

    def test_they_sit_in_company_and_in_the_matrix(self):
        for perm, actions in (('alarms.view_alarm', ('view', 'change')),
                              ('alarms.view_recipientrule', ('view', 'add', 'change', 'delete'))):
            place = navigation.place(perm)
            self.assertEqual((place.workspace.key, str(place.group.label)), ('company', 'Alarms'))
            model = perm.replace('view_', '').replace('alarms.', '')
            area = next(area for area in access.areas() if area.model.lower() == f'alarms.{model}')
            self.assertEqual(area.actions, actions)

    @NOTHING_CONNECTED
    def test_reading_needs_the_right_and_the_page_says_nothing_is_sent(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse('alarms:alarm_list')).status_code, 403)
        self.client.force_login(self.desk)
        page = self.client.get(reverse('alarms:alarm_list'))
        self.assertContains(page, 'Nothing is sent yet')
        self.assertContains(page, 'T-01')
        self.assertContains(page, reverse('alarms:alarm_detail', args=[self.alarm.pk]))

    def test_the_list_says_from_when_it_is_and_keeps_asking_whether_the_worker_runs(self):
        """UI-C3 (FIELD 5): an alarm list left open does not follow new alarms, and nothing on it said so."""
        self.client.force_login(self.desk)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('alarms:alarm_list'), {'ui': look, 'state': 'all'})
                self.assertContains(page, f'The alarms as they were at {timezone.localtime(timezone=company_zone()):%d.%m.%Y}')
                self.assertContains(page, f'data-poll="{reverse("alarms:alarm_watch_notice")}"')
        detail = reverse('alarms:alarm_detail', args=[self.alarm.pk])
        self.assertContains(self.client.get(detail, {'ui': 'classic'}), f'data-poll="{reverse("alarms:alarm_watch_notice")}"')
        # in the new look the line at the top of every page asks (core/ui.py `strip`), at any width
        self.assertContains(self.client.get(detail, {'ui': 'next'}), f'data-poll="{reverse("core:ui_strip")}" data-poll-every="30"')

    def test_an_alarms_page_shows_its_history(self):
        self.client.force_login(self.desk)
        self.loop(minutes=1)
        page = self.client.get(reverse('alarms:alarm_detail', args=[self.alarm.pk]))
        for text in ('Opened', 'Ola', 'Queued', 'Push'):
            self.assertContains(page, text)

    def test_the_operator_notified_may_acknowledge_without_the_desks_right(self):
        reader = self.operator
        reader.groups.add(role('Alarm reader', *READER))
        self.client.force_login(reader)
        response = self.client.post(reverse('alarms:alarm_acknowledge', args=[self.alarm.pk]))
        self.assertEqual(response.status_code, 302)
        ack = Acknowledgement.objects.get()
        self.assertEqual((ack.user, ack.app, ack.device), (self.operator, 'console', ''))
        page = self.client.get(reverse('alarms:alarm_detail', args=[self.alarm.pk]))
        self.assertContains(page, 'Acknowledged')

    def test_how_late_it_was_acknowledged_is_said_in_words(self):
        """ALM-13: "0:02:49.049032 after it opened", on the page and in the activity log."""
        services.acknowledge(self.alarm, self.desk, at=self.alarm.opened_at + timedelta(seconds=49, microseconds=49032))
        services.acknowledge(self.alarm, self.operator, at=self.alarm.opened_at + timedelta(minutes=65, seconds=9))
        self.client.force_login(self.desk)
        for look in ('', '?ui=next'):
            page = self.client.get(reverse('alarms:alarm_detail', args=[self.alarm.pk]) + look)
            self.assertContains(page, 'from console, 49 s after it opened')
            self.assertContains(page, 'from console, 1 h 5 min after it opened')
        logged = [str(entry.changes) for entry in AuditLog.objects.filter(entity_type='alarm acknowledgement')]
        self.assertTrue(any("'49 s'" in entry for entry in logged) and any("'1 h 5 min'" in entry for entry in logged), logged)

    def test_a_person_the_alarm_was_sent_to_opens_and_acknowledges_it_without_any_right_and_no_other_alarm(self):
        """ALM-8: the worker who was called got a 403 on the alarm's page and on acknowledging it."""
        other = services.open_alarm(source='system', farm_wide=True, parameter='x', severity='critical', at=self.now,
                                    summary='Another alarm')
        self.client.force_login(self.operator)
        self.assertFalse(self.operator.has_perm('alarms.view_alarm'))
        for look in ('', '?ui=next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('alarms:alarm_detail', args=[self.alarm.pk]) + look)
                self.assertContains(page, reverse('alarms:alarm_acknowledge', args=[self.alarm.pk]))
                self.assertNotContains(page, reverse('alarms:alarm_snooze', args=[self.alarm.pk]))
        for pk in (other.pk, 999_999):                         # there or not: the same answer
            self.assertEqual(self.client.get(reverse('alarms:alarm_detail', args=[pk])).status_code, 403)
            self.assertEqual(self.client.post(reverse('alarms:alarm_acknowledge', args=[pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('alarms:alarm_list')).status_code, 403)
        self.assertEqual(self.client.post(reverse('alarms:alarm_snooze', args=[self.alarm.pk]),
                                          {'minutes': 10, 'reason': 'x'}).status_code, 403)
        self.assertRedirects(self.client.post(reverse('alarms:alarm_acknowledge', args=[self.alarm.pk])),
                             reverse('alarms:alarm_detail', args=[self.alarm.pk]))
        self.assertEqual(Acknowledgement.objects.get().user, self.operator)

    def test_a_reader_not_notified_may_not_acknowledge(self):
        self.manager.groups.add(role('Alarm reader', *READER))
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse('alarms:alarm_acknowledge', args=[self.alarm.pk])).status_code, 403)
        self.assertFalse(Acknowledgement.objects.exists())

    def test_the_open_filter(self):
        self.client.force_login(self.desk)
        self.sample(7.0, hours=0.5)
        self.loop(minutes=1)
        self.loop(minutes=2)                                   # cleared after the off-delay
        self.assertNotContains(self.client.get(reverse('alarms:alarm_list'), {'state': 'open'}),
                               reverse('alarms:alarm_detail', args=[self.alarm.pk]))
        self.assertContains(self.client.get(reverse('alarms:alarm_list'), {'state': 'all'}),
                            reverse('alarms:alarm_detail', args=[self.alarm.pk]))

    def assert_why(self, alarm, why):
        """Both looks say why `alarm` cleared: twice on its page (its state, its history), and under its time in the list."""
        for look in ('classic', 'next'):
            page = self.client.get(reverse('alarms:alarm_detail', args=[alarm.pk]), {'ui': look})
            self.assertContains(page, f'Cleared: {why}', count=2)
        listed = reverse('alarms:alarm_list')
        old, new = (self.client.get(listed, {'state': 'all', 'ui': look}) for look in ('classic', 'next'))
        self.assertContains(old, f'<span class="row-sub">{why}</span>')
        rows = props_of(new.content.decode(), 'list-page')['table']['rows']
        [row] = [row for row in rows if row['key'] == str(alarm.pk)]
        self.assertEqual(row['cells']['cleared']['sub'], [why])

    def test_a_cleared_alarm_says_why_it_cleared(self):
        """The cause was stored and logged, and the pages said "Cleared" alone: the value came back, or the limit was taken
        away and the water is as it was."""
        self.client.force_login(self.desk)
        self.assertNotContains(self.client.get(reverse('alarms:alarm_detail', args=[self.alarm.pk])), 'Cleared')
        self.sample(7.0, hours=0.5)
        self.loop(minutes=1)
        self.loop(minutes=2)
        self.assert_why(self.alarm, 'Back inside the limit')
        self.sample(5.5, hours=0.25)
        self.loop(minutes=3)
        again = Alarm.objects.get(severity='critical', source='water_limit', clearance__isnull=True)
        WaterLimit.objects.get(parameter='ph').soft_delete(self.keeper)
        self.loop(minutes=4)
        self.assert_why(again, 'The water limit was removed')

    def rows(self, state='open'):
        """{alarm id: its Acknowledge action or None} of the new look's list, held to the classic one's buttons."""
        listed = reverse('alarms:alarm_list')
        old, new = (self.client.get(listed, {'state': state, 'ui': look}) for look in ('classic', 'next'))
        rows = props_of(new.content.decode(), 'list-page')['table']['rows']
        found = {int(row['key']): row['actions'][0] if row['actions'] else None for row in rows}
        for pk, action in found.items():
            href = reverse('alarms:alarm_acknowledge', args=[pk])
            self.assertContains(old, f'action="{href}"', count=1 if action else 0)
            self.assertEqual(action and action['href'], action and href)
        return found

    def test_an_open_alarm_is_acknowledged_on_its_row_one_a_press(self):
        other = services.open_alarm(source='system', farm_wide=True, parameter='x', severity='critical', at=self.now,
                                    summary='Another alarm')
        self.client.force_login(self.desk)
        action = self.rows()[self.alarm.pk]
        self.assertEqual(action['label'], 'Acknowledge')
        pressed = self.client.post(action['href'], {field['name']: field['value'] for field in action['fields']})
        self.assertRedirects(pressed, reverse('alarms:alarm_list') + '?state=open&page=1')
        self.assertEqual([(ack.alarm, ack.user) for ack in Acknowledgement.objects.all()], [(self.alarm, self.desk)])
        rows = self.rows()
        self.assertIsNone(rows[self.alarm.pk])
        self.assertTrue(rows[other.pk])                                     # the other critical goes on escalating
        services.clear(other, self.now, 'restored')
        self.assertIsNone(self.rows('all')[other.pk])

    def test_the_rows_button_is_for_who_may_acknowledge(self):
        self.manager.groups.add(role('Alarm reader', *READER))
        self.operator.groups.add(role('Alarm reader too', *READER))
        self.client.force_login(self.manager)
        self.assertIsNone(self.rows()[self.alarm.pk])
        self.client.force_login(self.operator)                              # it was sent to them
        self.assertTrue(self.rows()[self.alarm.pk])

    def test_no_clearance_is_kept_without_a_reason_the_pages_can_say(self):
        for cause in ('', 'other'):
            with self.subTest(cause=cause), self.assertRaises(IntegrityError), transaction.atomic():
                AlarmClearance.objects.create(alarm=self.alarm, cleared_at=self.now, cause=cause)

    def test_recipient_rules_are_a_tab_with_its_log(self):
        self.client.force_login(self.desk)
        response = self.client.post(reverse('alarms:recipientrule_create'), {
            'site': str(self.bergen.pk), 'production_department': '', 'min_severity': 'critical', 'level': '1',
            'role': '', 'user': str(self.manager.pk), 'on_shift_only': '', 'channel': 'push', 'is_active': 'on'})
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        rule = RecipientRule.objects.get(user=self.manager)
        self.assertEqual((rule.level, rule.min_severity), (1, 'critical'))
        self.assertTrue(AuditLog.objects.filter(entity_type='alarm recipient rule', action='create').exists())
        self.assertContains(self.client.get(reverse('alarms:recipientrule_list')), 'Mona')

    def test_the_same_rule_is_not_kept_twice(self):
        """Who removes a rule to stop being told is not told by its twin. A rule of another severity or level is another rule."""
        self.client.force_login(self.desk)
        self.client.cookies['ui'] = 'classic'
        sent = {'site': '', 'production_department': '', 'min_severity': 'critical', 'level': '1', 'role': '',
                'user': str(self.manager.pk), 'on_shift_only': '', 'channel': 'push', 'is_active': 'on'}
        address = reverse('alarms:recipientrule_create')
        self.assertEqual(self.client.post(address, sent).status_code, 302)
        again = self.client.post(address, sent)
        self.assertEqual(again.context['form'].errors, {'channel': ['There is already a rule for this.']})
        self.assertEqual(self.client.post(address, {**sent, 'level': '2'}).status_code, 302)
        RecipientRule.objects.get(level=1, user=self.manager).soft_delete(self.desk)
        self.assertEqual(self.client.post(address, sent).status_code, 302)                     # the first is gone

    def test_a_rule_for_nobody_opens_on_the_tab_that_says_who(self):
        """The database's own rule ("a role or a person") is said above the form: the form opens where it is put right, not on
        the tab before it, which shows neither a role nor a person."""
        self.client.force_login(self.desk)
        sent = {'site': '', 'production_department': '', 'min_severity': 'critical', 'level': '1', 'role': '', 'user': '',
                'channel': 'push', 'is_active': 'on'}
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.client.cookies['ui'] = look
                response = self.client.post(reverse('alarms:recipientrule_create'), sent)
                self.assertContains(response, 'Choose a role or a person.')
        self.client.cookies['ui'] = 'classic'
        response = self.client.post(reverse('alarms:recipientrule_create'), sent)
        form = response.context['form']
        self.assertEqual({tab['key']: tab['has_errors'] for tab in form.tab_list()}, {'where': False, 'who': True})
        self.assertEqual(form.fields_meant(), ['user'])


class SensorsPageTests(AlarmsCase):
    """The Sensors › Alarm events page acknowledges through the alarms: one record of who saw it."""

    @NOTHING_CONNECTED
    def test_its_acknowledge_writes_the_alarms_acknowledgement(self):
        device = make_device(make_connection(), make_format(), self.bergen)
        flow = make_channel(device, 'flow_m3_h')
        rule = AlarmRule.objects.create(kind='low', severity='warning', channel=flow, threshold=10)
        bound = bindings.move(self.keeper, flow, self.now - timedelta(days=1), system=self.ras)
        event = AlarmEvent.objects.create(rule=rule, channel_no=flow.channel_no, opened_at=self.now, peak=4, binding=bound)
        keeper = get_user_model().objects.create_user('tech', 'tech@example.com', 'x')
        keeper.groups.add(role('Sensor keeper', 'view_alarmevent', 'change_alarm'))      # Alarms: Edit (L-5)
        self.client.force_login(keeper)
        page = self.client.get(reverse('sensors:alarm_events'))
        self.assertContains(page, 'Nothing is sent yet')
        self.client.post(reverse('sensors:alarm_event_acknowledge', args=[event.pk]))
        ack = Acknowledgement.objects.get()
        self.assertEqual((ack.alarm.sensor_event, ack.user, ack.app), (event, keeper, 'console'))
        self.assertContains(self.client.get(reverse('sensors:alarm_events')), 'tech')
        self.client.post(reverse('sensors:alarm_event_acknowledge', args=[event.pk]))       # twice: once
        self.assertEqual(Acknowledgement.objects.count(), 1)


class RoleDeleteTests(AlarmsCase):
    """A role an alarm recipient rule names is not deleted from under it: the rule would reach nobody without a word."""

    def test_deleting_a_role_a_rule_names_is_refused_and_said(self):
        self.rule()
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(admin)
        response = delete_confirmed(self.client, reverse('core:group_delete', args=[self.operators.pk]), follow=True)
        self.assertContains(response, 'cannot be deleted')
        self.assertTrue(type(self.operators).objects.filter(pk=self.operators.pk).exists())
        self.assertEqual(RecipientRule.objects.count(), 1)
