"""Migration farm/0093 (how often a water parameter is sampled) through the migration executor on a database that holds the
freshness rows a farm has set: the temperature and the oxygen are sampled every day, nothing else is asked for, the hours the farm
set stay, and it goes back and forward again."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0092_treatment_replaces')], [('farm', '0093_water_sample_days')]


class SampleDaysMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def hours(self, apps):
        return dict(apps.get_model('farm', 'WaterFreshness').objects.values_list('parameter', 'fresh_hours'))

    def days(self, apps):
        return dict(apps.get_model('farm', 'WaterFreshness').objects.exclude(sample_days=None).values_list(
            'parameter', 'sample_days'))

    def test_the_two_of_every_day_are_set_and_what_the_farm_had_set_stays(self):
        self.old.get_model('farm', 'WaterFreshness').objects.filter(parameter='temperature_c').update(fresh_hours=5)
        held = self.hours(self.old)
        self.assertGreater(len(held), 2)

        after = self.migrate(AFTER)
        self.assertEqual(self.days(after), {'temperature_c': 1, 'oxygen_mg_l': 1})
        self.assertEqual(self.hours(after), held)

        self.assertEqual(self.hours(self.migrate(BEFORE)), held)
        self.assertEqual(self.days(self.migrate(AFTER)), {'temperature_c': 1, 'oxygen_mg_l': 1})
