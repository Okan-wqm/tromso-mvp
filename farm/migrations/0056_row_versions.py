"""The rows a plan from a past start reads as they were at the end of that day (owner decision 12, as decided after review
1), kept in every version (core.versions, core.operations.KeepVersions): the protocols' and the temperature profiles'
assignment rows, the protocols with their bands and cells, the profiles with their points, the planned harvests and
transports whose fasts the plan reads, and the handling rules that size those fasts (review 2, M4).

The rows already there are known from when they were made (a band or a cell from its protocol's making: the table is
saved whole); a row deleted by then is kept as it was before and after its delete. An assignment row's earlier first
and last days are read from the activity log, by the row's own id (review 2, M5): each update the log keeps of it
names its days before and after, so its versions are cut at those moments with the days it had then; its other values
are the row's now. Where the log says nothing, the row's days now stand for its whole past. Each table's keeping begins
now (core.models.KeptTable), which a plan from a start before it says."""
import json
from collections import defaultdict

from django.db import migrations

from core.operations import KeepVersions, version_triggers

PROTOCOL_MADE = '(SELECT p.created_at FROM feeding_protocols p WHERE p.id = {row}.protocol_id)'
BAND_MADE = ('(SELECT p.created_at FROM feeding_protocols p JOIN feeding_protocol_bands b ON b.protocol_id = p.id '
             'WHERE b.id = {row}.band_id)')
# What the activity log names the assignment rows by (the record types an entry about one carries: the model's English
# name and its label) and the labels of their days (farm/tests/test_migration_row_versions.py holds them to what the
# log writes today). Written here as history is: a later renaming does not change what the log held.
SEEDED = {'protocol_assignments': ('protocol assignment', 'farm.protocolassignment'),
          'temperature_profile_assignments': ('profile assignment', 'farm.temperatureprofileassignment')}
LABELS = {'valid_from': 'From', 'valid_until': 'Until'}
# The tables kept here (core.versions.VERSIONED holds the same list).
KEPT = ('feeding_protocols', 'feeding_protocol_bands', 'feeding_protocol_rates', 'protocol_assignments',
        'temperature_profiles', 'temperature_profile_points', 'temperature_profile_assignments',
        'handling_plan_items', 'handling_rules')


def _days_then(entries, now):
    """[(moment, {column: value})]: the days the row had from each moment on, oldest first, the first from the beginning
    (moment None). `entries`: the log's updates of the row, oldest first; `now`: its days as the row holds them."""
    states, after = [], dict(now)
    for at, changes in reversed(entries):
        before = dict(after)
        for column, label in LABELS.items():
            pair = changes.get(label)
            if isinstance(pair, list) and len(pair) == 2:
                before[column] = pair[0]
        states.append((at, after))
        after = before
    states.append((None, after))
    return list(reversed(states))


def seed_from_log(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        for table, types in SEEDED.items():
            cursor.execute("SELECT entity_id, created_at, changes FROM audit_log WHERE entity_type = ANY(%s) "
                           "AND action = 'update' AND (changes ? %s OR changes ? %s) ORDER BY entity_id, created_at",
                           [list(types), *LABELS.values()])
            logged = defaultdict(list)
            for row_id, at, changes in cursor.fetchall():
                logged[row_id].append((at, changes if isinstance(changes, dict) else json.loads(changes)))
            for row_id, entries in logged.items():
                cursor.execute('SELECT valid_from, valid_to, data FROM core_row_versions WHERE table_name = %s '
                               'AND row_id = %s ORDER BY valid_from', [table, row_id])
                kept = [(since, until, data if isinstance(data, dict) else json.loads(data))
                        for since, until, data in cursor.fetchall()]
                if not kept:
                    continue
                states = _days_then(entries, {column: kept[-1][2].get(column) for column in LABELS})
                moments = [at for at, _state in states if at is not None]
                pieces = []
                for since, until, data in kept:
                    cuts = [since, *(at for at in moments if since < at and (until is None or at < until)), until]
                    for start, end in zip(cuts, cuts[1:]):
                        days = next(state for at, state in reversed(states) if at is None or at <= start)
                        pieces.append((start, end, {**data, **days}))
                cursor.execute('DELETE FROM core_row_versions WHERE table_name = %s AND row_id = %s', [table, row_id])
                for start, end, data in pieces:
                    cursor.execute('INSERT INTO core_row_versions (table_name, row_id, valid_from, valid_to, data) '
                                   'VALUES (%s, %s, %s, %s, %s)', [table, row_id, start, end, json.dumps(data)])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0022_row_versions'),
        ('farm', '0055_weighing_names_its_source'),
    ]

    operations = [
        # the functions and their triggers first (run as their owner, for these tables only), then the rows already there
        *version_triggers(KEPT),
        KeepVersions('feeding_protocols', '{row}.created_at', soft_deleted=True),
        KeepVersions('feeding_protocol_bands', PROTOCOL_MADE),
        KeepVersions('feeding_protocol_rates', BAND_MADE),
        KeepVersions('protocol_assignments', '{row}.created_at', soft_deleted=True),
        KeepVersions('temperature_profiles', '{row}.created_at', soft_deleted=True),
        KeepVersions('temperature_profile_points', '{row}.created_at'),
        KeepVersions('temperature_profile_assignments', '{row}.created_at', soft_deleted=True),
        KeepVersions('handling_plan_items', '{row}.created_at', soft_deleted=True),
        KeepVersions('handling_rules', '{row}.created_at', soft_deleted=True),
        migrations.RunPython(seed_from_log, migrations.RunPython.noop),
    ]
