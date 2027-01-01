"""The database as the viewer shows it (Administration › Database): which tables there are, how they
are grouped, which columns are never shown, and what the database itself says about a table's
structure, matched with the model. The project's choices live in config/database.py.

Tables come from the models of the apps the project lists, so a tab that is ported later appears
without any new code; the tables of every other app (sessions, the Django admin's log) are not
shown. Nothing here writes."""
import inspect
import re
from dataclasses import dataclass, field

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.db.models import Count, Q
from django.utils.module_loading import import_string
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from . import sealing
from .text import capfirst

PERMISSION = 'core.browse_database'
QUICK_FROM = 100_000        # rows: a page that counts every table says more than this as the database's estimate


@dataclass(frozen=True)
class Section:
    label: str       # 'Facility' (as in the rail menu)
    apps: tuple      # the apps whose tables it holds


@dataclass(frozen=True)
class Viewer:
    sections: list
    excluded: tuple = ()                               # tables left out although their app is shown
    masked: dict = field(default_factory=dict)         # table -> columns never read, shown or exported
    descriptions: dict = field(default_factory=dict)   # table -> what it holds, in one plain line
    names: dict = field(default_factory=dict)          # table -> what to call it, where its model does not say


def viewer():
    return import_string(settings.DATABASE_VIEWER)


@dataclass(frozen=True)
class Reference:
    """A foreign key as one table sees it. Outgoing (a column's `reference`): `column` of this table
    points at `other_column` of `table`. Incoming: `other_column` of `table` points at `column` of this
    one. `enforced` is false for a link the database does not check (db_constraint=False); `linked`
    when the other table is one the viewer shows."""
    column: str
    table: str
    other_column: str
    enforced: bool
    linked: bool


@dataclass(frozen=True)
class Column:
    name: str          # as the database spells it
    type: str          # 'varchar(150)'
    nullable: bool
    default: str       # the database's default, empty when it has none; a generated column's expression
    field: object      # the model's field; None when the model does not have the column
    masked: bool
    reference: Reference = None

    @property
    def primary_key(self):
        return self.field is not None and self.field.primary_key


@dataclass(frozen=True)
class Constraint:
    name: str
    kind: str          # 'Primary key', 'Unique', 'Foreign key', 'Check'
    definition: str    # as the database prints it: 'CHECK (capacity >= 0)'


@dataclass(frozen=True)
class Index:
    name: str
    unique: bool
    definition: str    # 'btree (code) WHERE (NOT is_deleted)'


@dataclass(frozen=True)
class Structure:
    columns: list
    constraints: list
    indexes: list
    referenced_by: list

    @property
    def references(self):
        return [column.reference for column in self.columns if column.reference]


@dataclass(frozen=True)
class Table:
    name: str          # the PostgreSQL table, 'site_contacts'
    label: str         # what the program calls its records, 'Site contacts'
    model: type
    section: str
    description: str
    masked: frozenset  # column names

    @property
    def app(self):
        return self.model._meta.app_label

    @property
    def model_name(self):
        return self.model._meta.object_name

    @property
    def soft_deletable(self):
        return any(f.column == 'is_deleted' for f in self.model._meta.concrete_fields)

    @property
    def hypertable(self):
        """Whether the table is a TimescaleDB hypertable: asked of the catalogue when counting (the list of tables itself
        is read from the models and asks the database nothing)."""
        return self.name in hypertables()

    @property
    def withheld(self):
        """Whether some of its rows may be hidden from the person looking: each is then asked whether it is theirs."""
        return sealing.seal_of(self.model) is not None and bool(sealing.reach_key())

    def counts(self, quick=False):
        """{'rows': n, 'deleted': n, 'estimated': bool}, the soft-deleted rows counted among the rows; 'deleted' is None
        for a table that does not soft-delete. A hypertable's rows are the database's estimate from its statistics
        (approximate_row_count; counting a hypertable reads every chunk), its deleted rows not counted. `quick`, for a page
        that counts every table at once: one of more than QUICK_FROM rows is said as the database's estimate too, to two
        figures (ten years of the activity log took four seconds to count), its deleted rows counted all the same. For a person
        from whom something is hidden the estimate would say so beside what they may count, since it knows every row: theirs are
        counted, as far as QUICK_FROM and no further ('more': there are more than 'rows'), here as on the table's own page (each
        row of the log is asked whether it is theirs: all of ten years took half a minute)."""
        if self.hypertable:
            with connection.cursor() as cursor:
                cursor.execute('SELECT approximate_row_count(%s::regclass)', [connection.ops.quote_name(self.name)])
                return {'rows': cursor.fetchone()[0], 'deleted': None, 'estimated': True}
        rows = sealing.narrow(self.model._base_manager.all(), said=True)
        if quick and not self.withheld and estimates().get(self.name, 0) > QUICK_FROM:
            about = estimates()[self.name]
            rounded = round(about, 2 - len(str(about)))
            return {'rows': rounded, 'deleted': rows.filter(is_deleted=True).count() if self.soft_deletable else None, 'estimated': True}
        if quick and not self.model._base_manager.exists():             # nothing there, for whoever looks: no seal to ask
            return {'rows': 0, 'deleted': 0 if self.soft_deletable else None, 'estimated': False}
        counted = {'rows': Count('pk')}
        if self.soft_deletable:
            counted['deleted'] = Count('pk', filter=Q(is_deleted=True))
        if self.withheld:
            some = rows.order_by().values('pk', *(['is_deleted'] if self.soft_deletable else []))[:QUICK_FROM + 1]
            counts = some.aggregate(**counted)
            if counts['rows'] > QUICK_FROM:
                return {'rows': QUICK_FROM, 'deleted': rows.filter(is_deleted=True).count() if self.soft_deletable else None,
                        'estimated': False, 'more': True}
        else:
            counts = rows.aggregate(**counted)
        return {'deleted': None, **counts, 'estimated': False}

    def structure(self):
        """What the database says about the table, with each column matched to the model's field."""
        name = connection.ops.quote_name(self.name)
        with connection.cursor() as cursor:
            cursor.execute(COLUMNS_SQL, [name])
            described = cursor.fetchall()
            cursor.execute(CONSTRAINTS_SQL, [name])
            constraints = cursor.fetchall()
            cursor.execute(INDEXES_SQL, [name])
            indexes = cursor.fetchall()
        shown = {table.name for _, tables in sections() for table in tables}
        fields = {f.column: f for f in self.model._meta.concrete_fields}
        outgoing = {
            f.column: Reference(f.column, f.related_model._meta.db_table, f.target_field.column,
                                f.db_constraint, f.related_model._meta.db_table in shown)
            for f in fields.values() if f.is_relation
        }
        incoming = [
            Reference(f.target_field.column, other._meta.db_table, f.column, f.db_constraint,
                      other._meta.db_table in shown)
            for other in apps.get_models(include_auto_created=True)
            for f in other._meta.concrete_fields
            if f.is_relation and f.related_model is self.model
        ]
        return Structure(
            columns=[Column(column, short(sql_type), nullable, default or '', fields.get(column),
                            column in self.masked, outgoing.get(column))
                     for column, sql_type, nullable, default in described],
            constraints=[Constraint(constraint, CONSTRAINT_KINDS[kind], definition)
                         for constraint, kind, definition in constraints],
            indexes=[Index(index, unique, definition.partition(' USING ')[2])
                     for index, unique, definition in indexes],
            referenced_by=sorted(incoming, key=lambda r: (r.table, r.other_column)),
        )


# The database's own catalog, so what the Structure tab shows is what is really there and not what
# the models intend. The table name is a parameter, never part of the SQL text.
COLUMNS_SQL = """
SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       CASE WHEN a.attidentity <> '' THEN 'identity'
            WHEN a.attgenerated = 's' THEN 'generated always as (' || pg_get_expr(d.adbin, d.adrelid) || ') stored'
            ELSE pg_get_expr(d.adbin, d.adrelid) END
FROM pg_attribute a
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""
CONSTRAINTS_SQL = """
SELECT conname, contype, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conrelid = to_regclass(%s) AND contype <> 'n'
ORDER BY array_position(ARRAY['p', 'u', 'f', 'c', 'x', 't'], contype::text), conname
"""
INDEXES_SQL = """
SELECT c.relname, i.indisunique, pg_get_indexdef(i.indexrelid)
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = to_regclass(%s)
ORDER BY i.indisprimary DESC, c.relname
"""
CONSTRAINT_KINDS = {'p': _('Primary key'), 'u': _('Unique'), 'f': _('Foreign key'), 'c': _('Check'), 'x': _('Exclusion'),
                    't': _('Constraint trigger')}
SHORT_TYPES = {
    'character varying': 'varchar', 'character': 'char', 'double precision': 'float8',
    'timestamp with time zone': 'timestamptz', 'timestamp without time zone': 'timestamp',
    'time with time zone': 'timetz', 'time without time zone': 'time',
}


def short(sql_type):
    """'character varying(150)' as 'varchar(150)'."""
    base, bracket, rest = sql_type.partition('(')
    return SHORT_TYPES.get(base.strip(), base.strip()) + bracket + rest


def name_models():
    """Every table's records are called by a name in the reader's language, whoever names them: this viewer, the lists of
    what a delete takes along, what keeps a record. They all read the model's own plural name (`verbose_name_plural`), so
    it is set there, once, when the program starts (CoreConfig.ready):

    - a model whose own name is no translated one (Django's groups, a model that never had a page) gets the configured
      one (`Viewer.names`);
    - a table Django makes for a many-to-many field, which it calls "treatment-tank relationship" in English, is called by
      the two kinds of record it links, each by its own name: "treatments: units".

    The names a migration compares are those written on the model (`original_attrs`), which this does not touch."""
    configured = viewer().names
    models = apps.get_models(include_auto_created=True)
    for meta in (model._meta for model in models):
        if meta.db_table in configured:
            meta.verbose_name_plural = configured[meta.db_table]
    for meta in (model._meta for model in models):
        if meta.auto_created:
            owner, other = (link.related_model._meta.verbose_name_plural for link in meta.fields if link.is_relation)
            meta.verbose_name = meta.verbose_name_plural = format_lazy('{}: {}', owner, other)


def describe(model, override=''):
    """What a table holds, in one line: the configured text, else the first sentence of the model's docstring, else its
    name (Django gives a model without a docstring its own field list). Every table the viewer shows has a configured
    one, in the reader's language; the docstring's is for the tables it does not show, in the data map."""
    if override:
        return override
    doc = inspect.getdoc(model) or ''
    if doc.startswith(f'{model.__name__}('):
        return capfirst(model._meta.verbose_name_plural)
    return ' '.join(re.split(r'(?<=\.)\s', doc, maxsplit=1)[0].split())


def sections():
    """[(section label, [Table, ...])] in the configured order, the tables of a section by name."""
    config = viewer()
    result = []
    for section in config.sections:
        models = [model for label in section.apps
                  for model in apps.get_app_config(label).get_models(include_auto_created=True)
                  if model._meta.managed and not model._meta.proxy and model._meta.db_table not in config.excluded]
        tables = [Table(model._meta.db_table, capfirst(model._meta.verbose_name_plural), model, section.label,
                        describe(model, config.descriptions.get(model._meta.db_table, '')),
                        frozenset(config.masked.get(model._meta.db_table, ())))
                  for model in models]
        result.append((section.label, sorted(tables, key=lambda table: table.name)))
    return result


def find(name):
    """The table called `name` in the database, or None when the viewer does not show it."""
    return next((table for _, tables in sections() for table in tables if table.name == name), None)


def estimates():
    """{table: its rows by the database's own statistics}, asked once a request."""
    def read():
        with connection.cursor() as cursor:
            cursor.execute("SELECT relname, reltuples::bigint FROM pg_class WHERE relkind = 'r' "
                           'AND relnamespace = current_schema()::regnamespace')
            return dict(cursor.fetchall())
    return sealing.memo('estimates', read)


def hypertables():
    """The names of the TimescaleDB hypertables, from the catalogue: asked once a request (a page counts every table)."""
    def read():
        with connection.cursor() as cursor:
            cursor.execute('SELECT hypertable_name FROM timescaledb_information.hypertables')
            return {name for name, in cursor.fetchall()}
    return sealing.memo('hypertables', read)
