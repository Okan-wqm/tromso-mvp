"""A clearance's cause of its own for an alarm still open when confidential work began or ended in its place
(alarms/sources.py `hand_over`): it ends there and is raised anew for who keeps the place now. The choice and its check
grow by one value, every row kept; back, they shrink (a row with the new cause would have to go first)."""
from django.db import migrations, models

CAUSES = ['returned', 'event_closed', 'structural', 'limit_removed', 'restored', 'unit_removed', 'merged',
          'device_removed', 'water_origin_set']


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0033_empty_shift_ahead'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='alarmclearance',
            name='chk_alarm_clearances_cause',
        ),
        migrations.AlterField(
            model_name='alarmclearance',
            name='cause',
            field=models.CharField(choices=[('returned', 'Back inside the limit'), ('event_closed', 'The sensor rule no longer holds'), ('structural', 'No fish in the unit any more'), ('limit_removed', 'The water limit was removed'), ('restored', 'Restored'), ('unit_removed', 'The unit was removed'), ('merged', 'Merged into the unit’s one alarm of that level'), ('device_removed', 'The device was removed or deactivated'), ('water_origin_set', 'The unit’s water origin was set'), ('handed_over', 'Confidential work began or ended there: raised anew for whoever keeps it now')], default='returned', max_length=20, verbose_name='Why'),
        ),
        migrations.AddConstraint(
            model_name='alarmclearance',
            constraint=models.CheckConstraint(condition=models.Q(('cause__in', [*CAUSES, 'handed_over'])), name='chk_alarm_clearances_cause'),
        ),
    ]
