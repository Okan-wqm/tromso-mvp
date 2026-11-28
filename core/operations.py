"""Migration operations of the core app.

`TrackRev` makes a table move `core_rev` (core.rev) whenever one of its rows changes, by three triggers:
- `core_rev_<table>_<scope>_note`, an AFTER ROW trigger, works out the keys the change touches (the old and the new
  row's, both when an update moves a row) and the earliest day it touches, and notes them for the transaction
  (`core_rev_note`: nothing is written, no lock is taken);
- `core_rev_<table>_<scope>_apply`, a deferred constraint trigger, applies what was noted at COMMIT (`core_rev_apply`),
  each key once and in sorted order, so two writers never lock the counter rows in opposite orders (a row stays
  locked from its apply to the end of that COMMIT);
- `core_rev_<table>_<scope>_trunc`, an AFTER TRUNCATE statement trigger: a TRUNCATE fires no row trigger, so it moves
  every key of the scope at once (`core_rev_truncated`), with the whole history as the day.
Because they are triggers, every writer is covered: the services, `bulk_create`, the admin, raw SQL and a restore.

`KeepVersions` keeps every version of a table's rows in `core_row_versions` (core.versions), by three triggers calling
the functions of migration core/0021: `core_versions_<table>_row` (an insert opens a version, a delete closes it),
`core_versions_<table>_upd` (an update that changes anything closes the version open and opens one) and
`core_versions_<table>_trunc` (a TRUNCATE closes every version open)."""
import json
import re

from django.db.migrations.operations.base import Operation

NAME = re.compile(r'^[a-z_][a-z0-9_]*$')
# A scope is what core_rev_note accepts (migration core/0014): lower-case letters and underscores.
SCOPE = re.compile(r'^[a-z_]+$')
# PostgreSQL cuts a longer name to 63 bytes without an error: the presence check (core.rev.missing) would then look for a
# name that is not there.
LONGEST = 63
SUFFIXES = ('note', 'apply', 'trunc')


class TrackRev(Operation):
    """`keys`: an SQL expression of the row (`{row}.batch_id`) or a SELECT of one column (`SELECT batch_id FROM
    stock_movements WHERE operation_id = {row}.id`) giving the keys of `scope` the row belongs to; None for a table-level
    scope (key '0'). `day`: an SQL expression of the row giving the earliest day the change can affect (a ledger line's
    date), or None for a scope without days (a change then counts for the whole history, core.rev.EVERYTHING). An unknown
    day (the expression is NULL, e.g. a line whose operation is gone) counts as the whole history too. `columns`: only
    updates that change one of these columns count (the insert and delete of a row always do, unless `events` leaves
    them out)."""
    reversible = True
    reduces_to_sql = True

    def __init__(self, table, scope, keys=None, day=None, columns=(), events=('INSERT', 'UPDATE', 'DELETE')):
        if not (NAME.match(table) and SCOPE.match(scope)):
            raise ValueError(f'TrackRev: {table!r} and {scope!r} must be plain lower-case names (a scope has no digits).')
        if columns and any(not NAME.match(column) for column in columns):
            raise ValueError(f'TrackRev: bad column names {columns!r}.')
        if len(f'core_rev_{table}_{scope}_') + max(map(len, SUFFIXES)) > LONGEST:
            raise ValueError(f'TrackRev: the trigger names of {table!r} and {scope!r} would be longer than {LONGEST}.')
        if columns and tuple(events) != ('UPDATE',):
            raise ValueError('TrackRev: a column filter needs events=("UPDATE",) (a WHEN cannot read OLD on an insert).')
        self.table, self.scope, self.keys, self.day = table, scope, keys, day
        self.columns, self.events = tuple(columns), tuple(events)

    def deconstruct(self):
        return self.__class__.__name__, [self.table, self.scope], {
            'keys': self.keys, 'day': self.day, 'columns': self.columns, 'events': self.events}

    def state_forwards(self, app_label, state):
        pass

    @property
    def function(self):
        return f'core_rev_{self.table}_{self.scope}'

    def names(self):
        return tuple(f'{self.function}_{suffix}' for suffix in SUFFIXES)

    def _keys(self, row):
        if self.keys is None:
            return "SELECT '0'::text"
        text = self.keys.format(row=row)
        if text.lstrip().upper().startswith('SELECT'):
            return f'SELECT DISTINCT q.k::text FROM ({text}) AS q(k)'
        return f'SELECT ({text})::text'

    def _day(self, row):
        if self.day is None:
            return 'NULL::date'
        return f"COALESCE(({self.day.format(row=row)})::date, DATE '0001-01-01')"

    def sql_forwards(self):
        note, apply, trunc = self.names()
        events = []
        for event in self.events:
            if event == 'UPDATE' and self.columns:
                events.append('UPDATE OF ' + ', '.join(self.columns))
            else:
                events.append(event)
        events = ' OR '.join(events)
        when = ''
        if self.columns:
            when = 'WHEN (' + ' OR '.join(f'OLD.{c} IS DISTINCT FROM NEW.{c}' for c in self.columns) + ') '
        function = f"""
CREATE FUNCTION {self.function}() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
    k text;
    d date;
BEGIN
    IF TG_OP = 'INSERT' THEN
        d := {self._day('NEW')};
    ELSIF TG_OP = 'DELETE' THEN
        d := {self._day('OLD')};
    ELSE
        d := LEAST({self._day('OLD')}, {self._day('NEW')});
    END IF;
    IF TG_OP <> 'INSERT' THEN
        FOR k IN {self._keys('OLD')} LOOP
            IF k IS NOT NULL THEN PERFORM core_rev_note('{self.scope}', k, d); END IF;
        END LOOP;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        FOR k IN {self._keys('NEW')} LOOP
            IF k IS NOT NULL THEN PERFORM core_rev_note('{self.scope}', k, d); END IF;
        END LOOP;
    END IF;
    RETURN NULL;
END
$f$"""
        return [
            function,
            f'CREATE TRIGGER {note} AFTER {events} ON {self.table} FOR EACH ROW {when}EXECUTE FUNCTION {self.function}()',
            f'CREATE CONSTRAINT TRIGGER {apply} AFTER {events} ON {self.table} DEFERRABLE INITIALLY DEFERRED '
            f'FOR EACH ROW {when}EXECUTE FUNCTION core_rev_apply()',
            f"CREATE TRIGGER {trunc} AFTER TRUNCATE ON {self.table} FOR EACH STATEMENT "
            f"EXECUTE FUNCTION core_rev_truncated('{self.scope}')",
        ]

    def sql_backwards(self):
        note, apply, trunc = self.names()
        return [f'DROP TRIGGER IF EXISTS {trunc} ON {self.table}', f'DROP TRIGGER IF EXISTS {apply} ON {self.table}',
                f'DROP TRIGGER IF EXISTS {note} ON {self.table}', f'DROP FUNCTION IF EXISTS {self.function}()']

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_forwards():
            schema_editor.execute(statement, params=None)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_backwards():
            schema_editor.execute(statement, params=None)

    def describe(self):
        return f'Track changes of {self.table} in core_rev scope {self.scope}'

    @property
    def migration_name_fragment(self):
        return f'track_{self.table}_{self.scope}'


class KeepRows(Operation):
    """Makes the database refuse every DELETE of `table`'s rows (a BEFORE DELETE trigger, `trg_<table>_kept`): reference
    rows that a migration seeds and the application only reads and changes, never makes or removes (the platform
    settings, the scheduling settings, the water's freshness rules). With it a reader never meets a lost row it would
    have to make again or stand in for (the data-layering audit, M-1): a read stays a read. `what` names the rows in the
    refusal. A soft delete is refused by each model's own check (`chk_<table>_kept`); a TRUNCATE (a test's flush, a
    restore) is not a row DELETE and is not refused. The alarm severity rules have the same, written by hand before this
    (alarms 0006)."""
    reversible = True
    reduces_to_sql = True

    def __init__(self, table, what):
        if not NAME.match(table) or len(f'trg_{table}_kept') > LONGEST:
            raise ValueError(f'KeepRows: {table!r} must be a plain lower-case name of at most {LONGEST - 9} characters.')
        if "'" in what or '%' in what:
            raise ValueError("KeepRows: `what` may hold no ' and no %.")
        self.table, self.what = table, what

    def deconstruct(self):
        return self.__class__.__name__, [self.table, self.what], {}

    def state_forwards(self, app_label, state):
        pass

    def sql_forwards(self):
        return [
            f"CREATE FUNCTION {self.table}_kept() RETURNS trigger AS $f$ BEGIN RAISE EXCEPTION "
            f"'{self.what} are changed, never deleted: the application reads them and never makes them again.' "
            f"USING ERRCODE = 'restrict_violation'; END; $f$ LANGUAGE plpgsql",
            f'CREATE TRIGGER trg_{self.table}_kept BEFORE DELETE ON {self.table} FOR EACH ROW '
            f'EXECUTE FUNCTION {self.table}_kept()',
        ]

    def sql_backwards(self):
        return [f'DROP TRIGGER IF EXISTS trg_{self.table}_kept ON {self.table}',
                f'DROP FUNCTION IF EXISTS {self.table}_kept()']

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_forwards():
            schema_editor.execute(statement, params=None)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_backwards():
            schema_editor.execute(statement, params=None)

    def describe(self):
        return f'Refuse every DELETE of {self.table}'

    @property
    def migration_name_fragment(self):
        return f'keep_{self.table}'


# The values a soft-deleted row had before its delete, as far as the base class's columns say (core.models.AuditedModel).
UNDELETED = """'{"is_deleted": false, "deleted_at": null, "deleted_by_id": null}'::jsonb"""


class KeepVersions(Operation):
    """Keeps every version of `table`'s rows in core_row_versions (core.versions): an insert opens a version with the
    row's values, an update that changes any of them closes it and opens the next, a delete or a TRUNCATE closes it.
    The triggers' functions run as their owner (migration core/0021), so the app's role, which may not write the
    versions, still keeps them.

    The rows already there when the triggers come get one version each, from `since`, an SQL expression of the row
    (`{row}.created_at`, or a parent's) giving the moment its values are known from: before the versions were kept, a
    row's earlier values are unknown, and its values now are read for every moment since then. With `soft_deleted` (a
    core.models.AuditedModel table), a row deleted by then gets two: as it was before its delete, up to `deleted_at`,
    and as it is from then on. `key`: the primary key's column."""
    reversible = True
    reduces_to_sql = True

    def __init__(self, table, since, soft_deleted=False, key='id'):
        if not (NAME.match(table) and NAME.match(key)):
            raise ValueError(f'KeepVersions: {table!r} and {key!r} must be plain lower-case names.')
        if len(self.names_of(table)[-1]) > LONGEST:
            raise ValueError(f'KeepVersions: the trigger names of {table!r} would be longer than {LONGEST}.')
        if '{row}' not in since or "'" in since or ';' in since:
            raise ValueError("KeepVersions: `since` is an expression of {row}, with no ' and no ;.")
        self.table, self.since, self.soft_deleted, self.key = table, since, soft_deleted, key

    @staticmethod
    def names_of(table):
        return tuple(f'core_versions_{table}_{suffix}' for suffix in ('row', 'upd', 'trunc'))

    def deconstruct(self):
        return self.__class__.__name__, [self.table, self.since], {'soft_deleted': self.soft_deleted, 'key': self.key}

    def state_forwards(self, app_label, state):
        pass

    def _backfill(self):
        since = f"COALESCE(({self.since.format(row='r')}), '-infinity'::timestamptz)"
        head = (f"INSERT INTO public.core_row_versions (table_name, row_id, valid_from, valid_to, data) "
                f"SELECT '{self.table}', r.{self.key}::text, ")
        if not self.soft_deleted:
            return [f'{head}{since}, NULL, to_jsonb(r) FROM public.{self.table} r']
        deleted = f'r.is_deleted AND r.deleted_at IS NOT NULL AND r.deleted_at >= {since}'
        return [f'{head}{since}, r.deleted_at, to_jsonb(r) || {UNDELETED} FROM public.{self.table} r WHERE {deleted}',
                f'{head}CASE WHEN {deleted} THEN r.deleted_at ELSE {since} END, NULL, to_jsonb(r) '
                f'FROM public.{self.table} r']

    def triggers(self):
        """The statements that make the triggers alone (the repair makes them again with these: core.rev.repair)."""
        row, update, trunc = self.names_of(self.table)
        return [
            f"CREATE TRIGGER {row} AFTER INSERT OR DELETE ON public.{self.table} FOR EACH ROW "
            f"EXECUTE FUNCTION core_row_version('{self.key}')",
            f"CREATE TRIGGER {update} AFTER UPDATE ON public.{self.table} FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM "
            f"NEW.*) EXECUTE FUNCTION core_row_version('{self.key}')",
            f'CREATE TRIGGER {trunc} AFTER TRUNCATE ON public.{self.table} FOR EACH STATEMENT '
            f'EXECUTE FUNCTION core_row_versions_truncated()',
        ]

    def no_triggers(self):
        return [f'DROP TRIGGER IF EXISTS {name} ON public.{self.table}' for name in self.names_of(self.table)]

    def sql_forwards(self):
        return [*self.triggers(), *self._backfill(),
                f"INSERT INTO public.core_kept_tables (table_name, kept_since) VALUES ('{self.table}', "
                f'transaction_timestamp())']

    def sql_backwards(self):
        return [*self.no_triggers(), f"DELETE FROM public.core_row_versions WHERE table_name = '{self.table}'",
                f"DELETE FROM public.core_kept_tables WHERE table_name = '{self.table}'"]

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_forwards():
            schema_editor.execute(statement, params=None)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        for statement in self.sql_backwards():
            schema_editor.execute(statement, params=None)

    def describe(self):
        return f'Keep every version of the rows of {self.table}'

    @property
    def migration_name_fragment(self):
        return f'versions_{self.table}'


class RewriteVersions(Operation):
    """Rewrites the kept values of `table`'s versions (core.versions) as a schema change of the table asks, in the same
    migration as the change: a version read later is read by the table's columns then (jsonb_populate_record), and a
    column a version lacks would read NULL, a renamed one lose its values, a retyped one fail. `add`: {column: the value
    every older version had (a JSON value)}; `rename`: {old: new}; `retype`: {column: an SQL expression of `{value}`,
    the old jsonb value, giving the new one}; `drop`: columns to take away. Going back undoes the renames and drops what
    was added; a value dropped or retyped is not given back. core/tests_versions.py requires one after any column
    change of a kept table's model, and `manage.py check --database default` names a table whose versions' keys are
    not its columns (core.W006)."""
    reversible = True
    reduces_to_sql = True

    def __init__(self, table, add=None, rename=None, retype=None, drop=()):
        add, rename, retype, drop = dict(add or {}), dict(rename or {}), dict(retype or {}), tuple(drop)
        names = [table, *add, *rename, *rename.values(), *retype, *drop]
        if any(not NAME.match(name) for name in names):
            raise ValueError(f'RewriteVersions: {names!r} must be plain lower-case names.')
        if any('{value}' not in expression or ';' in expression for expression in retype.values()):
            raise ValueError('RewriteVersions: a retype is an SQL expression of {value}, with no ;.')
        self.table, self.add, self.rename, self.retype, self.drop = table, add, rename, retype, drop

    def deconstruct(self):
        return self.__class__.__name__, [self.table], {'add': self.add, 'rename': self.rename, 'retype': self.retype,
                                                      'drop': self.drop}

    def state_forwards(self, app_label, state):
        pass

    def _statements(self, add, rename, retype, drop):
        where = f"WHERE table_name = '{self.table}'"
        found = []
        for old, new in rename.items():
            found.append((f"UPDATE public.core_row_versions SET data = (data - %s) || jsonb_build_object(%s, data -> %s) "
                          f'{where} AND data ? %s', [old, new, old, old]))
        for column, expression in retype.items():
            found.append((f"UPDATE public.core_row_versions SET data = jsonb_set(data, ARRAY[%s], "
                          f"{expression.format(value='data -> %s')}) {where} AND data ? %s", [column, column, column]))
        for column, value in add.items():
            found.append((f'UPDATE public.core_row_versions SET data = data || jsonb_build_object(%s, %s::jsonb) '
                          f'{where} AND NOT data ? %s', [column, json.dumps(value), column]))
        for column in drop:
            found.append((f'UPDATE public.core_row_versions SET data = data - %s {where}', [column]))
        return found

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        for statement, params in self._statements(self.add, self.rename, self.retype, self.drop):
            schema_editor.execute(statement, params=params)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        undo = {new: old for old, new in self.rename.items()}
        for statement, params in self._statements({}, undo, {}, tuple(self.add)):
            schema_editor.execute(statement, params=params)

    def describe(self):
        return f'Rewrite the kept versions of {self.table} for its new columns'

    @property
    def migration_name_fragment(self):
        return f'rewrite_versions_{self.table}'
