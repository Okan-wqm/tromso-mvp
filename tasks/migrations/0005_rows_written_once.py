# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""A task's note is never edited or removed; the database holds it (SEC-6, core.operations.WrittenOnce). The erasure of a
person's words on request sets the trigger aside for its own statement (docs/erasure.md, step 6)."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0004_touched_at'),
    ]

    operations = [
        WrittenOnce('task_notes'),
    ]
