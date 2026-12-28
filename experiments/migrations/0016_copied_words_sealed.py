"""What a copy's activity log kept of its source before EXP-5: "Copied from" with the source's number and name, and the
source's hypothesis, notes and design as the first values of the copy, as plain text. The log is opened with the copy: a
lead who rewrote the copy and opened it to everyone opened the confidential source's words with it.

Each such value is sealed with the source, in the shape the code writes now (core.audit.sealed): {'sealed':
[['experiments.Experiment', the source's id]], 'words': the text as it was, 'else': {'msgid': NOT_SHARED}}: read after it, the
words are shown to whoever may read the source, and the others read NOT_SHARED. The first values are found by "Copied from"
in the copy's creation entry; the same words standing in a later entry of the copy (what they were before a change) are
sealed too. A copy whose source cannot be found names UNKNOWN: hidden from whoever has any work hidden. An open source is
sealed all the same: it may be made confidential later. Nothing is added or removed, the words are kept, and a value
already sealed is left as it is.

The log is append-only by a trigger (core/0003): it is set aside for these updates only and set back whatever happened, on
every run, as farm/0066 does and for the reasons written there (steps of their own, the log locked against writers, plain
SQL, a migration that never changes with the code)."""
import json

from django.db import migrations, transaction

# services.NOT_SHARED marks the words for the catalogs; tests/test_migration_copied_words.py holds the two together.
NOT_SHARED = 'It was copied from an experiment that is not shared with you.'
COPIED_FROM, OWN = 'Copied from', ('Hypothesis', 'Notes', 'Design')
UNKNOWN = ['*', '*']


def _pairs(changes):
    """{label: [before, after]} of the labels a copy takes words of its source under."""
    return {label: pair for label in (COPIED_FROM, *OWN) for pair in [changes.get(label)]
            if isinstance(pair, list) and len(pair) == 2}


def plan(cursor):
    """[(entry id, changes as they become)] of every entry of a copy that still holds its source's words as plain text."""
    cursor.execute("SELECT entity_id, changes FROM audit_log WHERE entity_type = 'experiment' AND action = 'create' "
                   'AND changes ? %s ORDER BY created_at, id', [COPIED_FROM])
    found = []
    for entity_id, created in cursor.fetchall():
        created = _pairs(json.loads(created) if isinstance(created, str) else created)
        words = {label: pair[1] for label, pair in created.items() if isinstance(pair[1], str) and pair[1]}
        # words sealed already (a run stopped half-way): the later entries are found by them all the same
        words.update({label: pair[1]['words'] for label, pair in created.items()
                      if isinstance(pair[1], dict) and isinstance(pair[1].get('words'), str)})
        cursor.execute('SELECT copied_from_id FROM experiments WHERE id::text = %s', [entity_id])
        row = cursor.fetchone()
        source = [['experiments.Experiment', str(row[0])]] if row and row[0] else [UNKNOWN]
        cursor.execute("SELECT id, changes FROM audit_log WHERE entity_type = 'experiment' AND entity_id = %s "
                       'ORDER BY created_at, id', [entity_id])
        for pk, changes in cursor.fetchall():
            changes = json.loads(changes) if isinstance(changes, str) else changes
            touched = False
            for label, pair in _pairs(changes).items():
                sealed = [{'sealed': source, 'words': value, 'else': {'msgid': NOT_SHARED}}
                          if isinstance(value, str) and value and value == words.get(label) else value for value in pair]
                if sealed != pair:
                    changes[label], touched = sealed, True
            if touched:
                found.append((str(pk), changes))
    return found


def seal(apps, schema_editor):
    """The trigger is set back on every run, whatever it finds (a run stopped after its updates left the log open)."""
    alias = schema_editor.connection.alias
    try:
        with schema_editor.connection.cursor() as cursor:
            if not plan(cursor):
                return
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('LOCK TABLE audit_log IN SHARE ROW EXCLUSIVE MODE')
            for pk, changes in plan(cursor):
                cursor.execute('UPDATE audit_log SET changes = %s::jsonb WHERE id = %s', [json.dumps(changes), pk])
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
