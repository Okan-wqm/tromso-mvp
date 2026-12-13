"""How old a measured temperature may be and still give a ration (REVIEW-06-08 L8; owner amendment A11 narrowed): past it,
a temperature profile in force gives the ration instead (farm/feeding/ration.py, Policy.basis), and the pages say so.
48 hours until the platform owner sets another, 1 hour to a year (a database check). Back, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0029_feed_plan_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='ration_temperature_max_age_hours',
            field=models.PositiveSmallIntegerField(default=48, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(8760)], verbose_name='A measured temperature gives the ration for (hours)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('ration_temperature_max_age_hours__gte', 1), ('ration_temperature_max_age_hours__lte', 8760)), name='chk_platform_settings_ration_temperature_age'),
        ),
    ]
