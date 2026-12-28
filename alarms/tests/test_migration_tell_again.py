"""alarms 0031 and sensors 0024 to 0026 run on rows (audit of 2026-12-26). alarms 0031 seeds how long after its last level was
told an alarm is told again, leaves every notification there is as it was (round 0), and is not reversed once an alarm was
told again: the notifications are append-only and no older kind says it. The three sensors migrations run in this order,
one leaf: one broker user name on one side, the time a rule is past its threshold, since when an open event is over; an
event open while they run stays open, forward and back."""
from datetime import datetime, timezone as utc

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from core.testing import MigrationTestCase
from farm.models import Site
from sensors.models import AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

AT = datetime(2026, 11, 1, 8, 0, tzinfo=utc.utc)
ORDER = ['0023_conversion_sizes', '0024_broker_user_once', '0025_alarm_rule_watch', '0026_alarm_event_clear_since']


def rows(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


def migrate(app, name):
    MigrationExecutor(connection).migrate([(app, name)])


class ToldAgainMigrationTests(MigrationTestCase):
    def policies(self):
        return dict(rows('SELECT severity, repeat_minutes FROM alarm_severity_policies'))

    def notification(self, kind, round_no=None):
        extra, values = (', round', [round_no]) if round_no is not None else ('', [])
        return rows(f'INSERT INTO alarm_notifications (alarm_id, recipient_id, channel, level, queued_at, kind{extra}) '
                    f'VALUES (%s, %s, %s, 0, %s, %s{", %s" if values else ""}) RETURNING id',
                    [self.alarm, self.person.pk, 'push', AT, kind, *values])[0][0]

    def test_the_policies_are_seeded_the_notifications_kept_and_a_repeat_is_never_lost_by_going_back(self):
        site = Site.objects.create(name='Bergen', code='BG')
        self.person = get_user_model().objects.create_user('operator', 'operator@example.com')
        migrate('alarms', '0030_clearance_time_index')
        (self.alarm,), = rows("INSERT INTO alarms (source, severity, opened_at, summary, site_id, parameter) VALUES "
                              "('system', 'critical', %s, 'x', %s, 'x') RETURNING id", [AT, site.pk])
        told = self.notification('alarm')
        migrate('alarms', '0031_tell_again')
        self.assertEqual(self.policies(), {'critical': 15, 'warning': 0})
        kept = [(told, 'alarm', 0)]
        self.assertEqual(rows('SELECT id, kind, round FROM alarm_notifications'), kept)
        migrate('alarms', '0030_clearance_time_index')                                # back and forward: nothing told again
        migrate('alarms', '0031_tell_again')
        self.assertEqual(rows('SELECT id, kind, round FROM alarm_notifications'), kept)
        self.notification('repeated', 1)
        with self.assertRaisesMessage(RuntimeError, '1 notification(s) told an alarm again'):
            migrate('alarms', '0030_clearance_time_index')
        self.assertEqual(rows('SELECT count(*) FROM alarm_notifications'), [(2,)])


class SensorsOrderTests(MigrationTestCase):
    def test_the_three_run_in_this_order_and_leave_an_open_event_open(self):
        graph = MigrationLoader(connection).graph
        self.assertEqual([name for app, name in graph.forwards_plan(('sensors', ORDER[-1])) if app == 'sensors'][-4:], ORDER)
        self.assertEqual(len(graph.leaf_nodes('sensors')), 1)
        device = make_device(make_connection(), make_format(), Site.objects.create(name='Bergen', code='BG'))
        channel = make_channel(device, 'flow_m3_h')
        rule = AlarmRule.objects.create(channel=channel, kind='low', threshold=50, severity='critical')
        migrate('sensors', ORDER[0])
        rows('INSERT INTO sensors_alarm_event (rule_id, channel_no, opened_at, peak) VALUES (%s, %s, %s, 4)',
             [rule.pk, channel.channel_no, AT])
        event = [(channel.channel_no, AT, None, 4.0)]
        said = 'SELECT channel_no, opened_at, closed_at, peak FROM sensors_alarm_event'
        for name in ORDER[1:]:
            migrate('sensors', name)
            self.assertEqual(rows(said), event, name)
        self.assertEqual(rows('SELECT clear_since FROM sensors_alarm_event'), [(None,)])
        migrate('sensors', ORDER[0])
        self.assertEqual(rows(said), event)
        self.assertEqual(rows("SELECT to_regclass('sensors_alarm_rule_watch')"), [(None,)])
