"""How the sensor data is stored, as it must be, read from the database's own catalogue: ONE definition, which the
database check (`sensors.W002`, `manage.py check --database default`), the heartbeat and the go-live stack
(`manage.py sensors_storage --check`) read; and the pilot's week-1 measurement (`manage.py sensors_storage`), which only
reads.

What must hold (the owner's rule of 2026-11-29, no reading is ever lost, and the sensor-tiers panel's consensus, B.1 and
B.2):
- nothing deletes sensor data by age: no retention job on the readings or on any rollup of them, and no job of any kind
  whose procedure calls `drop_chunks` (a dropped region is gone, and a later refresh over it empties the rollups there);
- the jobs that keep the rollups whole are there: each rollup's refresh policy over the window the late limit is held
  inside (`REFRESH_WINDOW_DAYS`, L + 1 < W), the daily job that refreshes everything before it
  (`sensors_refresh_late`), and the compression policies of the readings and of each rollup;
- the readings are compressed per channel, newest first (sensors 0002);
- the rollups are exactly the ones the code reads (`sensors.read.ROLLUPS`, the one list; a rollup of a rollup is one it
  does not know), each compressed per channel in time order, set explicitly: TimescaleDB 2.25 changed the default to no
  segmenting at all, and an unsegmented rollup read a year's chart 5 to 13 times slower and a month in a 1,000-channel
  install up to 70 times (the panel's A6). A chunk keeps the settings it was compressed with: each compressed chunk is
  checked too.
The jobs must also not have failed their last run (`job_stats`), not be switched off (`alter_job(scheduled => false)`),
and not run less often than the migration that made each set it (`EVERY`): a refresh policy or the daily job that fails
every day, never runs or runs once a year leaves the rollups behind as silently as a missing one.
The dead letters are not a job's: Django deletes those older than 90 days (`manage.py sensors_housekeeping`), never one
refused as too old, which holds readings; this module reads the database's jobs and catalogue only.
What it cannot see (README, Sensors, Storage): a job that calls a function that calls `drop_chunks` (one level away),
a job or a person that DELETEs readings by age, a host cron or `pg_cron` doing either; and it matches the daily job by
its name, not its body."""
import json
from datetime import timedelta

from django.db import connection

from .models.runtime import REFRESH_WINDOW_DAYS
from .read import ROLLUPS as TIERS

READINGS = 'sensors_reading'
# Every continuous aggregate of the readings, finest first: the ones sensors/read.py reads (sensors 0019 and 0003).
ROLLUPS = tuple(view for view, _width in sorted(TIERS.values(), key=lambda tier: tier[1]))
LATE_JOB = 'sensors_refresh_late'
# How often each job of ours runs, as its migration set it (sensors 0002, 0003 and 0019): a rollup's refresh once in its own
# bucket's width, the compressions TimescaleDB's own half a day, the daily job once a day. A farm may run one more often.
COMPRESSION_EVERY, LATE_EVERY = timedelta(hours=12), timedelta(days=1)
EVERY = {('policy_compression', READINGS): COMPRESSION_EVERY, (LATE_JOB, ''): LATE_EVERY}
for _view, _width in sorted(TIERS.values(), key=lambda tier: tier[1]):
    EVERY |= {('policy_refresh_continuous_aggregate', _view): _width, ('policy_compression', _view): COMPRESSION_EVERY}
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
    """{view name: (schema, name) of its materialization hypertable}: every continuous aggregate of the readings, and of
    those, at any depth (a rollup of a rollup)."""
    found, names = {}, [READINGS]
    while True:
        more = {view: (schema, name) for view, schema, name in _rows(
            'SELECT view_name, materialization_hypertable_schema, materialization_hypertable_name '
            'FROM timescaledb_information.continuous_aggregates WHERE hypertable_name = ANY(%s)', [names])
            if view not in found}
        if not more:
            return found
        found.update(more)
        names = [*names, *more, *(name for _schema, name in more.values())]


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


def jobs():
    """[(job id, procedure, hypertable or '', its config, whether its procedure's source calls drop_chunks, whether it is
    switched on, how often it runs)]: every job of the database, those switched off too."""
    return [(job, proc, table, json.loads(config), drops, on, every) for job, proc, table, config, drops, on, every in _rows(
        "SELECT j.job_id, j.proc_name, coalesce(j.hypertable_name, ''), coalesce(j.config, '{}'::jsonb)::text, "
        "coalesce((SELECT bool_or(p.prosrc ILIKE '%%drop_chunks%%') FROM pg_proc p "
        'JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = j.proc_schema '
        'AND p.proname = j.proc_name), false), j.scheduled, j.schedule_interval '
        'FROM timescaledb_information.jobs j ORDER BY j.job_id')]


def failed_jobs(job_ids):
    """[(job id, when its last run started)] of the jobs of `job_ids` whose last run failed."""
    return _rows("SELECT job_id, last_run_started_at FROM timescaledb_information.job_stats "
                 "WHERE job_id = ANY(%s) AND last_run_status = 'Failed' ORDER BY job_id", [job_ids])


def problems():
    """[str]: each way the storage is not as it must be (the module's list); [] when it is."""
    found = []
    views = rollups()
    known = [view for view in ROLLUPS if view in views]
    # A rollup's job is listed under its view's name since TimescaleDB 2.25, under its materialization's before.
    names = {READINGS: READINGS, **{view: view for view in views},
             **{materialized: view for view, (_schema, materialized) in views.items()}}
    scheduled = jobs()
    for job, proc, table, _config, drops, _on, _every in scheduled:
        if proc == 'policy_retention' and table in names:
            found.append(f'a retention job (job {job}) deletes {names[table]} by age: sensor data is never deleted by '
                         f'age')
        elif drops and proc != 'policy_retention':
            found.append(f'job {job} ({proc}) calls drop_chunks: no job may drop readings or their rollups')
    have = {(proc, names[table]) for _job, proc, table, *_rest in scheduled if table in names}
    wanted = [(proc, table) for proc, table in EVERY if proc != LATE_JOB and (table == READINGS or table in known)]
    for proc, table in wanted:
        if (proc, table) not in have:
            found.append(f'{table} has no {proc} job')
    if not any(proc == LATE_JOB for _job, proc, *_rest in scheduled):
        found.append(f'the daily job {LATE_JOB} is missing: readings written before the refresh window would not reach '
                     f'the rollups')
    # A job that is there but fails, is switched off or runs too seldom: the rollups (or the compression) fall behind as
    # silently as without it.
    watched = {}
    for job, proc, table, _config, _drops, on, every in scheduled:
        table = '' if proc == LATE_JOB else names.get(table)
        if (proc, table) not in EVERY:
            continue
        watched[job] = f'job {job} ({proc}{" of " + table if table else ""})'
        if not on:
            found.append(f'{watched[job]} is switched off: as the owner, SELECT alter_job({job}, scheduled => true)')
        if every > EVERY[proc, table]:
            found.append(f'{watched[job]} runs every {every}, not every {EVERY[proc, table]} as it was made: as the owner, '
                         f"SELECT alter_job({job}, schedule_interval => INTERVAL '{EVERY[proc, table]}')")
    for job, at in failed_jobs(list(watched)):
        found.append(f'{watched[job]} failed its last run ({at:%Y-%m-%d %H:%M} UTC): timescaledb_information.job_errors says '
                     f'why')
    window = f'{REFRESH_WINDOW_DAYS} days'
    for _job, proc, table, config, *_rest in scheduled:
        if proc == 'policy_refresh_continuous_aggregate' and names.get(table) in known \
                and config.get('start_offset') != window:
            found.append(f'{names[table]} refreshes over {config.get("start_offset")}, not the {window} the late limit '
                         f'is held inside')
    late = _rows('SELECT late_limit_days FROM sensors_contract WHERE id = 1')
    if late and not late[0][0] + 1 < REFRESH_WINDOW_DAYS:
        found.append(f"the late limit ({late[0][0]} days) does not end a day inside the rollups' refresh window "
                     f'({window}): a late reading could miss them')
    if compression(READINGS) != READINGS_COMPRESSION:
        found.append(f'{READINGS} is not compressed per channel, newest first: {compression(READINGS)}')
    if chunks := chunks_otherwise(READINGS, READINGS_CHUNKS):
        found.append(f'{chunks} compressed chunk(s) of {READINGS} are not compressed per channel, newest first')
    for view in sorted(set(views) - set(ROLLUPS)):
        found.append(f'{view} is a rollup the code does not know')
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
    and its rows (the planner's estimate for the readings, which are too many to count; counted for a rollup through its
    view, a whole scan: fine for the week-1 measurement a person runs, not for anything run often), and the whole
    database's bytes under the name 'database'."""
    found = {READINGS: _rows("SELECT hypertable_size(%s), approximate_row_count(%s)", [READINGS, READINGS])[0]}
    for view in rollups():
        found[view] = _rows(f'SELECT hypertable_size(%s), (SELECT count(*) FROM {connection.ops.quote_name(view)})',
                            [view])[0]
    found['database'] = (_rows('SELECT pg_database_size(current_database())')[0][0], None)
    return found


def too_old_since(since):
    """[(device code, topic, letters, the newest's receipt)]: the dead letters refused as too old received at or after
    `since` (their `last_at`), counted per device and topic (a device's code is '' when no device matched). One letter
    is one distinct message, however often it came; its `count` runs since its `first_at`, maybe days ago, so it is
    not summed. Each holds readings the ingest did not store (a device clock reset to an old date, a backlog replayed
    past the late limit): the heartbeat says them (`manage.py sensors_storage --too-old`)."""
    return _rows("SELECT coalesce(d.code, ''), l.topic, count(*), max(l.last_at) "
                 'FROM sensors_dead_letter l LEFT JOIN sensors_device d ON d.id = l.device_id '
                 "WHERE l.reason = 'too_old' AND l.last_at >= %s GROUP BY 1, 2 ORDER BY 1, 2", [since])
