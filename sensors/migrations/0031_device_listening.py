"""The message a device sends, while somebody listens to it (sensors/heard.py, "Listen for ten minutes" on its form).

- `sensors_device_listening`: one row per device somebody listened to: until when (`until`, Django's), and the newest
  message that came before then (its first 4096 bytes, its whole size and when it came: the ingest's). A table of its own,
  not columns of `sensors_device_state`: that row is written again with every batch, and would carry the message with it
  every time until the housekeeping removed it. The housekeeping deletes a row a day after its listening ended.
- The view gets `listen_until` as its last column, and a change of `until` moves the configuration's epoch: the ingest
  learns it as it learns any change of its configuration. What the ingest writes there moves nothing.
- The ingest may read the device and `until` of it and write the message's three columns, nothing else.
- The contract's version goes to 4 (sensors/CONTRACT.md, sensors-ingest/src/config.rs `SCHEMA_VERSION`): an ingest of
  another version refuses it.

Going back drops the table and the column and gives the contract the version 3."""
import importlib

import django.db.models.lookups
from django.db import migrations, models

FIRST = importlib.import_module('sensors.migrations.0001_config')
BEFORE = importlib.import_module('sensors.migrations.0006_ingest_requests').VIEW
# The view of 0006 with until when somebody listens to the device as the last column (a view keeps its columns' order).
VIEW = BEFORE.replace('       d.is_simulated\n', '       d.is_simulated,\n       l.until AS listen_until\n').replace(
    'LEFT JOIN epochs e ON e.channel_id = ch.id\n',
    'LEFT JOIN epochs e ON e.channel_id = ch.id\nLEFT JOIN sensors_device_listening l ON l.device_id = d.id\n')
assert 'l.until AS listen_until' in VIEW and 'sensors_device_listening l' in VIEW
VIEW_BACK = [FIRST.DROP_VIEW, BEFORE, *FIRST.GRANTS[1:2]]
TRIGGER = ('CREATE TRIGGER trg_sensors_config_changed AFTER INSERT OR UPDATE OF until ON sensors_device_listening '
           'FOR EACH STATEMENT EXECUTE FUNCTION sensors_config_changed()')
GRANT = (f'GRANT SELECT (device_id, until), UPDATE (payload, payload_len, received_at) ON sensors_device_listening '
         f'TO {FIRST.ROLE}')


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0030_calibrate_every'),
    ]

    operations = [
        migrations.CreateModel(
            name='DeviceListening',
            fields=[
                ('device_id', models.UUIDField(primary_key=True, serialize=False, verbose_name='Device')),
                ('until', models.DateTimeField(verbose_name='Listened to until')),
                ('payload', models.BinaryField(null=True, verbose_name='Payload')),
                ('payload_len', models.IntegerField(null=True, verbose_name='Payload size (bytes)')),
                ('received_at', models.DateTimeField(null=True, verbose_name='Received at')),
            ],
            options={
                'verbose_name': 'listening to a device',
                'verbose_name_plural': 'listening to devices',
                'db_table': 'sensors_device_listening',
                'default_permissions': (),
                'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('payload__isnull', True), ('payload_len__isnull', True), ('received_at__isnull', True)), models.Q(('payload__isnull', False), ('payload_len__isnull', False), ('received_at__isnull', False), ('received_at__lt', models.F('until'))), _connector='OR'), name='chk_sensors_device_listening_message'), models.CheckConstraint(condition=django.db.models.lookups.LessThanOrEqual(models.Func(models.F('payload'), function='octet_length', output_field=models.IntegerField()), 4096), name='chk_sensors_device_listening_payload'), models.CheckConstraint(condition=django.db.models.lookups.GreaterThanOrEqual(models.F('payload_len'), models.Func(models.F('payload'), function='octet_length', output_field=models.IntegerField())), name='chk_sensors_device_listening_len')],
            },
        ),
        migrations.RunSQL([GRANT, TRIGGER], reverse_sql=migrations.RunSQL.noop),        # both go with the table
        migrations.RunSQL([VIEW, *FIRST.GRANTS[1:2]], reverse_sql=VIEW_BACK),
        migrations.RunSQL('UPDATE sensors_contract SET schema_version = 4 WHERE id = 1',
                          reverse_sql='UPDATE sensors_contract SET schema_version = 3 WHERE id = 1'),
    ]
