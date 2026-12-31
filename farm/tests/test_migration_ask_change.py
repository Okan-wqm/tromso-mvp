"""Migration farm/0094 (how far from the last value a water value typed is asked about) through the migration executor on a database
that holds the freshness rows a farm has set: the wide limits are set on the parameters that have one, the rest are never asked about,
the hours and the days the farm set stay, and it goes back and forward again."""
from decimal import Decimal
from importlib import import_module

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0093_water_sample_days')], [('farm', '0094_water_ask_change')]


class AskChangeMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def kept(self, apps):
        return sorted(apps.get_model('farm', 'WaterFreshness').objects.values_list('parameter', 'fresh_hours', 'sample_days'))

    def asked(self, apps):
        return dict(apps.get_model('farm', 'WaterFreshness').objects.exclude(ask_change=None).values_list('parameter', 'ask_change'))

    def test_the_seeded_limits_are_set_and_what_the_farm_had_set_stays(self):
        self.old.get_model('farm', 'WaterFreshness').objects.filter(parameter='ph').update(fresh_hours=5, sample_days=3)
        held = self.kept(self.old)
        self.assertIn(('ph', 5, 3), held)
        seeded = {parameter: Decimal(change) for parameter, change in import_module('farm.migrations.0094_water_ask_change').FAR.items()}
        self.assertLess(len(seeded), len(held))                     # some are never asked about

        after = self.migrate(AFTER)
        self.assertEqual(self.asked(after), seeded)
        self.assertEqual(self.kept(after), held)

        self.assertEqual(self.kept(self.migrate(BEFORE)), held)
        self.assertEqual(self.asked(self.migrate(AFTER)), seeded)
