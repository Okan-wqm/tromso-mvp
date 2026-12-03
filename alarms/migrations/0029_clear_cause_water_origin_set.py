"""A clearance's cause of its own for the alarm of a unit that looked continuously salted once its water origin is set
(alarms/sources.py `_salted_subjects`; review 11 of water-salinity-followups, R11-5): "The unit's water origin was set",
never "No fish in the unit any more". The choice and its check grow by one value; back, they shrink (a row with the new
cause would have to go first)."""

from django.db import migrations, models

CAUSES = ['returned', 'event_closed', 'structural', 'limit_removed', 'restored', 'unit_removed', 'merged',
          'device_removed']


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0028_oxygen_unevaluated_subjects'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='alarmclearance',
            name='chk_alarm_clearances_cause',
        ),
        migrations.AlterField(
            model_name='alarmclearance',
            name='cause',
            field=models.CharField(choices=[('returned', 'Back inside the limit'), ('event_closed', 'The sensor rule no longer holds'), ('structural', 'No fish in the unit any more'), ('limit_removed', 'The water limit was removed'), ('restored', 'Restored'), ('unit_removed', 'The unit was removed'), ('merged', 'Merged into the unit’s one alarm of that level'), ('device_removed', 'The device was removed or deactivated'), ('water_origin_set', 'The unit’s water origin was set')], default='returned', max_length=20, verbose_name='Why'),
        ),
        migrations.AddConstraint(
            model_name='alarmclearance',
            constraint=models.CheckConstraint(condition=models.Q(('cause__in', [*CAUSES, 'water_origin_set'])), name='chk_alarm_clearances_cause'),
        ),
    ]
