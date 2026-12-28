"""A site at sea stocked before its fallow is over is asked about (LAW-10): one column, false of every operation written before
it was asked; its check is added NOT VALID and validated after, so the ledger is not locked while it is read (as farm 0080)."""
from django.db import migrations, models

CHECK = models.CheckConstraint(
    condition=models.Q(('fallow_ack', False), ('kind__in', ('input', 'transfer', 'grading')), _connector='OR'),
    name='chk_stock_operations_fallow_ack_on_placing')


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0082_sea_unit_count_said'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockoperation',
            name='fallow_ack',
            field=models.BooleanField(default=False, verbose_name='Stocked before the site’s fallow was over, accepted'),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AddConstraint(model_name='stockoperation', constraint=CHECK)],
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE stock_operations ADD CONSTRAINT chk_stock_operations_fallow_ack_on_placing '
                    "CHECK (NOT fallow_ack OR kind IN ('input', 'transfer', 'grading')) NOT VALID",
                    'ALTER TABLE stock_operations DROP CONSTRAINT chk_stock_operations_fallow_ack_on_placing',
                ),
                migrations.RunSQL(
                    'ALTER TABLE stock_operations VALIDATE CONSTRAINT chk_stock_operations_fallow_ack_on_placing',
                    migrations.RunSQL.noop,
                ),
            ],
        ),
    ]
