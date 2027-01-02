"""Fish that left the farm inside a medicine withdrawal and turned out to after they had left: the case of each, and what was done about
it (farm/health/cases.py). The harvests and live deliveries a person was asked about when a later record brought them inside, and the
harvests for food that were ticked as inside before the program refused them, get their case here, as found then; the daily check opens
the rest."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from core.operations import WrittenOnce


FOUND = '''
INSERT INTO withdrawal_cases (opened_at, opened_by_id, operation_id, batch_id, source, until, approximate)
SELECT DISTINCT ON (found.operation_id, found.batch_id, found.source) found.*
  FROM (SELECT created_at, created_by_id, harvest_id AS operation_id, batch_id, source, until, approximate
          FROM withdrawal_acknowledgements WHERE harvest_id IS NOT NULL
         UNION ALL
        SELECT operation.created_at, operation.created_by_id, operation.id, ticked.batch_id, ticked.withdrawal_source,
               ticked.withdrawal_until, ticked.withdrawal_approximate
          FROM handling_acknowledgements ticked JOIN stock_operations operation ON operation.id = ticked.operation_id
         WHERE ticked.warning = 'withdrawal' AND operation.kind = 'harvest' AND ticked.batch_id IS NOT NULL
           AND ticked.withdrawal_source <> '') found
  LEFT JOIN harvest_records harvest ON harvest.operation_id = found.operation_id
 WHERE harvest.purpose IS NULL OR harvest.purpose = 'food'
 ORDER BY found.operation_id, found.batch_id, found.source, found.created_at
'''


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0098_prescribed_withdrawal'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='WithdrawalCase',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('opened_at', models.DateTimeField(auto_now_add=True, verbose_name='Found at')),
                ('source', models.CharField(max_length=80, verbose_name='Withdrawal of')),
                ('until', models.DateField(blank=True, null=True, verbose_name='Withdrawal until')),
                ('approximate', models.BooleanField(default=False, verbose_name='Withdrawal end estimated')),
                ('batch', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='farm.batch', verbose_name='Batch')),
                ('opened_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Found by')),
                ('operation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='withdrawal_cases', to='farm.stockoperation', verbose_name='Harvest or live delivery')),
            ],
            options={
                'verbose_name': 'harvest found inside a withdrawal',
                'verbose_name_plural': 'harvests found inside a withdrawal',
                'db_table': 'withdrawal_cases',
                'ordering': ['id'],
                'constraints': [models.UniqueConstraint(fields=('operation', 'batch', 'source'), name='uq_withdrawal_cases_once')],
            },
        ),
        migrations.CreateModel(
            name='WithdrawalCaseStep',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Recorded at')),
                ('receiver_told', models.CharField(blank=True, max_length=200, verbose_name='Told at the slaughterhouse or the receiver')),
                ('receiver_told_at', models.DateTimeField(blank=True, null=True, verbose_name='Slaughterhouse or receiver told at')),
                ('vet_told', models.CharField(blank=True, max_length=200, verbose_name='Vet told')),
                ('vet_told_at', models.DateTimeField(blank=True, null=True, verbose_name='Vet told at')),
                ('authority_told', models.CharField(blank=True, max_length=200, verbose_name='Told at Mattilsynet')),
                ('authority_told_at', models.DateTimeField(blank=True, null=True, verbose_name='Mattilsynet told at')),
                ('not_told', models.CharField(blank=True, max_length=500, verbose_name='Who was not told, and why')),
                ('outcome', models.CharField(blank=True, choices=[('stopped', 'Held back: none went to food'), ('recalled', 'Called back from the market'), ('to_food', 'Went to food'), ('held', 'Alive at the receiver, who holds them until the withdrawal has ended'), ('other', 'Something else')], max_length=10, verbose_name='What became of the fish')),
                ('note', models.CharField(blank=True, max_length=500, verbose_name='Note')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Recorded by')),
                ('operation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='withdrawal_case_steps', to='farm.stockoperation', verbose_name='Harvest or live delivery')),
            ],
            options={
                'verbose_name': 'what was done about a harvest inside a withdrawal',
                'verbose_name_plural': 'what was done about harvests inside a withdrawal',
                'db_table': 'withdrawal_case_steps',
                'ordering': ['id'],
                'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('receiver_told', ''), ('receiver_told_at__isnull', True)), models.Q(models.Q(('receiver_told', ''), _negated=True), ('receiver_told_at__isnull', False)), _connector='OR'), name='chk_withdrawal_case_steps_receiver_told', violation_error_message='Say who was told and when: both or neither.'), models.CheckConstraint(condition=models.Q(models.Q(('vet_told', ''), ('vet_told_at__isnull', True)), models.Q(models.Q(('vet_told', ''), _negated=True), ('vet_told_at__isnull', False)), _connector='OR'), name='chk_withdrawal_case_steps_vet_told', violation_error_message='Say who was told and when: both or neither.'), models.CheckConstraint(condition=models.Q(models.Q(('authority_told', ''), ('authority_told_at__isnull', True)), models.Q(models.Q(('authority_told', ''), _negated=True), ('authority_told_at__isnull', False)), _connector='OR'), name='chk_withdrawal_case_steps_authority_told', violation_error_message='Say who was told and when: both or neither.'), models.CheckConstraint(condition=models.Q(('outcome', ''), ('outcome__in', ['stopped', 'recalled', 'to_food', 'held', 'other']), _connector='OR'), name='chk_withdrawal_case_steps_outcome'), models.CheckConstraint(condition=models.Q(models.Q(('outcome', 'other'), _negated=True), models.Q(('note', ''), _negated=True), _connector='OR'), name='chk_withdrawal_case_steps_other', violation_error_message='Say what became of them.'), models.CheckConstraint(condition=models.Q(('authority_told', ''), ('not_told', ''), ('note', ''), ('outcome', ''), ('receiver_told', ''), ('vet_told', ''), _negated=True), name='chk_withdrawal_case_steps_says', violation_error_message='Say who was told, or what became of the fish.')],
            },
        ),
        migrations.RunSQL(FOUND, migrations.RunSQL.noop),
        WrittenOnce('withdrawal_cases'),
        WrittenOnce('withdrawal_case_steps'),
    ]
