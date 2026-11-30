"""The five-minute rollup (the sensor-tiers panel's consensus, B.4): `sensors_rollup_5m`, the hour rollup's columns and
rules (sensors 0003: the clean readings only, `quality & 240 = 0`; the messages, their exact sum, lowest, highest, the
last value, the first and last row time, the rows) per channel and five minutes, built from the readings, independent of
the hour rollup.

Why: every chart of a window up to 12.5 days bucketed the readings themselves (the hour rollup starts at buckets of an
hour), and a dense channel's readings lie one to a heap page in the newest chunks: the Tank › Water page of 24 hours took
8.5 s on the development data (the panel's A4). Read from five-minute buckets, a day's and a week's chart took 1.4 to
6.2 ms (A5). sensors/read.py reads it for buckets of 5 minutes up to an hour, and the readings only below 5 minutes
(windows up to 10 hours).

Size: a bucket a channel and five minutes at most, 288 a day; a channel stored by a heartbeat of a minute keeps a fifth of
its readings' rows here, a denser one less (README, Sensors, Storage: measured). It is kept for ever, like the readings.

Like the hour rollup: real time (`materialized_only = false`), made WITH NO DATA, refreshed by a policy every five minutes
over the last 75 days (ending five minutes back), compressed after 90 days, segmented by channel in time order, set
explicitly (sensors 0018: the default changed in TimescaleDB 2.25). The readings older than the policy's window when
this runs (none on a new installation) are rolled up here once, a day into the window: a rollup refreshed over its
newest 75 days shows nothing for an older stretch it never refreshed (checked on 2.17.2 and 2.32.1), and both refreshes
round their windows inward to whole buckets, so ending this one at the window's start left one or two buckets between
them out (the review of 2026-11-29, F1); a refresh twice over a stretch changes nothing. The daily job
`sensors_refresh_late` refreshes both rollups over everything before the policies' window: a refresh touches only the
stretches whose readings changed (a reading written there by hand, a stretch left out), so a day without one costs
nothing, and no stretch of readings stays without its buckets for more than a day. It reached no further than the late
limit only because raw chunks used to be dropped (a refresh over a dropped region empties the rollup there); nothing
drops them now (sensors 0017; sensors/storage.py refuses any job that would). Continuous aggregates cannot be made,
nor refreshed, inside a transaction: not atomic, each statement a step of its own, with its reverse."""
from django.db import migrations

FIVE = """
CREATE MATERIALIZED VIEW sensors_rollup_5m
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT channel_no,
       time_bucket(INTERVAL '5 minutes', ts) AS bucket,
       sum(n)::bigint AS n,
       sum(coalesce(run_sum, value)) AS sum_v,
       min(coalesce(run_min, value)) AS vmin,
       max(coalesce(run_max, value)) AS vmax,
       last(value, ts) AS vlast,
       min(ts) AS first_ts,
       max(ts) AS last_ts,
       count(*) AS rows
FROM sensors_reading
WHERE (quality & 240) = 0
GROUP BY channel_no, time_bucket(INTERVAL '5 minutes', ts)
WITH NO DATA
"""

WINDOW = '75 days'          # the hour rollup's policy window (sensors 0003), the late job's border
COMPRESS = ("ALTER MATERIALIZED VIEW sensors_rollup_5m SET (timescaledb.compress = true, "
            "timescaledb.compress_segmentby = 'channel_no', timescaledb.compress_orderby = 'bucket')")
POLICIES = [
    f"SELECT add_continuous_aggregate_policy('sensors_rollup_5m', start_offset => INTERVAL '{WINDOW}', "
    f"end_offset => INTERVAL '5 minutes', schedule_interval => INTERVAL '5 minutes')",
    "SELECT add_compression_policy('sensors_rollup_5m', compress_after => INTERVAL '90 days')",
]
POLICIES_BACK = [
    "SELECT remove_compression_policy('sensors_rollup_5m', if_exists => true)",
    "SELECT remove_continuous_aggregate_policy('sensors_rollup_5m', if_exists => true)",
]
# The daily job of sensors 0003, for both rollups, over everything before the policies' window (each refresh its own
# transaction: a job's procedure is called outside a transaction block).
LATE_JOB = f"""CREATE OR REPLACE PROCEDURE sensors_refresh_late(job_id integer, config jsonb) LANGUAGE plpgsql AS $$
DECLARE
    rollup text;
BEGIN
    FOREACH rollup IN ARRAY ARRAY['sensors_rollup_5m', 'sensors_rollup_1h'] LOOP
        CALL refresh_continuous_aggregate(rollup::regclass, NULL::timestamptz, now() - INTERVAL '{WINDOW}');
    END LOOP;
END
$$"""
LATE_JOB_BACK = f"""CREATE OR REPLACE PROCEDURE sensors_refresh_late(job_id integer, config jsonb) LANGUAGE plpgsql AS $$
DECLARE
    since timestamptz := now() - make_interval(days => (SELECT late_limit_days + 1 FROM sensors_contract WHERE id = 1));
BEGIN
    IF since < now() - INTERVAL '{WINDOW}' THEN
        CALL refresh_continuous_aggregate('sensors_rollup_1h', since, now() - INTERVAL '{WINDOW}');
    END IF;
END
$$"""
# The readings older than the policy's window, once, a day into it (nothing on a new installation, where it costs
# nothing): the policy's first run starts at the window's start rounded up to a bucket, this ends rounded down.
OVERLAP = '74 days'
HISTORY = f"CALL refresh_continuous_aggregate('sensors_rollup_5m', NULL, now() - INTERVAL '{OVERLAP}')"


class Migration(migrations.Migration):
    atomic = False

    dependencies = [('sensors', '0018_rollup_compressed_per_channel')]

    operations = [
        migrations.RunSQL(FIVE, reverse_sql='DROP MATERIALIZED VIEW IF EXISTS sensors_rollup_5m'),
        migrations.RunSQL(COMPRESS, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(POLICIES[0], reverse_sql=POLICIES_BACK[1]),
        migrations.RunSQL(POLICIES[1], reverse_sql=POLICIES_BACK[0]),
        migrations.RunSQL(LATE_JOB, reverse_sql=LATE_JOB_BACK),
        migrations.RunSQL(HISTORY, reverse_sql=migrations.RunSQL.noop),
    ]
