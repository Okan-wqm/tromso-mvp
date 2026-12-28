"""An alarm nobody acknowledged though its last level was told is told to that level again (alarms/engine.py `_repeat`; audit
of 2026-12-26, section D): per severity how long after ("Tell again after", seeded 15 min for critical, 0 = never for
warning, from here on the user's rows of the Alarm severity rules), and a kind of notification with its round. The
notifications already there are the alarm itself or a word about a snooze: round 0, none is touched. The database default
(15) tells again for a row written without it.

Back: refused while an alarm was told again (the notifications are append-only: no older kind says it), else the columns
and the kind go."""
from django.conf import settings
from django.db import migrations, models

SEEDS = {'critical': 15, 'warning': 0}


def seed(apps, schema_editor):
    Policy = apps.get_model('alarms', 'SeverityPolicy')
    for severity, minutes in SEEDS.items():
        Policy.objects.filter(severity=severity).update(repeat_minutes=minutes)


def refuse_repeated(apps, schema_editor):
    found = apps.get_model('alarms', 'Notification').objects.filter(kind='repeated').count()
    if found:
        raise RuntimeError(f'alarms 0031 cannot be reversed: {found} notification(s) told an alarm again, which the alarms '
                           f'before it have no word for, and the notifications are append-only. Restore a backup taken '
                           f'before it instead.')


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0030_clearance_time_index'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='notification',
            name='chk_alarm_notifications_kind',
        ),
        migrations.AddField(
            model_name='notification',
            name='round',
            field=models.PositiveIntegerField(db_default=0, default=0, verbose_name='Told again, time'),
        ),
        migrations.AddField(
            model_name='severitypolicy',
            name='repeat_minutes',
            field=models.PositiveIntegerField(db_default=15, verbose_name='Tell again after (minutes)'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='notification',
            name='kind',
            field=models.CharField(choices=[('alarm', 'The alarm'), ('snoozed', 'The alarm was snoozed'), ('resumed', 'The snooze ended; the alarm is still open'), ('repeated', 'Told again; the alarm is still open')], db_default='alarm', default='alarm', max_length=10, verbose_name='Kind'),
        ),
        migrations.AddConstraint(
            model_name='notification',
            constraint=models.UniqueConstraint(condition=models.Q(('kind', 'repeated')), fields=('alarm', 'recipient', 'channel', 'round'), name='uq_alarm_notifications_round_once'),
        ),
        migrations.AddConstraint(
            model_name='notification',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('kind', 'alarm'), ('round', 0), ('shelve__isnull', True)), models.Q(('kind__in', ['snoozed', 'resumed']), ('round', 0), ('shelve__isnull', False)), models.Q(('kind', 'repeated'), ('round__gte', 1), ('shelve__isnull', True)), _connector='OR'), name='chk_alarm_notifications_kind'),
        ),
        migrations.AddConstraint(
            model_name='severitypolicy',
            constraint=models.CheckConstraint(condition=models.Q(('pk__in', []), models.Q(('repeat_minutes__gte', 1), ('repeat_minutes__lte', 240), ('severity', 'critical')), models.Q(('repeat_minutes__gte', 0), ('repeat_minutes__lte', 1440), ('severity', 'warning')), _connector='OR'), name='chk_alarm_severity_policies_repeat'),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_repeated),
    ]
