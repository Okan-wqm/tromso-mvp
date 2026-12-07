"""An operation's place in its day's order (H1, REVIEW-1 of core-fixes-3): `ordered_at`, the moment the fold orders the
day's entries and counts by (it read `created_at`), each existing operation placed where it was read (its created_at),
so no book changes; and `replaces`, the voided operation one is entered again in place of, whose place it keeps.
Back, the columns go."""
import django.db.models.deletion
from django.db import migrations, models

import core.models


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0002_entry_keys'),
    ]

    operations = [
        migrations.AddField(
            model_name='inventoryoperation',
            name='ordered_at',
            field=models.DateTimeField(default=core.models.now, editable=False, verbose_name='Placed at'),
        ),
        migrations.RunSQL('UPDATE inventory_operations SET ordered_at = created_at', migrations.RunSQL.noop),
        migrations.AddField(
            model_name='inventoryoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='inventory.inventoryoperation', verbose_name='Entered again in place of'),
        ),
    ]
