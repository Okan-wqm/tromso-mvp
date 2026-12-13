"""Medicines in the store (gap 5-G1; plan/medicine-stock/SPEC.md, slice 1): an item links to a feed or to a medicine,
exactly one; a medicine is counted in kg or L (`Unit` gains L, which a location's capacity may be given in too); a
medicine handed back to the pharmacy or for destruction is written off with those reasons.

Schema only, no data step (the rule of the 2026-12-13 migration incident: no ALTER after a data update in one
migration). `category` is a stored generated column whose expression changes: Django refuses to alter one ("Modifying
GeneratedFields is not supported"), so it is removed and added again by hand, after the medicine column it reads. No
index or constraint depends on it; the rewrite of `inventory_items` queues no trigger events. Every existing item is a
feed's, so every row meets the new checks and reads 'feed' again (inventory/tests/test_migration_medicine_items.py, on a
populated ledger). Reversed, the medicine column goes; an item of a medicine stops it, and so do the checks put back
as they were: a write-off returned to the pharmacy or handed in for destruction, a location's capacity in L (REVIEW-slice1
N1)."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0063_feeding_entered_again'),
        ('inventory', '0004_place_existing'),
    ]

    operations = [
        migrations.AddField(
            model_name='inventoryitem',
            name='medicine',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='inventory_items', to='farm.medicine', verbose_name='Medicine'),
        ),
        migrations.RemoveField(
            model_name='inventoryitem',
            name='category',
        ),
        migrations.AddField(
            model_name='inventoryitem',
            name='category',
            field=models.GeneratedField(db_persist=True, expression=models.Case(
                models.When(feed__isnull=False, then=models.Value('feed')),
                models.When(medicine__isnull=False, then=models.Value('medicines')), default=models.Value('')),
                output_field=models.CharField(max_length=20), verbose_name='Category'),
        ),
        migrations.AlterField(
            model_name='inventoryitem',
            name='unit',
            field=models.CharField(choices=[('kg', 'kg'), ('units', 'units'), ('l', 'L')], max_length=10,
                                   verbose_name='Unit'),
        ),
        migrations.AlterField(
            model_name='storagelocation',
            name='capacity_unit',
            field=models.CharField(blank=True, choices=[('kg', 'kg'), ('units', 'units'), ('l', 'L')], max_length=10,
                                   verbose_name='Capacity in'),
        ),
        migrations.AlterModelOptions(
            name='inventoryitem',
            options={'ordering': ['feed__name', 'medicine__name'], 'verbose_name': 'inventory item',
                     'verbose_name_plural': 'inventory items'},
        ),
        migrations.AlterModelOptions(
            name='reorderlevel',
            options={'ordering': ['item__feed__name', 'item__medicine__name'], 'verbose_name': 'reorder level',
                     'verbose_name_plural': 'reorder levels'},
        ),
        migrations.RemoveConstraint(
            model_name='inventoryitem',
            name='chk_inventory_items_one_link',
        ),
        migrations.AddConstraint(
            model_name='inventoryitem',
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(('feed__isnull', False), ('medicine__isnull', True)),
                                   models.Q(('feed__isnull', True), ('medicine__isnull', False)), _connector='OR'),
                name='chk_inventory_items_one_link'),
        ),
        migrations.AddConstraint(
            model_name='inventoryitem',
            constraint=models.UniqueConstraint(condition=models.Q(('is_deleted', False), ('medicine__isnull', False)),
                                               fields=('medicine',), name='uq_inventory_items_medicine_live'),
        ),
        migrations.RemoveConstraint(
            model_name='inventoryitem',
            name='chk_inventory_items_unit',
        ),
        migrations.AddConstraint(
            model_name='inventoryitem',
            constraint=models.CheckConstraint(condition=models.Q(('unit__in', ['kg', 'units', 'l'])),
                                              name='chk_inventory_items_unit'),
        ),
        migrations.AddConstraint(
            model_name='inventoryitem',
            constraint=models.CheckConstraint(
                condition=models.Q(('medicine__isnull', True), ('unit__in', ['kg', 'l']), _connector='OR'),
                name='chk_inventory_items_medicine_unit'),
        ),
        migrations.RemoveConstraint(
            model_name='storagelocation',
            name='chk_storage_locations_capacity',
        ),
        migrations.AddConstraint(
            model_name='storagelocation',
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(('capacity__isnull', True), ('capacity_unit', '')),
                                   models.Q(('capacity__gte', 0), ('capacity_unit__in', ['kg', 'units', 'l'])),
                                   _connector='OR'),
                name='chk_storage_locations_capacity',
                violation_error_message='A capacity needs its unit, and a unit its capacity.'),
        ),
        migrations.RemoveConstraint(
            model_name='inventoryoperation',
            name='chk_inventory_operations_reason',
        ),
        migrations.AddConstraint(
            model_name='inventoryoperation',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(models.Q(('kind__in', ['write_off', 'issue']), _negated=True), ('reason', '')),
                    models.Q(('kind', 'write_off'), ('reason__in', ['expired', 'damaged', 'contaminated', 'spilled',
                                                                    'returned_to_pharmacy', 'destroyed', 'other'])),
                    models.Q(('kind', 'issue'), ('reason__in', ['treatment', 'samples', 'maintenance', 'other'])),
                    _connector='OR'),
                name='chk_inventory_operations_reason'),
        ),
    ]
