"""The late limit is 60 days (the owner's decision of 2026-11-29, the sensor-tiers consensus D.1), and no reading is ever
lost (the owner's rule).

- `sensors_contract.late_limit_days` is 60, its default too. Its CHECK keeps it from 1 to 73 days: a late reading the
  ingest takes (at most L days old) then always arrives inside the rollups' refresh window (75 days, sensors 0003 and
  0019) with a day to spare, L + 1 < W, so the next refresh policy run takes it into both rollups. A limit above 60 is
  set to 60 before the narrower CHECK is added (one already smaller is the farm's and stays); the release's pre-flight
  (`check_pending_constraints`) tries the new CHECK on today's 728 and is told this migration corrects it (`corrects`).
- A dead letter refused as too old (older than the late limit) holds readings: it keeps its whole message, up to the
  largest message the ingest takes (65,536 bytes, sensors-ingest `decode::MAX_PAYLOAD`); every other reason keeps its
  first 4,096 bytes, as before (the ingest writes them so, sensors-ingest `pipeline::holds_readings`).

No contract version: the columns are the same; the ingest reads the limit when it starts. Going back gives the contract
its old range and a limit of 60 back to 728, and the dead letters their 4,096 bytes (a too-old one longer than that
refuses going back: it holds readings)."""
import django.db.models.lookups
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0019_rollup_5m'),
    ]

    # The CHECKs whose breaking rows this migration puts right before it adds them (core check_pending_constraints).
    corrects = {'chk_sensors_contract_late_limit'}

    operations = [
        migrations.RemoveConstraint(model_name='contract', name='chk_sensors_contract_late_limit'),
        migrations.AlterField(
            model_name='contract',
            name='late_limit_days',
            field=models.IntegerField(db_default=60, verbose_name='Late limit (days)'),
        ),
        migrations.RunSQL('UPDATE sensors_contract SET late_limit_days = 60 WHERE id = 1 AND late_limit_days > 60',
                          reverse_sql='UPDATE sensors_contract SET late_limit_days = 728 WHERE id = 1 '
                                      'AND late_limit_days = 60'),
        migrations.AddConstraint(
            model_name='contract',
            constraint=models.CheckConstraint(condition=models.Q(('late_limit_days__gte', 1), ('late_limit_days__lte', 73)), name='chk_sensors_contract_late_limit'),
        ),
        migrations.RemoveConstraint(model_name='deadletter', name='chk_sensors_dead_letter_payload'),
        migrations.AddConstraint(
            model_name='deadletter',
            constraint=models.CheckConstraint(condition=models.Q(django.db.models.lookups.LessThanOrEqual(models.Func(models.F('payload'), function='octet_length', output_field=models.IntegerField()), 4096), models.Q(models.Q(('reason', 'too_old')), django.db.models.lookups.LessThanOrEqual(models.Func(models.F('payload'), function='octet_length', output_field=models.IntegerField()), 65536)), _connector='OR'), name='chk_sensors_dead_letter_payload'),
        ),
    ]
