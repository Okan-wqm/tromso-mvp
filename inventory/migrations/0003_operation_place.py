"""An operation's place in its day's order (REVIEW-1, REVIEW-2 and REVIEW-3 of core-fixes-3): `ordered_at`, the time it
happened, which the fold orders the day's entries and counts by (it read `created_at`); `time_given`, whether a person
said it; `entered`, the order of entry (a sequence), which orders two of one moment; and `replaces`, the voided
operation one is entered again in place of.

The release never rewrites history (the coordinator's call on REVIEW-3): every existing operation, voided ones too, is
placed so the fold reads the ledger exactly as main did, and marked so (`legacy`, set once here) (`order_existing`, held to main's reading by
inventory.tests.test_fold.OldLedgerTests on random ledgers): on its day, the moves before the counts, each in the order
typed (created_at, then id), a second apart from the start of the day on the company's clock (every site's rows of a
day in one order), the first a second after it, the order of entry numbered the same way; never a time said. Such a
count stands after every feeding of its day, as main read it (inventory.fold). A feeding
written before farm 0063 is marked so there and drawn before its day's counts, as main drew it
(inventory.read._feeding). Nothing compares a time with this migration's moment (a held or skewed clock would). An entry
made since on a day with such a count is asked on which side of it it happened. Back, the columns and the sequence
go."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import django.db.models.deletion
from django.db import migrations, models

import core.models


def order_existing(rows, zone):
    """{pk: (ordered_at, entered)} of the existing operations, `rows` = [(pk, day, is a count, created_at)]: main's order
    of a day (its moves, then its counts, each in the order typed) as times a second apart from the day's start on one
    clock, `zone` (the company's: every site's rows of a day in one order, R4-L1 of REVIEW-4), the first a second after
    it (nothing at the day's very start: R4-M2), and as the order of entry."""
    placed, day, rank = {}, None, 0
    for entered, (pk, when, counted, _created) in enumerate(
            sorted(rows, key=lambda row: (row[1], row[2], row[3], str(row[0]))), start=1):
        rank = rank + 1 if when == day else 1
        day = when
        placed[pk] = (datetime.combine(when, time(0), tzinfo=zone) + timedelta(seconds=rank), entered)
    return placed


def place_existing(apps, schema_editor):
    from django.conf import settings
    operations = apps.get_model('inventory', 'InventoryOperation')
    rows = [(pk, day, kind == 'count', created)
            for pk, day, kind, created in operations._base_manager.values_list('pk', 'date', 'kind', 'created_at')]
    placed = order_existing(rows, ZoneInfo(settings.COMPANY_TIME_ZONE))
    changed = []
    for operation in operations._base_manager.all():
        operation.ordered_at, operation.entered = placed[operation.pk]
        operation.time_given, operation.legacy = False, True
        changed.append(operation)
    operations._base_manager.bulk_update(changed, ['ordered_at', 'entered', 'time_given', 'legacy'], batch_size=500)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT setval('inventory_operations_entered_seq', %s, false)", [len(rows) + 1])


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
        migrations.RunPython(place_existing, migrations.RunPython.noop),
        migrations.AddField(
            model_name='inventoryoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='inventory.inventoryoperation', verbose_name='Entered again in place of'),
        ),
    ]
