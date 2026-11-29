"""Before a release migrates (deploy/web/release.sh, docs/ops/upgrade.md): every CHECK constraint a migration not yet
applied adds, tried against the rows the database holds now, with the very SQL the migration will add. A row that
breaks one would stop that migration half-way through a release; this says so before anything is migrated, naming the
migration, the constraint and how many rows, and exits 1. Reads only.

A CHECK is found as an `AddConstraint` of the migration, also inside a `SeparateDatabaseAndState`'s database
operations (a CHECK added by raw SQL in a `RunSQL` is not seen: add it with `AddConstraint`). A migration that puts the
breaking rows right itself, before it adds the CHECK, says so by name in its `corrects` (a set of constraint names):
those rows are then reported as corrected by the migration, not as a reason to stop (sensors 0020, the late limit: the
contract's 728 days set to 60 before its CHECK of 1 to 73).

The declaration is trusted here, not rehearsed: its correcting step would have to run on the database as it will be
just before that migration, after every migration before it in the release, and those cannot be run and rolled back
here (a TimescaleDB continuous aggregate is made outside any transaction, sensors 0019; a schema step can need a
table or column an earlier one makes), so running the step alone on today's schema proves nothing either way. What
holds it instead: a test that every `corrects` name is a CHECK its own migration adds after a step that can change
rows (sensors/tests/test_contract.py), and each such migration's own test that the step corrects every row the CHECK
refuses (0020: every late limit the old CHECK allowed)."""
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.operations import AddConstraint, SeparateDatabaseAndState


def added_checks(operations):
    """The AddConstraint operations of CheckConstraints among `operations`, those a SeparateDatabaseAndState runs on the
    database included (its state operations change nothing in the database)."""
    for operation in operations:
        if isinstance(operation, SeparateDatabaseAndState):
            yield from added_checks(operation.database_operations)
        elif isinstance(operation, AddConstraint) and isinstance(operation.constraint, models.CheckConstraint):
            yield operation


def corrected(migration, name):
    """Whether the migration puts the rows that break the CHECK `name` right itself, before it adds it (`corrects`)."""
    return name in getattr(migration, 'corrects', ())


def pending_checks(connection, plan=None):
    """[(migration, constraint name, rows breaking it)] for every CheckConstraint an unapplied migration adds (or the
    migrations of `plan`, [(migration, backwards)]), each tried on the model as it stands just before that migration.
    The count is None when the rows cannot be tried yet: the table, or a column the condition reads, is made by a
    migration before it in the same release (a new table holds no rows; a new column is tried by the migration)."""
    executor = MigrationExecutor(connection)
    if plan is None:
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    found = []
    tables = set(connection.introspection.table_names())
    if 'django_migrations' not in tables:
        return found                                    # a new database: every table is made by this release, empty
    for migration, backwards in plan:
        added = list(added_checks(migration.operations))
        if backwards or not added:
            continue
        state = executor.loader.project_state((migration.app_label, migration.name), at_end=False)
        for operation in added:
            model = state.apps.get_model(migration.app_label, operation.model_name)
            with connection.schema_editor(collect_sql=True, atomic=False) as editor:
                check = operation.constraint._get_check_sql(model, editor)
            if model._meta.db_table not in tables:
                found.append((migration, operation.constraint.name, None))
                continue
            table = connection.ops.quote_name(model._meta.db_table)
            try:
                with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
                    # a CHECK holds when its condition is true or unknown: only a false one is a broken row
                    cursor.execute(f'SELECT count(*) FROM {table} WHERE NOT ({check})')
                    count = cursor.fetchone()[0]
            except DatabaseError:
                count = None
            found.append((migration, operation.constraint.name, count))
    return found


def refused(found):
    """The entries of `pending_checks` that stop a release: rows break the CHECK and the migration does not correct
    them itself."""
    return [(migration, name, count) for migration, name, count in found if count and not corrected(migration, name)]


class Command(BaseCommand):
    help = 'Tries every CHECK constraint the unapplied migrations add against the rows there are now (reads only).'

    def add_arguments(self, parser):
        parser.add_argument('--database', default=DEFAULT_DB_ALIAS)

    def handle(self, *args, **options):
        found = pending_checks(connections[options['database']])
        broken = refused(found)
        for migration, name, count in found:
            self.stdout.write(f'{migration.app_label}.{migration.name} {name}: '
                              + ('tried by the migration itself (its table or column is made in this release)'
                                 if count is None
                                 else f'{count} row(s) break it now; the migration corrects them before it adds it'
                                 if count and corrected(migration, name)
                                 else f'{count} row(s) break it' if count else 'every row holds'))
        if not found:
            self.stdout.write('No unapplied migration adds a CHECK constraint.')
        if broken:
            raise CommandError(f'{len(broken)} constraint(s) of the unapplied migrations would be refused by the rows '
                               'there are: correct those rows (through the pages, or the release notes say how) '
                               'before migrating.')
