"""Row versions: what a row was at a moment, read by its identity (the production plan's owner decision 12, as decided
after review 1: a plan from a past start is the plan as it stood then, never rebuilt from the activity log's labels).

`core_rev` (core.rev) counts changes and keeps no values. A kept table (VERSIONED) keeps every version of its rows in
`core_row_versions` (core.models.RowVersion): the database writes them, by the triggers a migration adds with
`core.operations.version_triggers` (each function a DefinerTrigger, run as its owner and callable by no one else),
so every writer is covered (the services, `bulk_create`, the admin, raw SQL). A
version holds the row's values whole and the moments it was the row's: from `valid_from`, up to but not including
`valid_to` (open: the row's values now). Its moment is its transaction's start (`transaction_timestamp()`), but never
more than core.operations.VERSION_LAG (5 minutes) before the statement that writes it: so a short transaction's changes
are read together at any moment, except where another transaction changed one of the same rows meanwhile (that row's
version then starts at the other's change, and the other's version of it is never read), or the transaction ran longer
than the lag (each change then at most the lag before its statement). One begun before midnight and committed after
counts for the day it began on, by at most the lag. Two versions of a row never overlap (an exclusion constraint).
Since when each table is kept is core.models.KeptTable's (`kept_since`).

`as_of(model, moment, **any_of)` gives the rows of a kept model as they were at `moment`: the version of each row valid
then, made into an instance of the model, its values typed as the table types them. A row is found by its primary key,
never by a name: a row renamed since, and another given its old name since, are each themselves. A row made after
`moment` is not read; a row changed or deleted since is read as it was; a row soft-deleted then (`is_deleted`) is left
out unless `deleted=True` (a protocol deleted later is still the table of the rows that named it). `any_of`:
{field: values}, the rows whose field held one of the values at `moment` (several fields: any of them).

The seal (core.sealing) is judged twice, by the sealed manager's own query, never a copy of its rules: over each
version as it was (its place and its days then: the query run where the table's name stands for the versions valid at
`moment`) and over the row as it is now. A version dated inside a cell the viewer may not see is not read, though its
row was moved out of the cell since; a row hidden now is not read either. The database viewer's rows of the versions
table are narrowed the same way (`sealed_out`, the ABOUT rule): no version of a row whose past or present the viewer
may not see.

The instances are read, never saved: `save` and `delete` raise (that would write past values over the row). Their links
are ids: a link followed loads the record as it is now. A migration that adds, renames, retypes or drops a kept column
rewrites the versions' values too (core.operations.RewriteVersions: core/tests_versions.py holds the migration graph
to it, and `manage.py check --database default` names a table whose versions' keys are not its columns, core.W006)."""
from django.apps import apps
from django.db import connection, models
from django.db.models.expressions import RawSQL

from . import sealing

# Every table a migration keeps the versions of (core.operations.version_triggers and KeepVersions, farm migration
# 0056): a test compares it with the triggers in the database and with the migrations.
VERSIONED = ('feeding_protocols', 'feeding_protocol_bands', 'feeding_protocol_rates', 'protocol_assignments',
             'temperature_profiles', 'temperature_profile_points', 'temperature_profile_assignments',
             'handling_plan_items', 'handling_rules')
# The migrations that keep them: `operations()` reads them, the repair (core.rev.repair) replays their triggers.
MIGRATIONS = ('farm.migrations.0056_row_versions',)
# How the presence check and the repair name a kept table's triggers beside the revisions' scopes (core.rev).
SCOPE = 'versions'


def kept_models():
    """The models of the kept tables."""
    return [model for model in apps.get_models() if model._meta.db_table in VERSIONED]


def operations():
    """Every KeepVersions of the migrations that keep the tables, as they are written there."""
    import importlib

    from .operations import KeepVersions
    return [each for module in MIGRATIONS for each in importlib.import_module(module).Migration.operations
            if isinstance(each, KeepVersions)]


def trigger_operations():
    """The DefinerTriggers of those migrations: the functions that write the versions, each with every trigger it
    serves (core.operations.version_triggers)."""
    import importlib

    from .operations import DefinerTrigger
    return [each for module in MIGRATIONS for each in importlib.import_module(module).Migration.operations
            if isinstance(each, DefinerTrigger)]


def _read_only(*args, **kwargs):
    raise TypeError('A row as it was (core.versions.as_of) is read, never saved or deleted.')


def _over_versions(table, condition='TRUE'):
    """A CTE of `table`'s name over its versions meeting `condition` (on the versions, `v`; its first parameter is the
    table's name), each with the row's columns as that version holds them."""
    quoted = connection.ops.quote_name(table)
    return (f'{quoted} AS (SELECT r.* FROM public.core_row_versions v CROSS JOIN LATERAL '
            f'jsonb_populate_record(NULL::public.{quoted}, v.data) r WHERE v.table_name = %s AND {condition})')


def as_of(model, moment, deleted=False, **any_of):
    """[instances of `model`] as its rows were at `moment` (an aware datetime), in primary-key order; see the module."""
    table = model._meta.db_table
    if table not in VERSIONED:
        raise ValueError(f'{model._meta.label}: its versions are not kept (core.versions.VERSIONED).')
    quote = connection.ops.quote_name
    fields, key = model._meta.concrete_fields, model._meta.pk
    asked = {}
    for name, values in any_of.items():
        values = [value for value in values if value is not None]
        if values:
            asked[model._meta.get_field(name)] = values
    if any_of and not asked:
        return []
    inner = "tstzrange(v.valid_from, v.valid_to, '[)') @> %s::timestamptz"
    inner_params = [table, moment]
    if list(asked) == [key]:
        # by the rows' ids: the versions' own key, read through the index
        inner += ' AND v.row_id = ANY(%s::text[])'
        inner_params.append([str(value) for value in asked[key]])
    then, then_params, where, params = '', [], [], []
    if asked:
        where.append('(' + ' OR '.join(f'r.{quote(field.column)} = ANY(%s)' for field in asked) + ')')
        params += list(asked.values())
    if not deleted and any(field.name == 'is_deleted' for field in fields):
        where.append('NOT r.is_deleted')
    seal = sealing.seal_of(model)
    if seal is not None and seal.filters:
        # the version as it was: inside the WITH, the table's name stands for the versions valid at the moment
        with sealing.over_versions():
            visible, visible_params = model.all_objects.values('pk').query.sql_with_params()
        then = f' WHERE {quote(table)}.{quote(key.column)} IN ({visible})'
        then_params = list(visible_params)
        # and the row as it is now: outside it, the table itself
        visible, visible_params = model.all_objects.values('pk').query.sql_with_params()
        where.append(f'r.{quote(key.column)} IN ({visible})')
        params += list(visible_params)
    columns = ', '.join(f'r.{quote(field.column)}' for field in fields)
    rows = list(model._base_manager.raw(
        f'SELECT {columns} FROM (WITH {_over_versions(table, inner)} SELECT * FROM {quote(table)}{then}) r'
        + (f' WHERE {" AND ".join(where)}' if where else '') + f' ORDER BY r.{quote(key.column)}',
        [*inner_params, *then_params, *params]))
    for row in rows:
        row.save = row.delete = _read_only
    return rows


def kept_since(tables):
    """The latest moment from which these tables' versions are kept (core.models.KeptTable); None when one of them was
    never kept."""
    from .models import KeptTable
    found = dict(KeptTable.objects.filter(table_name__in=list(tables)).values_list('table_name', 'kept_since'))
    return max(found.values()) if found and len(found) == len(set(tables)) else None


def resync(table):
    """After the triggers of `table` were gone or off (core.rev.repair): every open version that is not its row any
    more (the row changed or deleted meanwhile) is closed now, and every row without an open version gets its values
    now; the history of the gap itself is unknown. Returns how many versions were opened."""
    quoted = connection.ops.quote_name(table)
    with connection.cursor() as cursor:
        cursor.execute(
            f'UPDATE public.core_row_versions v SET valid_to = GREATEST(transaction_timestamp(), v.valid_from) '
            f'WHERE v.table_name = %s AND v.valid_to IS NULL AND NOT EXISTS (SELECT 1 FROM public.{quoted} r '
            f'WHERE r.id::text = v.row_id AND to_jsonb(r) = v.data)', [table])
        cursor.execute(
            f'INSERT INTO public.core_row_versions (table_name, row_id, valid_from, valid_to, data) '
            f'SELECT %s, r.id::text, transaction_timestamp(), NULL, to_jsonb(r) FROM public.{quoted} r '
            f'WHERE NOT EXISTS (SELECT 1 FROM public.core_row_versions v WHERE v.table_name = %s '
            f'AND v.row_id = r.id::text AND v.valid_to IS NULL)', [table, table])
        return cursor.rowcount


# ---- the versions table in the database viewer: a row about other records (core.sealing ABOUT) ---------------------
def sealed_out(rows):
    """`rows` (of core.RowVersion) without the versions of a row the viewer may not see now, or whose past they may
    not see (any version of it hidden from them). Decided when the statement is compiled (`HiddenVersions`, as
    core.audit.HiddenEntries)."""
    return rows.exclude(models.Q(HiddenVersions()))


def _hidden_keys(model, part):
    """(sql, params) of the keys of the rows of `model` hidden from whoever is looking; None when its seal hides none."""
    rows = sealing.hidden(sealing.seal_of(model), part, depth=sealing.seal_depth(model))
    return None if rows is None else sealing.unsealed(model).filter(rows).order_by().values('pk').query.sql_with_params()


class HiddenVersions(models.Expression):
    """The versions of a row hidden from whoever is looking, now or in any version: FALSE for the system and for a
    person from whom nothing is hidden; else, per sealed kept model, its hidden rows now (the seal's condition over the
    table) and in any version (the same condition over its versions), compiled in place."""

    contains_aggregate = False

    def __init__(self):
        super().__init__(output_field=models.BooleanField())

    def __repr__(self):
        return 'HiddenVersions()'

    def get_group_by_cols(self):
        return []

    def as_sql(self, compiler, connection):
        if sealing.who() is None:
            return 'FALSE', []
        found = sealing.reach()
        if not any(found.hidden.values()):
            return 'FALSE', []
        condition = None
        for model in kept_models():
            seal = sealing.seal_of(model)
            if seal is None or not seal.filters:
                continue
            table = model._meta.db_table
            for part in dict.fromkeys((seal.part, *seal.log_parts)):
                rows = _hidden_keys(model, part)
                if rows is None:
                    continue
                sql, params = rows
                now = RawSQL(f'SELECT h.id::text FROM ({sql}) h(id)', params)
                with sealing.over_versions():
                    sql, params = _hidden_keys(model, part)
                ever = RawSQL(f'SELECT h.id::text FROM (WITH {_over_versions(table)} {sql}) h(id)', [table, *params])
                each = models.Q(table_name=table) & (models.Q(row_id__in=now) | models.Q(row_id__in=ever))
                condition = each if condition is None else condition | each
        if condition is None:
            return 'FALSE', []
        sql, params = compiler.compile(condition.resolve_expression(compiler.query, allow_joins=False))
        # The hidden cells once for the whole condition, whatever the number of tables it asks of (as core.audit.HiddenEntries).
        return (f'(WITH {sealing.cells_read_once()} SELECT {sql})', params) if sql else ('FALSE', [])
