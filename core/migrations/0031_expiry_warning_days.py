"""The store's expiry warning on the platform settings' one row (plan/medicine-stock/SPEC.md 2.3): how many days before a
lot's expiry the Storage overview lists it as expiring, 30 as the code held it (inventory/read.py), now a setting the farm
changes (CLAUDE.md: no hard-coded limit a farm would want to change). Schema only: the column's default fills the row.
Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0030_platform_ration_temperature_age'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='expiry_warning_days',
            field=models.PositiveSmallIntegerField(default=30, validators=[
                django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)],
                verbose_name='Store: a lot is expiring this many days before its expiry date'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(
                condition=models.Q(('expiry_warning_days__gte', 1), ('expiry_warning_days__lte', 366)),
                name='chk_platform_settings_expiry_warning_days'),
        ),
    ]
