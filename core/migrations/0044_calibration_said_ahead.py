"""How many days before its day a probe's calibration is said (sensors/read.py calibration_days), the platform owner's to change:
7, a choice and not a source (a week to plan somebody and buy the buffers). Schema only: the column's default fills the one row.
Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0043_server_lines'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='calibration_soon_days',
            field=models.PositiveSmallIntegerField(default=7, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(90)], verbose_name='A probe’s calibration is said ahead (days)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('calibration_soon_days__gte', 0), ('calibration_soon_days__lte', 90)), name='chk_platform_settings_calibration_soon_days'),
        ),
    ]
