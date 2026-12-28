"""How many days ahead the pages say that nobody is on shift whom an alarm rule counts on (alarms/read.py empty_shifts): per
severity, seeded 7 for critical and 0 = never for warning, from here on the user's rows of the Alarm severity rules. The
database default (7) looks ahead for a row written without it. Back: the column goes, nothing else is touched."""
import django.core.validators
from django.db import migrations, models

SEEDS = {'critical': 7, 'warning': 0}


def seed(apps, schema_editor):
    Policy = apps.get_model('alarms', 'SeverityPolicy')
    for severity, days in SEEDS.items():
        Policy.objects.filter(severity=severity).update(shift_ahead_days=days)


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0032_acknowledgement_note'),
    ]

    operations = [
        migrations.AddField(
            model_name='severitypolicy',
            name='shift_ahead_days',
            field=models.PositiveSmallIntegerField(db_default=7, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(28)], verbose_name='Warn of an empty shift ahead (days)'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='severitypolicy',
            constraint=models.CheckConstraint(condition=models.Q(('shift_ahead_days__gte', 0), ('shift_ahead_days__lte', 28)), name='chk_alarm_severity_policies_shift_ahead'),
        ),
    ]
