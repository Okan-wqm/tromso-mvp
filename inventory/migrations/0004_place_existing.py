"""Every operation written before the store read a day in the order things happened is placed so the fold reads the
ledger exactly as main did, and marked so (`legacy`, set once here); the release never rewrites history (the
coordinator's call on REVIEW-3 of core-fixes-3). `order_existing`, held to main's reading by
inventory.tests.test_fold.OldLedgerTests on random ledgers: on its day, the moves before the counts, each in the order
typed (created_at, then id), a second apart from the start of the day on the company's clock (every site's rows of a
day in one order), the first a second after it, the order of entry numbered the same way; never a time said. Such a
count stands after every feeding of its day, as main read it (inventory.fold). A feeding written before farm 0063 is
marked so there and drawn before its day's counts, as main drew it (inventory.read._feeding). Nothing compares a time
with this migration's moment (a held or skewed clock would). An entry made since on a day with such a count is asked on
which side of it it happened.

The data step alone, in a migration (a transaction) of its own, after inventory 0003's columns: on a database with rows
it updates every operation, and a change of this table's schema after it in the same transaction is refused while the
rows' deferred foreign-key checks are pending (the dev database, 2026-12-13; held by
inventory.tests.test_migration_place). Back, nothing to undo: 0003 drops the columns."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import migrations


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
        ('inventory', '0003_operation_place'),
    ]

    operations = [
        migrations.RunPython(place_existing, migrations.RunPython.noop),
    ]
