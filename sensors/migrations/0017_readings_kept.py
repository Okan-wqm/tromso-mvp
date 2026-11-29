"""Sensor data is never deleted by age (the owner's rule of 2026-11-29; the sensor-tiers panel's consensus, B.1).

- The retention policy sensors 0002 put on the readings (730 days) is removed, on an installation made before this
  migration as on a new one (0002 still adds it, and this removes it in the same run). Run, it deleted every reading
  older than 730 days without a copy (the panel's evidence, sonnet 19).
- The ingest contract's `retention_days`, which promised that drop, goes with its check. The late limit stays as it is,
  728 days at most: it is an owner decision still open (consensus D.1), so neither it nor its range changes here.
- A dead letter `too_old` is a message older than the late limit, said so (it said "older than the raw data is kept").
- The contract's version goes to 2: a change of the contract moves it, and the ingest refuses any other
  (sensors/CONTRACT.md, sensors-ingest/src/config.rs `SCHEMA_VERSION`).

Going back never puts the retention policy back: on any version of the code nothing deletes readings by age. Going back
gives the contract its `retention_days` (730) again, the version 1 and the old words."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0016_broker_lines_plain'),
    ]

    operations = [
        migrations.RunSQL("SELECT remove_retention_policy('sensors_reading', if_exists => true)",
                          reverse_sql=migrations.RunSQL.noop),
        migrations.RemoveConstraint(model_name='contract', name='chk_sensors_contract_late_limit'),
        migrations.RemoveConstraint(model_name='contract', name='chk_sensors_contract_retention'),
        migrations.RemoveField(model_name='contract', name='retention_days'),
        migrations.AddConstraint(
            model_name='contract',
            constraint=models.CheckConstraint(condition=models.Q(('late_limit_days__gte', 1), ('late_limit_days__lte', 728)), name='chk_sensors_contract_late_limit'),
        ),
        migrations.RunSQL('UPDATE sensors_contract SET schema_version = 2 WHERE id = 1',
                          reverse_sql='UPDATE sensors_contract SET schema_version = 1 WHERE id = 1'),
        migrations.AlterField(
            model_name='deadletter',
            name='reason',
            field=models.CharField(choices=[('not_json', 'Not JSON'), ('no_route', 'No device publishes on this topic'), ('no_channel_match', 'No channel of the device matches'), ('missing_time', 'The time is missing'), ('bad_time', 'The time cannot be read'), ('too_old', 'Older than the late limit'), ('missing_value', 'The value is missing'), ('bad_value', 'The value is not a number'), ('oversize', 'The message is too large')], max_length=20, verbose_name='Reason'),
        ),
    ]
