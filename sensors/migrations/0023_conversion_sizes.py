"""The size of a conversion's numbers (ING-7): a channel's unit factor and offset and a calibration's gain and offset are
at most 1e12, and a factor or gain at least 1e-12, in size. Each was only held to be a number, so a factor and a gain of
1e200 made a product that is none: the view the ingest reads its configuration from failed and no device had readings.

No row is changed. A row outside the sizes stops the migration; `manage.py check_pending_constraints` names it before
(docs/ops/upgrade.md, 4b), to be corrected on its page with the release that runs. Going back restores the old checks."""
import sensors.models.channel
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0022_kept_loss_acks'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='calibration',
            name='chk_sensors_calibration_gain',
        ),
        migrations.RemoveConstraint(
            model_name='calibration',
            name='chk_sensors_calibration_offset',
        ),
        migrations.RemoveConstraint(
            model_name='channel',
            name='chk_sensors_channel_unit_factor',
        ),
        migrations.RemoveConstraint(
            model_name='channel',
            name='chk_sensors_channel_unit_offset',
        ),
        migrations.AlterField(
            model_name='calibration',
            name='gain',
            field=models.FloatField(default=1.0, validators=[sensors.models.channel.factor_size], verbose_name='Gain'),
        ),
        migrations.AlterField(
            model_name='calibration',
            name='offset',
            field=models.FloatField(default=0.0, validators=[sensors.models.channel.offset_size], verbose_name='Offset'),
        ),
        migrations.AlterField(
            model_name='channel',
            name='unit_factor',
            field=models.FloatField(default=1.0, validators=[sensors.models.channel.factor_size], verbose_name='Unit factor'),
        ),
        migrations.AlterField(
            model_name='channel',
            name='unit_offset',
            field=models.FloatField(default=0.0, validators=[sensors.models.channel.offset_size], verbose_name='Unit offset'),
        ),
        migrations.AddConstraint(
            model_name='calibration',
            constraint=models.CheckConstraint(condition=models.Q(('gain__gte', -1000000000000.0), ('gain__lte', 1000000000000.0), models.Q(('gain__gte', 1e-12), ('gain__lte', -1e-12), _connector='OR')), name='chk_sensors_calibration_gain', violation_error_message='A number other than 0, from 0.000000000001 to 1,000,000,000,000 in size.'),
        ),
        migrations.AddConstraint(
            model_name='calibration',
            constraint=models.CheckConstraint(condition=models.Q(('offset__gte', -1000000000000.0), ('offset__lte', 1000000000000.0)), name='chk_sensors_calibration_offset', violation_error_message='A number of at most 1,000,000,000,000 in size.'),
        ),
        migrations.AddConstraint(
            model_name='channel',
            constraint=models.CheckConstraint(condition=models.Q(('unit_factor__gte', -1000000000000.0), ('unit_factor__lte', 1000000000000.0), models.Q(('unit_factor__gte', 1e-12), ('unit_factor__lte', -1e-12), _connector='OR')), name='chk_sensors_channel_unit_factor', violation_error_message='A number other than 0, from 0.000000000001 to 1,000,000,000,000 in size.'),
        ),
        migrations.AddConstraint(
            model_name='channel',
            constraint=models.CheckConstraint(condition=models.Q(('unit_offset__gte', -1000000000000.0), ('unit_offset__lte', 1000000000000.0)), name='chk_sensors_channel_unit_offset', violation_error_message='A number of at most 1,000,000,000,000 in size.'),
        ),
    ]
