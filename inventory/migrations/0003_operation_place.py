"""An operation's place in its day's order (REVIEW-1, REVIEW-2 and REVIEW-3 of core-fixes-3): `ordered_at`, the time it
happened, which the fold orders the day's entries and counts by (it read `created_at`); `time_given`, whether a person
said it; `entered`, the order of entry (a sequence, numbered for the existing ones in the order of their created_at),
which orders two of one minute; and `replaces`, the voided operation one is entered again in place of. An existing
operation is placed by the one rule for a time not given (inventory.fold.occurred, copied here as it stands, and held
to it by inventory.tests.test_services.MigrationPlaceTests): typed on its own day on its site's clock, the minute it
was typed; typed on a later day, the start of its day, in the order typed; never a time said. Back, the columns and
the sequence go."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

import django.db.models.deletion
from django.db import migrations, models

import core.models


def occurred(day, said, recorded, zone):
    """inventory.fold.occurred as it stands at this migration."""
    if said is not None:
        return datetime.combine(day, said.replace(second=0, microsecond=0), tzinfo=zone), True
    if recorded.astimezone(zone).date() == day:
        return recorded.replace(second=0, microsecond=0), False
    return datetime.combine(day, time(0), tzinfo=zone), False


def place_existing(apps, schema_editor):
    """Each existing operation, voided ones too, at its time by the rule, on the clock of its counted location's site or
    its first line's (the source of a transfer)."""
    from django.conf import settings
    operations = apps.get_model('inventory', 'InventoryOperation')
    lines = apps.get_model('inventory', 'InventoryLine')
    locations = apps.get_model('inventory', 'StorageLocation')
    zones = {pk: ZoneInfo(zone) if zone else ZoneInfo(settings.COMPANY_TIME_ZONE)
             for pk, zone in locations._base_manager.values_list('pk', 'site__timezone')}
    first = {}
    for operation_id, location_id in lines._base_manager.order_by('id').values_list('operation_id', 'location_id'):
        first.setdefault(operation_id, location_id)
    placed = []
    for operation in operations._base_manager.all():
        place = operation.location_id or first.get(operation.pk)
        zone = zones.get(place, ZoneInfo(settings.COMPANY_TIME_ZONE))
        operation.ordered_at, operation.time_given = occurred(operation.date, None, operation.created_at, zone)
        placed.append(operation)
    operations._base_manager.bulk_update(placed, ['ordered_at', 'time_given'], batch_size=500)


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
        migrations.RunPython(place_existing, migrations.RunPython.noop),
        migrations.AddField(
            model_name='inventoryoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='inventory.inventoryoperation', verbose_name='Entered again in place of'),
        ),
    ]
