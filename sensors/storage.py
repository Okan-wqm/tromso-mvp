"""How the sensor data is stored, as it must be, read from the database's own catalogue: ONE definition, which the
database check (`sensors.W002`, `manage.py check --database default`), the heartbeat and the go-live stack
(`manage.py sensors_storage --check`) read; and the pilot's week-1 measurement (`manage.py sensors_storage`), which only
reads.

What must hold (the owner's rule of 2026-11-29 and the sensor-tiers panel's consensus, B.1 and B.2):
- nothing deletes sensor data by age: no retention job on the readings or on any rollup of them;
- the readings are compressed per channel, newest first (sensors 0002);
- every rollup of the readings is one of `ROLLUPS` (each is read by `sensors.read`), and each is compressed per channel
  in time order, set explicitly: TimescaleDB 2.25 changed the default to no segmenting at all, and an unsegmented rollup
  read a year's chart 5 to 13 times slower and a month in a 1,000-channel install up to 70 times (the panel's A6)."""
from django.db import connection

READINGS = 'sensors_reading'
# Every continuous aggregate of the readings, finest first (sensors 0003 and 0019; sensors/read.py reads them).
ROLLUPS = ('sensors_rollup_5m', 'sensors_rollup_1h')
SEGMENT_BY, ORDER_BY = 'channel_no', 'bucket'
# timescaledb_information.compression_settings rows (column, segment-by index, order-by index, ascending), by column.
READINGS_COMPRESSION = [('channel_no', 1, None, None), ('ts', None, 1, False)]
ROLLUP_COMPRESSION = [(ORDER_BY, None, 1, True), (SEGMENT_BY, 1, None, None)]
# timescaledb_information.chunk_compression_settings (segment by, order by) of each chunk compressed: a chunk keeps the
# settings it was compressed with, whatever the hypertable says now.
READINGS_CHUNKS = ('channel_no', 'ts DESC')
ROLLUP_CHUNKS = (SEGMENT_BY, ORDER_BY)


def _rows(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def rollups():
    """{view name: (schema, name) of its materialization hypertable}: every continuous aggregate of the readings."""
    return {view: (schema, name) for view, schema, name in _rows(
        'SELECT view_name, materialization_hypertable_schema, materialization_hypertable_name '
        'FROM timescaledb_information.continuous_aggregates WHERE hypertable_name = %s', [READINGS])}


def compression(hypertable):
    """[(column, segment-by index, order-by index, ascending)] of a hypertable's compression, by column; [] when it is
    not compressed."""
    return _rows('SELECT attname, segmentby_column_index, orderby_column_index, orderby_asc '
                 'FROM timescaledb_information.compression_settings WHERE hypertable_name = %s ORDER BY attname',
                 [hypertable])


def chunks_otherwise(relation, settings):
    """The number of the compressed chunks of a hypertable (`relation`, its name as SQL reads it) whose (segment by,
    order by) is not `settings`."""
    return _rows('SELECT count(*) FROM timescaledb_information.chunk_compression_settings '
                 'WHERE hypertable = %s::regclass AND (segmentby, orderby) IS DISTINCT FROM (%s, %s)',
                 [relation, *settings])[0][0]


def problems():
    """[str]: each way the storage is not as it must be (the module's list); [] when it is."""
    found = []
    views = rollups()
    names = [READINGS, *views, *(name for _schema, name in views.values())]
    for name, job in _rows("SELECT hypertable_name, job_id FROM timescaledb_information.jobs "
                           "WHERE proc_name = 'policy_retention' AND hypertable_name = ANY(%s) ORDER BY 1, 2", [names]):
        shown = next((view for view, (_schema, materialized) in views.items() if materialized == name), name)
        found.append(f'a retention job (job {job}) deletes {shown} by age: sensor data is never deleted by age')
    if compression(READINGS) != READINGS_COMPRESSION:
        found.append(f'{READINGS} is not compressed per channel, newest first: {compression(READINGS)}')
    if chunks := chunks_otherwise(READINGS, READINGS_CHUNKS):
        found.append(f'{chunks} compressed chunk(s) of {READINGS} are not compressed per channel, newest first')
    for view in sorted(set(views) - set(ROLLUPS)):
        found.append(f'{view} is a rollup of the readings the code does not know')
    for view in ROLLUPS:
        if view not in views:
            found.append(f'{view} is missing')
            continue
        schema, materialized = views[view]
        if compression(materialized) != ROLLUP_COMPRESSION:
            found.append(f'{view} is not compressed per channel ({SEGMENT_BY}) in time order ({ORDER_BY}): '
                         f'{compression(materialized)}')
        quoted = f'{connection.ops.quote_name(schema)}.{connection.ops.quote_name(materialized)}'
        if chunks := chunks_otherwise(quoted, ROLLUP_CHUNKS):
            found.append(f'{chunks} compressed chunk(s) of {view} are not compressed per channel in time order')
    return found


def rows_per_channel_day(start, end):
    """[(day, channel_no, rows)]: the stored readings (every row, good or bad) per UTC day and channel between start and
    end (whole days at UTC midnight), in that order."""
    return _rows('SELECT time_bucket(INTERVAL \'1 day\', ts) AS day, channel_no, count(*) FROM sensors_reading '
                 'WHERE ts >= %s AND ts < %s GROUP BY 1, 2 ORDER BY 1, 2', [start, end])


def sizes():
    """{name: (bytes, rows)}: the readings' and each rollup's size on disk (TimescaleDB's own count, compressed and not)
    and its rows (the planner's estimate for the readings, which are too many to count; counted for a rollup), and the
    whole database's bytes under the name 'database'."""
    found = {READINGS: _rows("SELECT hypertable_size(%s), approximate_row_count(%s)", [READINGS, READINGS])[0]}
    for view in rollups():
        found[view] = _rows(f'SELECT hypertable_size(%s), (SELECT count(*) FROM {connection.ops.quote_name(view)})',
                            [view])[0]
    found['database'] = (_rows('SELECT pg_database_size(current_database())')[0][0], None)
    return found
