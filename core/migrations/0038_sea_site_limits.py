"""Two limits of the sites at sea, the platform owner's to change, each with the law's value (LAW-9, LAW-10): the fish one
production unit holds (akvakulturdriftsforskriften § 47a) and the months a site stands fallow after a production cycle (§ 40).
Schema only: the columns' defaults fill the one row. Reversed, the columns go."""
import django.core.validators
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0037_limits_the_farm_sets'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='fallow_months',
            field=models.PositiveSmallIntegerField(default=2, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(24)], verbose_name='A site at sea stands fallow after a production cycle for (months)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='sea_unit_max_fish',
            field=models.PositiveIntegerField(default=200000, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(10000000)], verbose_name='Fish in one production unit at sea, at most'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('sea_unit_max_fish__gte', 1), ('sea_unit_max_fish__lte', 10000000)), name='chk_platform_settings_sea_unit_max_fish'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('fallow_months__gte', 1), ('fallow_months__lte', 24)), name='chk_platform_settings_fallow_months'),
        ),
    ]
