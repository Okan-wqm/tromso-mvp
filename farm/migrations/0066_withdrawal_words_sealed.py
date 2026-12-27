"""The withdrawal and fast warnings a person went on past, as the activity log kept them before core-fixes-6a-2 (B1; REVIEW-1
of core-fixes-6a, M2; 12c-G2's stored half): one plain text, as its writer saw it, under "Handling warnings acknowledged"
(a stock operation's, a treatment's) or "Withdrawal warnings acknowledged" (the record a guarded write changed). X's
member's words named X's course and its tank, and everyone the entry was shown to read them: the activity log's right,
or the record's History tab.

Each such value is sealed with the records it is about, found through the acknowledgements stored with it (their
withdrawal's source, a treatment or a medicated feeding, the batch held, a harvest a later write brought inside a
withdrawal, and a fast's feeding), in the shape the code writes now
(core.audit.sealed): {'sealed': [[model label, pk], ...], 'words': the text as it was, 'else': {'msgid': SEALED_WORDS}}.
Read after it, the words are shown to whoever may read every one of those records, and the others read SEALED_WORDS. A
value whose acknowledgements cannot be found names UNKNOWN: hidden from whoever has any work hidden. The words are kept,
nothing is added or removed, and a value already sealed (written by the code now) is left as it is.

The log is append-only by a trigger (core/0003): it is set aside for these updates only, in a transaction of its own
before them, and set back in one of its own after them, whatever happened (a schema step never follows a write in one
transaction: the 2026-12-13 rule; the migration is not atomic). Between the two, the updates hold the log locked against
writers (SHARE ROW EXCLUSIVE); a run stopped half-way is not recorded as applied, and running it again sets the trigger
back. Written in SQL: the log's columns and the acknowledgements' are the database's now, whatever the migration state
says, and the migration must never change with the code (as core/migrations/_private.py). The trigger is set back on
every run, also one that finds nothing to seal (a run stopped before it set it back left the log open)."""
import json

from django.db import migrations, transaction

LABELS = ('Handling warnings acknowledged', 'Withdrawal warnings acknowledged')
# Said to a reader who may not read every record the words name (farm.health.withdrawal.SEALED_WARNINGS marks it for
# the catalogs; farm/tests/test_migration_withdrawal_words.py holds the two together).
SEALED_WORDS = 'These warnings name confidential work that is not shared with you.'
SOURCES = {'treatment': 'farm.Treatment', 'feeding': 'farm.FeedingRecord'}
UNKNOWN = ['*', '*']
# The log's names of the records a handling acknowledgement belongs to (farm.HandlingAcknowledgement: one or the other).
OPERATION, TREATMENT = 'stock operation', 'treatment'


def _refs(cursor, entity_type, entity_id):
    """[[model label, pk]] of the records the acknowledgements of one record name: their withdrawals' sources, the
    batches held, the harvests or live deliveries a later write brought inside a withdrawal, a fast's feeding."""
    found = set()
    cursor.execute('SELECT source, batch_id, harvest_id FROM withdrawal_acknowledgements WHERE record_type = %s '
                   'AND record_id = %s', [entity_type, entity_id])
    rows = [(source, batch, harvest, None) for source, batch, harvest in cursor.fetchall()]
    column = {OPERATION: 'operation_id', TREATMENT: 'treatment_id'}.get(entity_type)
    if column is not None:
        cursor.execute(f'SELECT withdrawal_source, batch_id, feeding_id FROM handling_acknowledgements '
                       f'WHERE {column}::text = %s', [entity_id])
        rows += [(source, batch, None, feeding) for source, batch, feeding in cursor.fetchall()]
    for source, batch, harvest, feeding in rows:
        if source:
            kind, _sep, pk = source.partition(':')
            found.add((SOURCES[kind], pk) if kind in SOURCES and pk else tuple(UNKNOWN))
        for label, pk in (('farm.Batch', batch), ('farm.StockOperation', harvest), ('farm.FeedingRecord', feeding)):
            if pk is not None:
                found.add((label, str(pk)))
    return [list(pair) for pair in sorted(found)] or [UNKNOWN]


def plan(cursor):
    """[(entry id, changes as they become)] of every entry holding a plain value under LABELS."""
    cursor.execute('SELECT id, entity_type, entity_id, changes FROM audit_log WHERE changes ?| %s::text[] '
                   'ORDER BY created_at, id', [list(LABELS)])
    found = []
    for pk, entity_type, entity_id, changes in cursor.fetchall():
        changes = json.loads(changes) if isinstance(changes, str) else changes
        touched = False
        for label in LABELS:
            pair = changes.get(label)
            if isinstance(pair, list) and len(pair) == 2 and isinstance(pair[1], str):
                changes[label] = [pair[0], {'sealed': _refs(cursor, entity_type, entity_id), 'words': pair[1],
                                            'else': {'msgid': SEALED_WORDS}}]
                touched = True
        if touched:
            found.append((str(pk), changes))
    return found


def seal(apps, schema_editor):
    """The trigger is set back on every run, whatever it finds: a run stopped after its updates and before that left the
    log open to edits, and the next run found nothing left to seal."""
    alias = schema_editor.connection.alias
    try:
        with schema_editor.connection.cursor() as cursor:
            if not plan(cursor):
                return
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            # writers wait from here to the commit, and this waits for the writers under way (core/_private.py, R4)
            cursor.execute('LOCK TABLE audit_log IN SHARE ROW EXCLUSIVE MODE')
            for pk, changes in plan(cursor):
                cursor.execute('UPDATE audit_log SET changes = %s::jsonb WHERE id = %s', [json.dumps(changes), pk])
    finally:
        with transaction.atomic(using=alias), schema_editor.connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_append_only')


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('farm', '0065_harvest_purpose'),
    ]

    # Going back leaves the values sealed: the words are in them, and the code before cannot read the shape anyway (it
    # never runs on a database the code now has written).
    operations = [migrations.RunPython(seal, migrations.RunPython.noop)]
