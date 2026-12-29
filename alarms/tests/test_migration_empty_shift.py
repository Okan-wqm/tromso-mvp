"""alarms 0033 runs on rows: it seeds how far ahead an empty shift is said (critical 7 days, warning never) and leaves what
the farm set in the same rows as it was, forward and back."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = '0032_acknowledgement_note', '0033_empty_shift_ahead'


def rows(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchall() if cursor.description else None


class EmptyShiftMigrationTests(MigrationTestCase):
    def test_the_days_are_seeded_and_the_farms_own_values_kept(self):
        def migrate(name):
            MigrationExecutor(connection).migrate([('alarms', name)])

        migrate(BEFORE)
        rows("UPDATE alarm_severity_policies SET escalation_minutes = 7 WHERE severity = 'critical'")
        own = 'SELECT severity, escalation_minutes, repeat_minutes, version FROM alarm_severity_policies ORDER BY severity'
        before = rows(own)
        migrate(AFTER)
        self.assertEqual(dict(rows('SELECT severity, shift_ahead_days FROM alarm_severity_policies')),
                         {'critical': 7, 'warning': 0})
        self.assertEqual(rows(own), before)
        migrate(BEFORE)
        self.assertEqual(rows(own), before)
