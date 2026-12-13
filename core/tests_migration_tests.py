"""A test that migrates the schema back and forth commits its DDL (a TransactionTestCase), so it must leave every app at
its leaf whatever its order in a shard: one that restored only its own app (farm's leaf) left inventory 0005, which
depends on farm 0063, unapplied for the tests after it (stack run 49090560393, shard 5). Every such test stands on
core.testing.MigrationTestCase, which migrates every app to its leaf after the test and asserts it; this finds one that
does not. A TestCase that migrates inside its own transaction is rolled back with it and is not concerned."""
import ast
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase

from core.testing import MigrationTestCase

SKIP = {'node_modules', '.venv', 'static', 'media', '.git', 'chemcore', 'sensors-ingest', 'frontend'}


def test_modules():
    """Every test module of the project's apps (test*.py, tests*.py), outside what is not Python of ours."""
    base = Path(settings.BASE_DIR)
    for path in sorted(base.rglob('*.py')):
        parts = path.relative_to(base).parts
        if set(parts) & SKIP or not (path.name.startswith('test') or path.name.startswith('tests')):
            continue
        yield path


def committing_migration_tests():
    """['app/tests/test_x.py: Class']: the classes that run the migration executor and stand on TransactionTestCase
    itself rather than on core.testing.MigrationTestCase."""
    base = Path(settings.BASE_DIR)
    found = []
    for path in test_modules():
        text = path.read_text(encoding='utf-8')
        if 'MigrationExecutor' not in text:
            continue
        for node in ast.parse(text).body:
            if not isinstance(node, ast.ClassDef) or 'MigrationExecutor' not in (ast.get_source_segment(text, node) or ''):
                continue
            bases = {base_node.id if isinstance(base_node, ast.Name) else getattr(base_node, 'attr', '')
                     for base_node in node.bases}
            if 'TransactionTestCase' in bases and 'MigrationTestCase' not in bases:
                found.append(f'{path.relative_to(base).as_posix()}: {node.name}')
    return found


class MigrationTestsRestoreTheSchemaTests(SimpleTestCase):
    def test_every_committing_test_that_migrates_stands_on_the_base_that_restores_every_app(self):
        found = committing_migration_tests()
        self.assertEqual(found, [], 'a TransactionTestCase that runs the migration executor stands on '
                                    'core.testing.MigrationTestCase, which puts every app back at its leaf after it')

    def test_the_guard_reads_the_test_modules(self):
        # the guard is not blind: it finds the test modules that run the executor, and this very module
        modules = [path.name for path in test_modules()]
        self.assertIn('tests_migration_tests.py', modules)
        self.assertIn('test_migration_withdrawal_acknowledgements.py', modules)


class RestoreSchemaTests(MigrationTestCase):
    """REVIEW-slice1 L7: the base heals the incident itself. farm taken back below 0063 and forward to farm's own leaf
    leaves inventory 0005 (which depends on farm 0063) unapplied, as test_migration_withdrawal_acknowledgements did in
    stack run 49090560393; `schema_behind_leaves` names it and `restore_schema` puts it back."""

    def columns(self, table):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, table)}

    def test_the_schema_left_behind_is_named_and_restored(self):
        from django.db.migrations.executor import MigrationExecutor

        from core.testing import restore_schema, schema_behind_leaves
        executor = MigrationExecutor(connection)
        executor.migrate([('farm', '0062_site_closed_on')])
        executor = MigrationExecutor(connection)
        executor.migrate([node for node in executor.loader.graph.leaf_nodes() if node[0] == 'farm'])
        self.assertIn(('inventory', '0005_medicine_items'), schema_behind_leaves())
        self.assertNotIn('medicine_id', self.columns('inventory_items'))
        restore_schema()
        self.assertEqual(schema_behind_leaves(), [])
        self.assertIn('medicine_id', self.columns('inventory_items'))
