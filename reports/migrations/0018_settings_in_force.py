"""A filed report keeps the platform owner's settings its figures were worked out by, so that a setting changed later says of
no filed month that it needs a correction. The reports filed until now keep the one the code held, a weighing counting for
30 days (REPORT_RECENT_WEIGHING_DAYS, never another value); what else was in force is not known, and is read as it is now, as
before. Schema only: the column's default fills the rows, which a trigger keeps from being updated (0002). Reversed, the
column goes."""
from django.db import migrations, models

HELD = {'report_weighing_days': 30}


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0037_limits_the_farm_sets'),
        ('reports', '0017_form_on_the_authoritys_site'),
    ]

    operations = [
        migrations.AddField(
            model_name='reportsnapshot', name='rules',
            field=models.JSONField(default=HELD, verbose_name='Settings in force')),
        migrations.AlterField(
            model_name='reportsnapshot', name='rules',
            field=models.JSONField(default=dict, verbose_name='Settings in force')),
    ]
