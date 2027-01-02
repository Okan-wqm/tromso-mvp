"""Migration farm/0101 (under what value a water value typed is asked about) through the migration executor on a database that holds the
freshness rows a farm has set: the alkalinity has its limit, the rest are never asked about, what the farm set stays, and it goes back and
forward again."""
from decimal import Decimal
from importlib import import_module

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0100_water_limit_stages')], [('farm', '0101_water_ask_below')]


class AskBelowMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def kept(self, apps):
        return sorted(apps.get_model('farm', 'WaterFreshness').objects.values_list('parameter', 'fresh_hours', 'sample_days', 'ask_change'))

    def asked(self, apps):
        return dict(apps.get_model('farm', 'WaterFreshness').objects.exclude(ask_below=None).values_list('parameter', 'ask_below'))

    def test_the_seeded_limits_are_set_and_what_the_farm_had_set_stays(self):
        self.old.get_model('farm', 'WaterFreshness').objects.filter(parameter='ph').update(fresh_hours=5, sample_days=3, ask_change=2)
        held = self.kept(self.old)
        self.assertIn(('ph', 5, 3, Decimal(2)), held)
        seeded = {parameter: Decimal(change) for parameter, change in import_module('farm.migrations.0101_water_ask_below').BELOW.items()}
        self.assertLess(len(seeded), len(held))                     # some are never asked about

        after = self.migrate(AFTER)
        self.assertEqual(self.asked(after), seeded)
        self.assertEqual(self.kept(after), held)

        self.assertEqual(self.kept(self.migrate(BEFORE)), held)
        self.assertEqual(self.asked(self.migrate(AFTER)), seeded)
