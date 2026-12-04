"""Migrations farm/0061 and core/0027 (the feed plan, the owner's decisions of 30.11.2026) on a database that already has
suppliers and feeds: every supplier there is given 3 delivery days, no feed has its own, the platform settings' row gets
the feed plan's rules (10, 90, 7 and 2 days), and both migrations go back."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

BEFORE = [('farm', '0060_species_optimum_temperature'), ('core', '0026_platform_ration_temperature')]
AFTER = [('farm', '0061_lead_times'), ('core', '0027_feed_plan_settings')]


class LeadTimeMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.old = self.migrate(BEFORE)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))

    def columns(self, table):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, table)}

    def test_suppliers_there_get_3_days_feeds_none_and_the_rules_their_defaults_and_it_goes_back(self):
        Supplier = self.old.get_model('farm', 'Supplier')
        Feed = self.old.get_model('farm', 'Feed')
        mill = Supplier.objects.create(name='Feed mill AS', code='FM', supplies=['feed'])
        feed = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower', manufacturer=mill)
        new = self.migrate(AFTER)
        self.assertEqual(new.get_model('farm', 'Supplier').objects.get(pk=mill.pk).lead_time_days, 3)
        self.assertIsNone(new.get_model('farm', 'Feed').objects.get(pk=feed.pk).lead_time_days)
        row = new.get_model('core', 'PlatformSettings').objects.get()
        self.assertEqual((row.feed_plan_margin_days, row.feed_plan_default_days, row.feed_plan_warning_days,
                          row.feed_plan_order_margin_days), (10, 90, 7, 2))
        self.migrate(BEFORE)
        self.assertNotIn('lead_time_days', self.columns('suppliers'))
        self.assertNotIn('lead_time_days', self.columns('feeds'))
        self.assertNotIn('feed_plan_margin_days', self.columns('platform_settings'))
        self.assertTrue(Supplier.objects.filter(pk=mill.pk).exists())
