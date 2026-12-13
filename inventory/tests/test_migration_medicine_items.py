"""inventory 0005 and core 0031 (medicine stock, slice 1) on a database that already holds a ledger: feed items, lots,
deliveries with a cost, a transfer between two sites of two zones, an issue and counts. 0005 adds the medicine link,
remakes the item's checks and removes and adds again the generated `category` (Django refuses to alter its expression);
core 0031 adds the expiry warning days. Schema only, with no data step (the rule of the 2026-12-13 migration incident):
every existing row meets the new checks, every item reads 'feed' again, the book reads as it did, and both go back."""
from datetime import time

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from core.testing import MigrationTestCase

from .. import integrity, read, services
from ..models import InventoryItem, StorageLocation
from .helpers import D, StoreFixtures

BEFORE = [('inventory', '0004_place_existing'), ('core', '0030_platform_ration_temperature_age')]


def rows(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


class MedicineItemsMigrationTests(StoreFixtures, MigrationTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def leaves(self):
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: self.migrate(self.leaves()))

    def columns(self, table):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, table)}

    def book(self):
        item = InventoryItem.objects.get(feed=self.feed)
        fold = read.folds([item])[item.pk]
        return {bucket: fold.balance(bucket, self.today) for bucket in fold.segments}

    def test_a_feed_ledger_migrates_forward_and_back_unchanged(self):
        from farm.models import Site
        Site.objects.filter(pk=self.tromso.pk).update(timezone='Europe/London')     # another zone than the company's
        self.tromso, self.far = Site.objects.get(pk=self.tromso.pk), StorageLocation.objects.get(pk=self.far.pk)
        self.receive('500', days_ago=5, cost='12.5', currency='NOK')
        self.receive('300', days_ago=5, location=self.far)
        lot = self.lot()
        services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(4),
                          quantity=D(200))
        services.issue(self.user, location=self.store, lot=lot, day=self.day(4), quantity=D(100), reason='samples')
        services.count(self.user, location=self.store, day=self.day(3), lines=[(lot, D(190))], at=time(18, 0))
        book = self.book()
        self.assertEqual(book, {(self.store.pk, lot.pk): D(190), (self.far.pk, lot.pk): D(500)})

        self.migrate(BEFORE)                    # the database as the release finds it: the ledger, no medicine column
        self.assertNotIn('medicine_id', self.columns('inventory_items'))
        self.assertNotIn('expiry_warning_days', self.columns('platform_settings'))
        self.migrate(self.leaves())
        self.assertIn('medicine_id', self.columns('inventory_items'))
        self.assertEqual(rows('SELECT category, unit, medicine_id FROM inventory_items'), [('feed', 'kg', None)])
        self.assertEqual(rows('SELECT expiry_warning_days FROM platform_settings'), [(30,)])
        self.assertEqual(self.book(), book)
        self.assertEqual(integrity.problems(), [])
        # the delivery's supplier still supplies feed, read from the generated column added again
        self.assertEqual(rows("SELECT count(*) FROM inventory_lines l JOIN inventory_lots t ON t.id = l.lot_id "
                              "JOIN inventory_items i ON i.id = t.item_id WHERE i.category = 'feed'"), [(6,)])
        # ... and through the ORM, as the supplier's kept categories read it (REVIEW-slice1 L8): the mill keeps feed
        from django.core.exceptions import ValidationError
        from farm.models import Supplier
        mill = Supplier.objects.get(pk=self.mill.pk)
        mill.supplies = ['transport']
        with self.assertRaises(ValidationError) as caught:
            mill.full_clean()
        self.assertIn('2 deliveries and returns of the store name it for “Feed”: keep it ticked.',
                      caught.exception.message_dict['supplies'])

        self.migrate(BEFORE)
        self.assertNotIn('medicine_id', self.columns('inventory_items'))
        self.assertEqual(rows('SELECT category FROM inventory_items'), [('feed',)])
        self.assertEqual(rows('SELECT count(*) FROM inventory_operations'), [(5,)])
