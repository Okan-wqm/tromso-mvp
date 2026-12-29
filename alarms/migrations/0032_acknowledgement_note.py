"""What a person wrote with their acknowledgement of an alarm, and each correction of it (`alarm_acknowledgement_notes`):
append-only by the alarms' trigger function of 0001, as the acknowledgements are. Back: the table goes, and the notes with
it."""

import django.db.models.deletion
from django.db import migrations, models

TABLE = 'alarm_acknowledgement_notes'


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0031_tell_again'),
    ]

    operations = [
        migrations.CreateModel(
            name='AcknowledgementNote',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('note', models.CharField(max_length=300, verbose_name='Note')),
                ('written_at', models.DateTimeField(verbose_name='Written at')),
                ('why', models.CharField(blank=True, max_length=300, verbose_name='Why it is corrected')),
                ('acknowledgement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='notes',
                                                      to='alarms.acknowledgement', verbose_name='Acknowledgement')),
                ('replaces', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                  related_name='replaced_by', to='alarms.acknowledgementnote',
                                                  verbose_name='Corrects')),
            ],
            options={
                'verbose_name': 'alarm acknowledgement note',
                'verbose_name_plural': 'alarm acknowledgement notes',
                'db_table': TABLE,
                'ordering': ['id'],
                'constraints': [
                    models.UniqueConstraint(condition=models.Q(('replaces__isnull', True)), fields=('acknowledgement',),
                                            name='uq_alarm_acknowledgement_notes_first'),
                    models.CheckConstraint(condition=models.Q(('note', ''), _negated=True),
                                           name='chk_alarm_acknowledgement_notes_note'),
                    models.CheckConstraint(condition=models.Q(
                        models.Q(('replaces__isnull', True), ('why', '')),
                        models.Q(('replaces__isnull', False), models.Q(('why', ''), _negated=True)),
                        _connector='OR'), name='chk_alarm_acknowledgement_notes_why'),
                ],
            },
        ),
        migrations.RunSQL(f'CREATE TRIGGER trg_{TABLE}_append_only BEFORE UPDATE OR DELETE ON {TABLE} '
                          'FOR EACH ROW EXECUTE FUNCTION alarms_append_only();',
                          reverse_sql=f'DROP TRIGGER IF EXISTS trg_{TABLE}_append_only ON {TABLE};'),
    ]
