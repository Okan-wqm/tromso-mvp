"""alarms 0036 runs on rows: of recipient rules the same in everything one stays (the active one), the others are deleted and
said in the log, and a rule that differs in anything is left as it is; afterwards the database refuses a second."""
import uuid

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = '0035_alarm_words', '0036_one_rule_of_each'
NEW = """INSERT INTO alarm_recipient_rules (id, created_at, updated_at, is_deleted, version, min_severity, level, user_id,
                                            on_shift_only, channel, is_active)
         VALUES (%s, now(), now(), false, 1, %s, %s, %s, %s, 'push', %s)"""


class OneRuleMigrationTests(MigrationTestCase):
    def test_one_of_the_same_rules_stays_and_a_different_one_is_left_alone(self):
        def migrate(name):
            MigrationExecutor(connection).migrate([('alarms', name)])

        def rule(severity='critical', level=1, on_shift=False, active=True):
            key = uuid.uuid4()
            with connection.cursor() as cursor:
                cursor.execute(NEW, [key, severity, level, person, on_shift, active])
            return key

        migrate(BEFORE)
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO auth_user (password, is_superuser, username, first_name, last_name, email, is_staff,
                                                     is_active, date_joined)
                              VALUES ('x', false, 'told', '', '', '', false, true, now()) RETURNING id""")
            person = cursor.fetchone()[0]
        idle, kept, again = rule(active=False), rule(), rule()
        others = [rule(severity='warning'), rule(level=2), rule(on_shift=True)]
        migrate(AFTER)
        with connection.cursor() as cursor:
            cursor.execute('SELECT id FROM alarm_recipient_rules WHERE NOT is_deleted')
            self.assertEqual({row[0] for row in cursor.fetchall()}, {kept, *others})
            cursor.execute("SELECT entity_id, action, entity_label FROM audit_log WHERE entity_type = 'alarm recipient rule'")
            self.assertEqual(set(cursor.fetchall()), {(str(key), 'delete', 'told · level 1') for key in (idle, again)})
        with self.assertRaises(IntegrityError), transaction.atomic():
            rule()
        migrate(BEFORE)
        rule()                                          # before it the database kept the same rule twice
