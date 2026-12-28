# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""A message is never edited; its author deletes it once, and who and when stay. The database holds it (SEC-6,
core.operations.WrittenOnce)."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('messaging', '0002_field_defaults_read_the_code_clock'),
    ]

    operations = [
        WrittenOnce('messages', once=('is_deleted', 'deleted_at', 'deleted_by_id'), people=('deleted_by_id',)),
    ]
