"""Fish put into water their species is not marked for, accepted by the person (XCK-3): one column, false of every operation
written before it was asked. The check is added NOT VALID and validated after, so the ledger is not locked while it is
read, as the size question's was (farm 0035)."""
from django.db import migrations, models

CHECK = models.CheckConstraint(
    condition=models.Q(('water_type_ack', False), ('kind__in', ('input', 'transfer', 'grading')), _connector='OR'),
    name='chk_stock_operations_water_type_ack_on_placing')


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0074_system_over_max_said'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockoperation',
            name='water_type_ack',
            field=models.BooleanField(default=False, verbose_name='Water the species is not marked for, accepted'),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AddConstraint(model_name='stockoperation', constraint=CHECK)],
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE stock_operations ADD CONSTRAINT chk_stock_operations_water_type_ack_on_placing '
                    "CHECK (NOT water_type_ack OR kind IN ('input', 'transfer', 'grading')) NOT VALID",
                    'ALTER TABLE stock_operations DROP CONSTRAINT chk_stock_operations_water_type_ack_on_placing',
                ),
                migrations.RunSQL(
                    'ALTER TABLE stock_operations VALIDATE CONSTRAINT chk_stock_operations_water_type_ack_on_placing',
                    migrations.RunSQL.noop,
                ),
            ],
        ),
    ]
