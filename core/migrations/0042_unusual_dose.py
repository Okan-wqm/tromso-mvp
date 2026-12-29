"""How far an amount of medicine may be from what its dose gives before it is asked about (the owner's suggestions, A1;
farm/health/dose.py), on the platform settings' one row: 50 %, as a weight against its estimate. Schema only: the column's default
fills the row. Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0041_cage_max_density'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='unusual_dose_percent',
            field=models.PositiveSmallIntegerField(default=50, validators=[django.core.validators.MinValueValidator(10), django.core.validators.MaxValueValidator(1000)], verbose_name='Ask about an amount of medicine this far from its dose (%)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('unusual_dose_percent__gte', 10), ('unusual_dose_percent__lte', 1000)), name='chk_platform_settings_unusual_dose_percent'),
        ),
    ]
