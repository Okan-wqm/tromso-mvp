"""An operation's place in its day's order (REVIEW-1 and REVIEW-2 of core-fixes-3): `ordered_at`, the time it happened,
which the fold orders the day's entries and counts by (it read `created_at`), each existing operation placed where it
was read (its created_at); `entered`, the order of entry (a sequence, numbered for the existing ones in the order of
their created_at), which orders two of one minute; and `replaces`, the voided operation one is entered again in place
of. Back, the columns and the sequence go."""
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
            field=models.DateTimeField(default=core.models.now, editable=False, verbose_name='Happened at'),
        ),
        migrations.RunSQL('UPDATE inventory_operations SET ordered_at = created_at', migrations.RunSQL.noop),
        migrations.RunSQL('CREATE SEQUENCE inventory_operations_entered_seq',
                          'DROP SEQUENCE IF EXISTS inventory_operations_entered_seq'),
        migrations.AddField(
            model_name='inventoryoperation',
            name='entered',
            field=models.BigIntegerField(
                db_default=models.Func(output_field=models.BigIntegerField(),
                                       template="nextval('inventory_operations_entered_seq')"),
                editable=False, verbose_name='Order of entry'),
        ),
        migrations.RunSQL(
            "UPDATE inventory_operations AS operation SET entered = numbered.n FROM (SELECT id, row_number() OVER "
            "(ORDER BY created_at, id) AS n FROM inventory_operations) AS numbered WHERE operation.id = numbered.id; "
            "SELECT setval('inventory_operations_entered_seq', "
            "(SELECT coalesce(max(entered), 0) + 1 FROM inventory_operations), false); "
            "ALTER SEQUENCE inventory_operations_entered_seq OWNED BY inventory_operations.entered",
            migrations.RunSQL.noop),
        migrations.AddField(
            model_name='inventoryoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='inventory.inventoryoperation', verbose_name='Entered again in place of'),
        ),
    ]
