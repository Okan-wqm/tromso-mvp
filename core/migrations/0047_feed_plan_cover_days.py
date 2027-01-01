"""How many days from the day it arrives an order of feed is to cover (the feed plan's amount to order), the platform owner's
to set: 30 until another is set. Schema only: the column's default fills the one row. Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0046_share_ending_days'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='feed_plan_cover_days',
            field=models.PositiveSmallIntegerField(default=30, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(365)], verbose_name='Feed plan: an order covers this many days from the day it arrives'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('feed_plan_cover_days__gte', 1), ('feed_plan_cover_days__lte', 365)), name='chk_platform_settings_feed_plan_cover_days'),
        ),
    ]
