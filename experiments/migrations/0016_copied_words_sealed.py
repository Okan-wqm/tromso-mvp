"""What a copy's activity log kept of its source before EXP-5: "Copied from" with the source's number and name, and the
source's hypothesis, notes and design as the first values of the copy, as plain text. The log is opened with the copy: a
lead who rewrote the copy and opened it to everyone opened the confidential source's words with it.

Each such value is sealed with the source, in the shape the code writes now (core.audit.sealed): {'sealed':
[['experiments.Experiment', the source's id]], 'words': the text as it was, 'else': {'msgid': NOT_SHARED}}: read after it, the
words are shown to whoever may read the source, and the others read NOT_SHARED. The first values are found by "Copied from"
in the copy's creation entry; the same words standing in a later entry of the copy (what they were before a change) are
sealed too, and so is every hypothesis, note and design written while the copy was not open to everyone (and, before it was
started, its places, which name its groups): a text half rewritten still holds the source's words. What an open copy says is
on its page and stays plain. A source that is a copy itself has its own source's words: they are for who may read both. A
copy whose source cannot be found names UNKNOWN: hidden from whoever has any work hidden. An open source is sealed all the
same: it may be made confidential later. Nothing is added or removed, the words are kept, and a value already sealed is
left as it is.

The entries of a copy's parts (a group, a factor, a level taken out of the design) carry the part's name, the source's, as
their label: they are stamped with the source beside the copy (core.audit.stamp does so now), so who may not read it is
shown none of them.

The log is append-only by a trigger (core/0003): it is set aside for these updates only and set back whatever happened, on
every run, as farm/0066 does and for the reasons written there (steps of their own, the log locked against writers, plain
SQL, a migration that never changes with the code)."""
import json

from django.db import migrations, transaction

# services.NOT_SHARED marks the words for the catalogs; tests/test_migration_copied_words.py holds the two together.
NOT_SHARED = 'It was copied from an experiment that is not shared with you.'
COPIED_FROM, OWN = 'Copied from', ('Hypothesis', 'Notes', 'Design')
AUDIENCE, OPEN = 'Who may read it', 'Everyone who reads experiments'
STATUS, DRAFT, PLACES = 'Status', 'Draft', 'Places'
UNKNOWN = '*'
# {what the log calls a part named after the design: the query of the ids of those of one copy, deleted ones with them}
PARTS = {
    'experiment factor': 'SELECT id FROM experiment_factors WHERE experiment_id = %s',
    'factor level': 'SELECT l.id FROM experiment_levels l JOIN experiment_factors f ON f.id = l.factor_id '
                    'WHERE f.experiment_id = %s',
    'experiment group': 'SELECT id FROM experiment_groups WHERE experiment_id = %s',
    'group level': 'SELECT id FROM experiment_group_levels WHERE experiment_id = %s',
    'replicate': 'SELECT r.id FROM experiment_replicates r JOIN experiment_groups g ON g.id = r.group_id '
                 'WHERE g.experiment_id = %s',
    'experiment placement': 'SELECT u.id FROM experiment_replicate_units u JOIN experiment_replicates r '
                            'ON r.id = u.replicate_id JOIN experiment_groups g ON g.id = r.group_id WHERE g.experiment_id = %s',
    'system booking': 'SELECT s.id FROM experiment_replicate_systems s JOIN experiment_replicates r '
                      'ON r.id = s.replicate_id JOIN experiment_groups g ON g.id = r.group_id WHERE g.experiment_id = %s',
}
LINEAGE = """
    WITH RECURSIVE lineage(id, source, generation) AS (
        SELECT id, copied_from_id, 1 FROM experiments WHERE id::text = %s
        UNION
        SELECT e.id, e.copied_from_id, l.generation + 1 FROM experiments e JOIN lineage l ON e.id = l.source)
    SELECT source::text FROM lineage WHERE source IS NOT NULL ORDER BY generation"""


def _loaded(changes):
    return json.loads(changes) if isinstance(changes, str) else changes


def _pairs(changes):
    """{label: [before, after]} of the labels a copy takes words of its source under."""
    return {label: pair for label in (COPIED_FROM, *OWN, PLACES) for pair in [changes.get(label)]
            if isinstance(pair, list) and len(pair) == 2}


def _said(changes, label):
    """The msgid an entry changed `label` to, or None."""
    pair = changes.get(label)
    return pair[1].get('msgid') if isinstance(pair, list) and len(pair) == 2 and isinstance(pair[1], dict) else None


def _copies(cursor):
    """[(the copy's id, its creation entry's changes, the experiments it came down from: its source first)]"""
    cursor.execute("SELECT entity_id, changes FROM audit_log WHERE entity_type = 'experiment' AND action = 'create' "
                   'AND changes ? %s ORDER BY created_at, id', [COPIED_FROM])
    found = []
    for entity_id, created in cursor.fetchall():
        cursor.execute(LINEAGE, [entity_id])
        found.append((entity_id, _loaded(created), [source for source, in cursor.fetchall()]))
    return found


def _sealed_entries(cursor, entity_id, created, lineage):
    """[(entry id, changes as they become)] of the entries of one copy that hold words of its source as plain text."""
    created = _pairs(created)
    words = {label: pair[1] for label, pair in created.items() if isinstance(pair[1], str) and pair[1]}
    # words sealed already (a run stopped half-way): the later entries are found by them all the same
    words.update({label: pair[1]['words'] for label, pair in created.items()
                  if isinstance(pair[1], dict) and isinstance(pair[1].get('words'), str)})
    names = {label: [['experiments.Experiment', pk] for pk in ids] or [[UNKNOWN, UNKNOWN]]
             for label, ids in ((COPIED_FROM, lineage[:1]), *((label, sorted(lineage)) for label in (*OWN, PLACES)))}
    cursor.execute("SELECT id, changes FROM audit_log WHERE entity_type = 'experiment' AND entity_id = %s "
                   'ORDER BY created_at, id', [entity_id])
    found, closed, draft = [], True, True                                      # a copy starts confidential, and a draft
    for pk, changes in cursor.fetchall():
        changes, touched = _loaded(changes), False
        for label, pair in _pairs(changes).items():
            whole = closed and (label in OWN or label == PLACES and draft)
            sealed = [{'sealed': names[label], 'words': value, 'else': {'msgid': NOT_SHARED}}
                      if isinstance(value, str) and value and (whole or value == words.get(label)) else value for value in pair]
            if sealed != pair:
                changes[label], touched = sealed, True
        if touched:
            found.append((str(pk), changes))
        closed = _said(changes, AUDIENCE) != OPEN if _said(changes, AUDIENCE) else closed
        draft = draft and _said(changes, STATUS) in (None, DRAFT)
    return found


def plan(cursor):
    """([(entry id, changes as they become)], [(entry id, works as they become)]): every entry of a copy that still holds its
    source's words as plain text, and every entry of a part of one that is not stamped with the source."""
    values, stamps = [], []
    for entity_id, created, lineage in _copies(cursor):
        values += _sealed_entries(cursor, entity_id, created, lineage)
        for entity_type, parts in PARTS.items():
            cursor.execute(f'SELECT id, works FROM audit_log WHERE entity_type = %s AND entity_id IN '
                           f'(SELECT p.id::text FROM ({parts}) p) AND NOT works @> %s::varchar[] ORDER BY created_at, id',
                           [entity_type, entity_id, lineage or [UNKNOWN]])
            stamps += [(str(pk), sorted({*works, *(lineage or [UNKNOWN])})) for pk, works in cursor.fetchall()]
    return values, stamps


def seal(apps, schema_editor):
    """The trigger is set back on every run, whatever it finds (a run stopped after its updates left the log open)."""
    alias = schema_editor.connection.alias
    try:
        with schema_editor.connection.cursor() as cursor:
            if not any(plan(cursor)):
                return
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('LOCK TABLE audit_log IN SHARE ROW EXCLUSIVE MODE')
            values, stamps = plan(cursor)
            for pk, changes in values:
                cursor.execute('UPDATE audit_log SET changes = %s::jsonb WHERE id = %s', [json.dumps(changes), pk])
            for pk, works in stamps:
                cursor.execute('UPDATE audit_log SET works = %s::varchar[] WHERE id = %s', [works, pk])
    finally:
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_append_only')


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('experiments', '0015_number_taken_message'),
        ('core', '0031_expiry_warning_days'),
    ]

    # Going back leaves the values sealed: the words are in them (as farm/0066).
    operations = [migrations.RunPython(seal, migrations.RunPython.noop)]
