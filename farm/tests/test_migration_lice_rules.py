"""Migration farm/0087 (the sea-lice limits on file, LAW-14) through the migration executor on a database that holds sites: the
limits and samples the code had as constants stand as rows of the two areas, no site gets one of its own, and it goes back and
forward again."""
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0086_event_assessments')], [('farm', '0087_lice_rules')]
# lakselusforskriften § 8, and Vedlegg 1 points 2 and 3: (what, area, first week, last week) -> the value
STATED = {
    ('limit', 'south', 1, 53): Decimal('0.5'), ('limit', 'south', 16, 21): Decimal('0.2'),
    ('limit', 'north', 1, 53): Decimal('0.5'), ('limit', 'north', 21, 26): Decimal('0.2'),
    ('sample', 'south', 1, 53): Decimal(10), ('sample', 'south', 14, 21): Decimal(20),
    ('sample', 'north', 1, 53): Decimal(10), ('sample', 'north', 19, 26): Decimal(20),
}


class LiceRulesMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def sites(self, apps):
        return list(apps.get_model('farm', 'Site').objects.order_by('code').values_list('code', 'type', 'lice_area', 'version'))

    def rules(self, apps):
        rows = apps.get_model('farm', 'LiceRule').objects.all()
        for row in rows:
            self.assertEqual((row.site_id, row.in_place, row.valid_from, row.valid_to, row.is_deleted, row.version),
                             (None, False, None, None, False, 1))
            self.assertIn('akselusforskriften', row.reference)
        return {(row.kind, row.area, row.first_week, row.last_week): row.value for row in rows}

    def test_what_the_regulation_states_is_on_file_and_it_goes_back_and_forward(self):
        Site = self.old.get_model('farm', 'Site')
        for code, area in (('S', 'south'), ('N', 'north')):
            Site.objects.create(name=f'Lice {code}', code=f'LR-{code}', type='sea_cage', lice_area=area, latitude=60, longitude=5)
        held = self.sites(self.old)

        after = self.migrate(AFTER)
        self.assertEqual(self.rules(after), STATED)
        self.assertEqual(self.sites(after), held)

        site = after.get_model('farm', 'Site').objects.get(code='LR-S')         # a site's own row does not keep it from going back
        after.get_model('farm', 'LiceRule').objects.create(kind='limit', area='', site=site, value=Decimal('0.1'))
        back = self.migrate(BEFORE)
        self.assertNotIn('lice_rules', connection.introspection.table_names())
        self.assertEqual(self.sites(back), held)
        self.assertEqual(self.rules(self.migrate(AFTER)), STATED)
