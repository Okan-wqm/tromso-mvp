# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""The store's ledger lines and the takings for treatments are never edited: their operation is voided. The database holds it
(SEC-6, core.operations.WrittenOnce)."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0008_medicine_ordered_for'),
    ]

    operations = [
        WrittenOnce('inventory_lines'),
        WrittenOnce('inventory_treatment_draws'),
    ]
