"""inventory 0006 (medicine stock, slice 2; plan/medicine-stock/SPEC.md v2, 2.4, 9.2) on a database that already holds
a ledger: it adds the table of takings for treatments (one per operation, each naming its treatment), schema only, with
no data step. The book reads as it did, the store check is clean, and the migration goes back and forward again."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

from .. import integrity, read
from ..models import InventoryItem
from .helpers import StoreFixtures

BEFORE = [('inventory', '0005_medicine_items')]


class TreatmentDrawsMigrationTests(StoreFixtures, MigrationTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def leaves(self):
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: self.migrate(self.leaves()))

    def tables(self):
        with connection.cursor() as cursor:
            return set(connection.introspection.table_names(cursor))

    def book(self):
        item = InventoryItem.objects.get(feed=self.feed)
        fold = read.folds([item])[item.pk]
        return {bucket: fold.balance(bucket, self.today) for bucket in fold.segments}

    def test_a_ledger_migrates_forward_and_back_unchanged(self):
        self.receive('500', days_ago=5)
        book = self.book()
        self.migrate(BEFORE)                    # the database as the release finds it: no takings table
        self.assertNotIn('inventory_treatment_draws', self.tables())
        self.migrate(self.leaves())
        self.assertIn('inventory_treatment_draws', self.tables())
        self.assertEqual(self.book(), book)
        self.assertEqual(integrity.problems(), [])
        self.migrate(BEFORE)
        self.assertNotIn('inventory_treatment_draws', self.tables())
