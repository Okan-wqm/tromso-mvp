"""The same recipient rule is not kept twice: it told nobody twice (a notification is one a person and level), but who removed
one to stop being told went on being told by the other. Of rules the same in everything the active one, else the first, stays;
the rest are deleted as from the page (kept, restorable), each said in the activity log. Back, they stay deleted."""
from django.db import migrations, models

from core.migrations._log import system_entry

SAME = """
UPDATE alarm_recipient_rules AS rule SET is_deleted = true, deleted_at = now(), updated_at = now(), version = rule.version + 1
  FROM (SELECT id, row_number() OVER (
                 PARTITION BY site_id, production_department_id, min_severity, level, role_id, user_id, on_shift_only, channel
                 ORDER BY is_active DESC, created_at, id) AS place
          FROM alarm_recipient_rules WHERE NOT is_deleted) AS same
 WHERE same.id = rule.id AND same.place > 1
RETURNING rule.id, rule.level, coalesce((SELECT name FROM auth_group WHERE id = rule.role_id),
                                         (SELECT username FROM auth_user WHERE id = rule.user_id))
"""


def one_of_each(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(SAME)
        removed = cursor.fetchall()
    for key, level, who in removed:
        system_entry(schema_editor, 'alarm recipient rule', key, f'{who} · level {level}', {
            'Reason': [None, 'alarms 0036: another rule says the same people, place, severity, level and channel.']}, action='delete')


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0035_alarm_words'),
    ]

    operations = [
        migrations.RunPython(one_of_each, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='recipientrule',
            constraint=models.UniqueConstraint(
                condition=models.Q(('is_deleted', False)),
                fields=('site', 'production_department', 'min_severity', 'level', 'role', 'user', 'on_shift_only', 'channel'),
                name='uq_alarm_recipient_rules_live', nulls_distinct=False,
                violation_error_message='There is already a rule for this.'),
        ),
    ]
