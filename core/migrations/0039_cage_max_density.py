"""The density of salmon and rainbow trout in an open cage, the platform owner's to change, with the law's value (LAW-7;
akvakulturdriftsforskriften § 25: 25 kg/m³). Schema only: the column's default fills the one row. Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0038_sea_site_limits'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='cage_max_density',
            field=models.DecimalField(decimal_places=2, default=25, max_digits=5, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(300)], verbose_name='Salmon and rainbow trout in an open cage, at most (kg/m³)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('cage_max_density__gte', 1), ('cage_max_density__lte', 300)), name='chk_platform_settings_cage_max_density'),
        ),
    ]
