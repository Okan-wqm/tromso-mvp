"""The default temperature for rations (the owner, 2026-12-01; farm/feeding/ration.py StandIn): what a ration is read at
where no temperature is measured, no temperature profile is in force and the species has no optimum of its own; 10.0 °C
until the platform owner sets another, 0 to 40 °C (a database check). Back, the column goes."""
import django.core.validators
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_field_defaults_read_the_code_clock'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='ration_default_temperature_c',
            field=models.DecimalField(decimal_places=1, default=Decimal('10.0'), max_digits=3, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(40)], verbose_name='Default temperature for rations (°C)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('ration_default_temperature_c__gte', 0), ('ration_default_temperature_c__lte', 40)), name='chk_platform_settings_ration_temperature'),
        ),
    ]
