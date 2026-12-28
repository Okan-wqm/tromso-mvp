"""Limits the code held become the platform owner's settings, each with the value it had (XCK-10): for how many days a
weighing counts for the monthly report, how soon a yearly duty is due soon, how far ahead a recurring task's tasks are made,
by how much an oxygen's two units may disagree, when a unit marked fresh water looks salted, after how many missed
intervals a device is offline. Schema only: the columns' defaults fill the one row. Reversed, the columns go."""
import django.core.validators
import django.db.models.expressions
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0036_feeding_limits'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='device_offline_intervals',
            field=models.PositiveSmallIntegerField(default=3, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(100)], verbose_name='A device is offline after (missed intervals)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='duty_soon_days',
            field=models.PositiveSmallIntegerField(default=60, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)], verbose_name='Yearly duties: due soon this many days before'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='oxygen_tolerance_pct',
            field=models.PositiveSmallIntegerField(default=10, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(100)], verbose_name='Oxygen in mg/L and in % may differ by (%)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='report_weighing_days',
            field=models.PositiveSmallIntegerField(default=30, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)], verbose_name='Monthly report: a weighing counts for (days)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='salted_spread_hours',
            field=models.PositiveSmallIntegerField(default=24, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(720)], verbose_name='Looks salted: the first and last proof more than (hours) apart'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='salted_window_days',
            field=models.PositiveSmallIntegerField(default=7, validators=[django.core.validators.MinValueValidator(2), django.core.validators.MaxValueValidator(31)], verbose_name='Looks salted: proofs of salt within the last (days)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='task_ahead_days',
            field=models.PositiveSmallIntegerField(default=14, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)], verbose_name='Recurring tasks are planned ahead (days)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('report_weighing_days__gte', 1), ('report_weighing_days__lte', 366)), name='chk_platform_settings_report_weighing_days'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('duty_soon_days__gte', 1), ('duty_soon_days__lte', 366)), name='chk_platform_settings_duty_soon_days'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('task_ahead_days__gte', 1), ('task_ahead_days__lte', 366)), name='chk_platform_settings_task_ahead_days'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('oxygen_tolerance_pct__gte', 1), ('oxygen_tolerance_pct__lte', 100)), name='chk_platform_settings_oxygen_tolerance_pct'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('salted_window_days__gte', 2), ('salted_window_days__lte', 31)), name='chk_platform_settings_salted_window_days'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('salted_spread_hours__gte', 1), ('salted_spread_hours__lte', 720)), name='chk_platform_settings_salted_spread_hours'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('device_offline_intervals__gte', 1), ('device_offline_intervals__lte', 100)), name='chk_platform_settings_device_offline_intervals'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('salted_spread_hours__lt', django.db.models.expressions.CombinedExpression(models.F('salted_window_days'), '*', models.Value(24)))), name='chk_platform_settings_salted', violation_error_message='The first and last proof of salt must fit in the window: fewer hours apart than its days hold.'),
        ),
    ]
