"""The unique number of an experiment has its own sentence (EXP-1): a form that met it said "Constraint "%(name)s" is
violated." The state alone: no SQL."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0014_allocation_deal'),
    ]

    operations = [
        migrations.AlterConstraint(
            model_name='experiment',
            name='uq_experiments_code',
            constraint=models.UniqueConstraint(
                fields=('code',), name='uq_experiments_code',
                violation_error_message='This experiment number was taken meanwhile: save again for the next one.'),
        ),
    ]
