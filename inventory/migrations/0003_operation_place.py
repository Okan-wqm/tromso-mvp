"""An operation's place in its day's order (REVIEW-1, REVIEW-2 and REVIEW-3 of core-fixes-3): `ordered_at`, the time it
happened, which the fold orders the day's entries and counts by (it read `created_at`); `time_given`, whether a person
said it; `entered`, the order of entry (a sequence), which orders two of one moment; `placed_by`, the recording moment
an operation entered again in its place keeps (R4-H1 of REVIEW-4); `legacy`, the mark of a row written before; and
`replaces`, the voided operation one is entered again in place of.

The columns only: inventory 0004 places the rows there, in a migration of its own. Run here, its update of every row
(each just rewritten by the column with a sequence default, so each row's foreign keys queued a deferred check) left
this table with pending trigger events, and the column added after it was refused on a database with rows ("cannot
ALTER TABLE ... because it has pending trigger events", the dev database, 2026-12-13): a data step never shares a
migration with a change of its table's schema. Back, the columns and the sequence go."""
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
        migrations.AddField(
            model_name='inventoryoperation',
            name='time_given',
            field=models.BooleanField(default=False, editable=False, verbose_name='Time given'),
        ),
        migrations.AddField(
            model_name='inventoryoperation',
            name='placed_by',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='Placed as recorded at'),
        ),
        migrations.AddField(
            model_name='inventoryoperation',
            name='legacy',
            field=models.BooleanField(default=False, editable=False,
                                      verbose_name='Written before the store read a day in order'),
        ),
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
        migrations.RunSQL('ALTER SEQUENCE inventory_operations_entered_seq OWNED BY inventory_operations.entered',
                          migrations.RunSQL.noop),
        migrations.AddField(
            model_name='inventoryoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='inventory.inventoryoperation', verbose_name='Entered again in place of'),
        ),
    ]
