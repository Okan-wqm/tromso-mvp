"""The hour rollup is compressed per channel in time order, said explicitly (the sensor-tiers panel's consensus, B.2).

Sensors 0003 switched its compression on with no settings of its own, so TimescaleDB's default chose them: segmented by
channel before release 2.25 (the development database has that), not segmented at all since (a new installation on
2.32.1 has that; TimescaleDB's own words: the data is "ordered by the time_bucket column followed by the remaining GROUP BY
columns" and "is not segmented"). Unsegmented, a year's chart read 5 to 13 times slower and a month of a 1,000-channel
installation up to 70 times (the panel's A6, measured by all three). Here the settings are set, segment by `channel_no`,
order by `bucket`, whatever the release.

A chunk keeps the settings it was compressed with (2.32.1 says so: "updated compression settings will only apply to
future compressions"), so the hour chunks already compressed are decompressed first and compressed again after, in the
same transaction: none is left on the old settings, and none is left uncompressed. On an installation with no compressed
hour chunk (all of them until 90 days after the first reading) that is nothing. sensors/storage.py checks both, the
hypertable's settings and every compressed chunk's (`sensors.W002`, `manage.py sensors_storage --check`).

Going back leaves the settings as they are: they are what the code reads best, on any version."""
from django.db import migrations

COMPRESS_PER_CHANNEL = """
DO $$
DECLARE
    chunk regclass;
    compressed regclass[];
BEGIN
    SELECT coalesce(array_agg(format('%I.%I', k.chunk_schema, k.chunk_name)::regclass), '{}') INTO compressed
    FROM timescaledb_information.chunks k JOIN timescaledb_information.continuous_aggregates c
      ON k.hypertable_schema = c.materialization_hypertable_schema
     AND k.hypertable_name = c.materialization_hypertable_name
    WHERE c.view_name = 'sensors_rollup_1h' AND k.is_compressed;
    FOREACH chunk IN ARRAY compressed LOOP
        PERFORM decompress_chunk(chunk);
    END LOOP;
    ALTER MATERIALIZED VIEW sensors_rollup_1h SET (timescaledb.compress = true,
        timescaledb.compress_segmentby = 'channel_no', timescaledb.compress_orderby = 'bucket');
    FOREACH chunk IN ARRAY compressed LOOP
        PERFORM compress_chunk(chunk);
    END LOOP;
END
$$
"""


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0017_readings_kept'),
    ]

    operations = [
        migrations.RunSQL(COMPRESS_PER_CHANNEL, reverse_sql=migrations.RunSQL.noop),
    ]
