"""A harvest dated before the withdrawal it was asked about keeps that it was (farm/handling/check.py, `held_today`); the rows that are
there already are read by their course's first day (farm/handling/passed.py)."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0101_treatment_effects'),
    ]

    operations = [
        migrations.AddField(
            model_name='handlingacknowledgement',
            name='dated_before',
            field=models.BooleanField(default=False, verbose_name='Dated before the withdrawal'),
        ),
    ]
