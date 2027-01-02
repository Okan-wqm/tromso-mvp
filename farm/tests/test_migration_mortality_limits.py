"""Migrations farm/0098 and 0099 (the limits deaths are judged by, and whether an event was serious for the fish's welfare) through
the migration executor on a database that holds deaths and events: the seeded limits stand, each in order, every event reads "not
answered", and it goes back and forward again."""
from datetime import date
from decimal import Decimal as D

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0097_outlet_share_said')], [('farm', '0108_serious_welfare')]
# (fish, from g): (raised, critical on a day; raised, critical in seven days), %
STATED = {('production', D(0)): (D('0.2'), D(1), D(1), D(3)), ('production', D(1)): (D('0.05'), D('0.5'), D('0.35'), D(1)),
          ('production', D(500)): (D('0.025'), D('0.25'), D('0.175'), D(1)), ('cleaner_fish', D(0)): (D('0.05'), D('0.5'), D('0.35'), D(1))}


class MortalityLimitsMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def limits(self, apps):
        rows = apps.get_model('farm', 'MortalityLimit').objects.all()
        self.assertTrue(all(row.reference and not row.is_deleted and row.version == 1 for row in rows))
        return {(row.target, row.from_weight_g): (row.day_warning, row.day_critical, row.week_warning, row.week_critical) for row in rows}

    def test_the_limits_stand_and_no_event_has_been_answered_for(self):
        site = self.old.get_model('farm', 'Site').objects.create(name='Smolt', code='ML-S', type='land_based')
        self.old.get_model('farm', 'HealthEvent').objects.create(site=site, date=date(2026, 9, 5), kind='mortality')
        after = self.migrate(AFTER)
        self.assertEqual(self.limits(after), STATED)
        events = after.get_model('farm', 'HealthEvent').objects
        self.assertEqual(list(events.values_list('kind', 'serious_welfare', 'version')), [('mortality', None, 1)])
        after.get_model('farm', 'MortalityLimit').objects.update(week_critical=5)
        back = self.migrate(BEFORE)
        self.assertNotIn('mortality_limits', connection.introspection.table_names())
        self.assertEqual(back.get_model('farm', 'HealthEvent').objects.count(), 1)
        self.assertEqual(self.limits(self.migrate(AFTER)), STATED)
