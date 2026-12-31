"""After how many days a channel's probe is calibrated again (sensors/read.py calibration_days), for the farm to fill in. Schema
only: every channel starts without one, and nothing is said of it. Reversed, the column goes, and what was filled in with it."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0029_broker_secret_files'),
    ]

    operations = [
        migrations.AddField(
            model_name='channel',
            name='calibrate_every_days',
            field=models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(3650)], verbose_name='Calibrate every (days)'),
        ),
        migrations.AddConstraint(
            model_name='channel',
            constraint=models.CheckConstraint(condition=models.Q(('calibrate_every_days__isnull', True), models.Q(('calibrate_every_days__gte', 1), ('calibrate_every_days__lte', 3650)), _connector='OR'), name='chk_sensors_channel_calibrate_every'),
        ),
    ]
