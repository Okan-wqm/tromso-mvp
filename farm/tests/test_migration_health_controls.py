"""Migration farm/0089 (the health controls of a year on file, LAW-16) through the migration executor on a database that holds
sites and their visits: what akvakulturdriftsforskriften asks of each production form stands as rows, and it goes back and
forward again."""
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0088_treatment_partial_reason')], [('farm', '0089_health_control_rules')]
# § 62, § 50a and § 50: (production form, from this many fish) -> (controls a year, days before a live delivery)
STATED = {('settefisk', 0): (12, 21), ('matfisk', 3001): (4, None), ('matfisk', 50000): (6, None), ('matfisk', 1000000): (12, None),
          ('stamfisk', 0): (6, None), ('stamfisk', 50): (12, None)}


class HealthControlRulesMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def visits(self, apps):
        return list(apps.get_model('farm', 'HealthEvent').objects.order_by('date').values_list(
            'site__code', 'site__production_form', 'date', 'kind', 'version'))

    def rules(self, apps):
        rows = apps.get_model('farm', 'HealthControlRule').objects.all()
        for row in rows:
            self.assertTrue(row.reference.startswith('Akvakulturdriftsforskriften § '), row.reference)
            self.assertEqual((row.is_deleted, row.version), (False, 1))
        return {(row.production_form, row.from_fish): (row.per_year, row.before_delivery_days) for row in rows}

    def test_what_the_regulation_asks_is_on_file_and_it_goes_back_and_forward(self):
        site = self.old.get_model('farm', 'Site').objects.create(name='Smolt', code='HC-S', type='land_based',
                                                                 production_form='settefisk')
        for month in (9, 10):
            self.old.get_model('farm', 'HealthEvent').objects.create(site=site, date=date(2026, month, 5), kind='vet_visit')
        held = self.visits(self.old)
        self.assertEqual(len(held), 2)

        after = self.migrate(AFTER)
        self.assertEqual(self.rules(after), STATED)
        self.assertEqual(self.visits(after), held)

        after.get_model('farm', 'HealthControlRule').objects.filter(production_form='matfisk').update(per_year=8)
        back = self.migrate(BEFORE)
        self.assertNotIn('health_control_rules', connection.introspection.table_names())
        self.assertEqual(self.visits(back), held)
        self.assertEqual(self.rules(self.migrate(AFTER)), STATED)               # the regulation's again: the farm's went with the table
