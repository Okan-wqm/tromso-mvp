# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""Where a channel was bound and from when, and who acknowledged a loss of messages, are never edited; the database holds it
(SEC-6, core.operations.WrittenOnce). A binding's end and note are changed on its page, and a demo's bindings go with it."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0027_one_gateway_one_topic'),
    ]

    operations = [
        WrittenOnce('sensors_binding', removable=True, people=('created_by_id',), may_change=(
            'valid_to', 'note', 'is_deleted', 'deleted_at', 'deleted_by_id', 'version', 'updated_at', 'updated_by_id')),
        WrittenOnce('sensors_kept_loss_acks', people=('acknowledged_by_id',)),
    ]
