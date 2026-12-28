"""The unique number of a batch has its own sentence (EXP-1): a form that met it said "Constraint "%(name)s" is
violated." The state alone: no SQL."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0069_plan_slaughter_day'),
    ]

    operations = [
        migrations.AlterConstraint(
            model_name='batch',
            name='uq_batches_code',
            constraint=models.UniqueConstraint(
                fields=('code',), name='uq_batches_code',
                violation_error_message='This batch number was taken meanwhile: save again for the next one.'),
        ),
    ]
