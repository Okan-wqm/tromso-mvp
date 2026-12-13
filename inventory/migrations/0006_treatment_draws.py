"""Takings for treatments (medicine stock, slice 2; plan/medicine-stock/SPEC.md v2, 2.4, 9.2): the table that links a
taking's operation (an issue for a treatment) to its treatment, one per operation, sealed with the treatment
(inventory/sealing.py). Schema only, with no data step (the 2026-12-13 migration rule): no row exists before it
(inventory/tests/test_migration_treatment_draws.py, on a populated ledger). Back, the table goes."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0066_treatment_medicine_source'),
        ('inventory', '0005_medicine_items'),
    ]

    operations = [
        migrations.CreateModel(
            name='TreatmentDraw',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('operation', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='draw',
                                                   to='inventory.inventoryoperation', verbose_name='Operation')),
                ('treatment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='draws',
                                                to='farm.treatment', verbose_name='Treatment')),
            ],
            options={
                'verbose_name': 'taking for a treatment',
                'verbose_name_plural': 'takings for treatments',
                'db_table': 'inventory_treatment_draws',
                'default_permissions': (),
            },
        ),
    ]
