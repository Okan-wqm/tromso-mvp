"""The release's pre-flight of pending CHECK constraints (core/management/commands/check_pending_constraints.py, run by
deploy/web/release.sh before it migrates) reads each CHECK on the model as its migration's earlier steps leave it. The
populated upgrade rehearsal (scripts/upgrade_rehearsal.sh) found it reading farm 0065's check of `purpose` on the model
from before 0065, which has no such field: a FieldError, and the release would have stopped before migrating anything.
farm 0064 adds a column and its check the same way. Now such a CHECK is "tried by the migration itself" (its column does
not exist yet), and a CHECK on a column that exists is still tried against the rows."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from core.management.commands import check_pending_constraints
from core.management.commands.check_pending_constraints import pending_checks

BEFORE = [('farm', '0064_plan_time_fast_maximum')]


class SameMigrationColumnTests(TransactionTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def setUp(self):
        # every app back to its leaf, not farm's alone, whatever the test did (the medicine-stock-1 incident)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))

    def test_a_check_on_a_column_its_own_migration_adds_is_left_to_the_migration(self):
        self.migrate(BEFORE)
        migration = MigrationExecutor(connection).loader.graph.nodes[('farm', '0065_harvest_purpose')]
        try:
            found = pending_checks(connection, [(migration, False)])
        except Exception as error:                      # noqa: BLE001  the release's pre-flight must never crash on it
            self.fail(f'the pre-flight stopped on farm 0065: {error!r}')
        self.assertEqual([(name, count) for _migration, name, count in found], [('chk_harvest_records_purpose', None)])

    def test_each_check_is_read_on_the_model_its_migrations_earlier_steps_leave(self):
        checks_in_order = getattr(check_pending_constraints, 'checks_in_order', None)
        self.assertIsNotNone(checks_in_order, 'the pre-flight reads each CHECK on the model of its point in the migration')
        executor = MigrationExecutor(connection)
        migration = executor.loader.graph.nodes[('farm', '0064_plan_time_fast_maximum')]
        before = executor.loader.project_state(('farm', '0064_plan_time_fast_maximum'), at_end=False)
        found = checks_in_order(migration, before)
        self.assertEqual([operation.constraint.name for operation, _state in found],
                         ['chk_handling_rules_max_hours', 'chk_handling_rules_max_not_below_min'])
        for _operation, state in found:
            fields = {field.name for field in state.apps.get_model('farm', 'HandlingRule')._meta.get_fields()}
            self.assertIn('max_fasting_hours', fields)
        self.assertNotIn('max_fasting_hours',
                         {field.name for field in before.apps.get_model('farm', 'HandlingRule')._meta.get_fields()})
