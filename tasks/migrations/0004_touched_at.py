"""When a person first edited a task or worked on it (Task.touched_at): what tells a planned task nobody has touched, which
its recurring task replaces, from one somebody has (audit of 26.12.2026, COM-1). Until now "never edited" was read as
version 1, and a delete and a restore step the version as an edit does: the planned tasks of a recurring task that was
deleted and restored, itself or with its place, were nobody's to replace any more, and stayed when it was moved or paused.

What each task there is gets, from its version and its entries in the activity log:
- version 1: nothing (never touched);
- a version stepped only by deletes and restores, each with its entry in the log: nothing (never touched);
- any other: touched, at its first logged change, or at its last write when the log has none (a checklist saved as it was;
  a task whose entries are not there): when in doubt a person's work is kept.
No task is removed, moved or versioned. The log is read through its index on type and record, only for the tasks of a
version above 1. Going back drops the column, and those tasks are taken for edited ones again."""
from django.db import migrations, models

FILL = """
UPDATE tasks t
   SET touched_at = COALESCE(found.first_update, t.updated_at)
  FROM (SELECT o.id, log.first_update
          FROM tasks o
         CROSS JOIN LATERAL (
               SELECT count(*) FILTER (WHERE a.action IN ('delete', 'restore')) AS stepped,
                      min(a.created_at) FILTER (WHERE a.action = 'update') AS first_update
                 FROM audit_log a
                WHERE a.entity_type = 'task' AND a.entity_id = o.id::text) AS log
         WHERE o.version > 1 AND o.version - 1 > log.stepped) AS found
 WHERE t.id = found.id
"""


def fill(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(FILL)


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0003_note_kind'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='touched_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
