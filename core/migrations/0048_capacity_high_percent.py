"""Above which share of its capacity a unit is nearly full, the platform owner's to set: 80 % until another is set, which is
what the cards held. Schema only: the column's default fills the one row. Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0047_feed_plan_cover_days'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='capacity_high_percent',
            field=models.PositiveSmallIntegerField(default=80, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(100)], verbose_name='A unit is nearly full above this much of its capacity (%)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('capacity_high_percent__gte', 1), ('capacity_high_percent__lte', 100)), name='chk_platform_settings_capacity_high_percent'),
        ),
    ]
