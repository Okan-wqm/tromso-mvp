"""What a person ticked to record a delivery all the same (the correctness audit of 2026-12-26: 5-G2, 5-G4, 5-G10): one from
a blocked or suspended supplier, of an expired lot, of medicated feed without its lot number or expiry.

Schema only: three columns with a constant default and a check that only a delivery has them. Every operation recorded
before keeps its row and reads False in all three: nothing was asked of it, and its log entry stays as it was."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0006_treatment_draws'),
    ]

    operations = [
        migrations.AddField(
            model_name='inventoryoperation',
            name='supplier_ack',
            field=models.BooleanField(default=False, verbose_name='From a blocked or suspended supplier, accepted'),
        ),
        migrations.AddField(
            model_name='inventoryoperation',
            name='expired_ack',
            field=models.BooleanField(default=False, verbose_name='Expired lot, accepted'),
        ),
        migrations.AddField(
            model_name='inventoryoperation',
            name='no_lot_ack',
            field=models.BooleanField(default=False,
                                      verbose_name='Medicated feed without its lot number or expiry, accepted'),
        ),
        migrations.AddConstraint(
            model_name='inventoryoperation',
            constraint=models.CheckConstraint(
                condition=models.Q(('kind', 'receipt'),
                                   models.Q(('expired_ack', False), ('no_lot_ack', False), ('supplier_ack', False)),
                                   _connector='OR'),
                name='chk_inventory_operations_acks_on_receipt'),
        ),
    ]
