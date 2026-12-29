"""The limits of a working day and a week that were not checked or were written in the code (the audit of 2026-12: HR D2,
LAW-18, HR-C14): the longest day, the shortest weekly rest, when a shift needs a break, and from which hour the evening
before a holiday counts. The one row of settings gets the starting values (9 h, 35 h, a break over 5.5 h and 30 minutes
from 8 h, 18:00); they only warn, so no plan is refused by them, and nothing planned is changed. `rest_rule` gets the
name of what it decides, a rest shorter than the minimum: no value changes. Going back drops the columns."""
import datetime

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0014_scheduling_settings_kept'),
    ]

    operations = [
        migrations.AddField(
            model_name='schedulingsettings',
            name='break_after_minutes',
            field=models.PositiveIntegerField(default=330, validators=[django.core.validators.MaxValueValidator(1440)], verbose_name='A break is needed in a shift longer than (minutes)'),
        ),
        migrations.AddField(
            model_name='schedulingsettings',
            name='holiday_eve_from',
            field=models.TimeField(blank=True, default=datetime.time(18, 0), null=True, verbose_name='The evening before a holiday counts from'),
        ),
        migrations.AddField(
            model_name='schedulingsettings',
            name='long_break_minutes',
            field=models.PositiveSmallIntegerField(default=30, validators=[django.core.validators.MaxValueValidator(240)], verbose_name='The longer break (minutes)'),
        ),
        migrations.AddField(
            model_name='schedulingsettings',
            name='long_day_minutes',
            field=models.PositiveIntegerField(default=480, validators=[django.core.validators.MaxValueValidator(1440)], verbose_name='A longer break is needed from (minutes of work)'),
        ),
        migrations.AddField(
            model_name='schedulingsettings',
            name='max_day_minutes',
            field=models.PositiveIntegerField(default=540, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1440)], verbose_name='Longest working day (minutes)'),
        ),
        migrations.AddField(
            model_name='schedulingsettings',
            name='min_weekly_rest_minutes',
            field=models.PositiveIntegerField(default=2100, validators=[django.core.validators.MaxValueValidator(10080)], verbose_name='Shortest weekly rest (minutes)'),
        ),
        migrations.AlterField(
            model_name='schedulingsettings',
            name='rest_rule',
            field=models.CharField(choices=[('warn', 'Warn'), ('block', 'Block')], default='warn', max_length=5, verbose_name='A rest shorter than the minimum'),
        ),
        migrations.AddConstraint(
            model_name='schedulingsettings',
            constraint=models.CheckConstraint(condition=models.Q(('max_day_minutes__gte', 1), ('max_day_minutes__lte', 1440)), name='chk_scheduling_day'),
        ),
        migrations.AddConstraint(
            model_name='schedulingsettings',
            constraint=models.CheckConstraint(condition=models.Q(('min_weekly_rest_minutes__lte', 10080)), name='chk_scheduling_weekly_rest'),
        ),
        migrations.AddConstraint(
            model_name='schedulingsettings',
            constraint=models.CheckConstraint(condition=models.Q(('break_after_minutes__lte', 1440), ('long_break_minutes__lte', 240), ('long_day_minutes__lte', 1440)), name='chk_scheduling_breaks'),
        ),
    ]
