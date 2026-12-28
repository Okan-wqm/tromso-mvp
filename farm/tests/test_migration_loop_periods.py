"""Migration farm/0079 (the system a unit was in and the parent of a system, over time; since when a point is inactive) on a
database that already has them: each unit and each system, a deleted one too, has one row since always in what it was in,
the triggers keep every change after, a point inactive by then has no date, and the migration goes back."""
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from core.testing import MigrationTestCase

BEFORE = [('farm', '0078_supplier_number_example')]
AFTER = [('farm', '0079_loop_periods')]


class LoopPeriodsMigrationTests(MigrationTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.old = self.migrate(BEFORE)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))

    def rows(self, apps, name, owner, within):
        return {getattr(row, owner): (getattr(row, within), row.valid_from, row.valid_to)
                for row in apps.get_model('farm', name).objects.filter(valid_to=None)}

    def test_every_unit_and_system_gets_one_row_since_always_and_every_change_after_is_kept(self):
        get = lambda name: self.old.get_model('farm', name).objects       # noqa: E731
        site = get('Site').create(name='Bergen', code='BG')
        hall = get('ProductionDepartment').create(site=site, name='Hall A', code='HA')
        gone = {'is_deleted': True, 'deleted_at': timezone.now()}
        main = get('System').create(name='Main', code='M', site=site)
        loop = get('System').create(name='Loop', code='L', site=site, parent=main)
        old = get('System').create(name='Old', code='O', site=site, parent=main, **gone)
        units = [get('Tank').create(
            name=code, code=code, kind='tank', production_department=hall, water_type='freshwater', shape='circular',
            material='fiberglass', diameter=Decimal(2), depth=Decimal('1.5'), max_density_kg_m3=Decimal(60), **more)
            for code, more in (('T-01', {'system': loop}), ('T-02', {}), ('T-03', {'system': loop, **gone}))]
        point = get('SamplingPoint').create(system=loop, name='Loop', kind='middle', is_active=False)

        new = self.migrate(AFTER)
        self.assertEqual(self.rows(new, 'UnitSystemPeriod', 'unit_id', 'system_id'), {
            units[0].pk: (loop.pk, None, None), units[1].pk: (None, None, None), units[2].pk: (loop.pk, None, None)})
        self.assertEqual(self.rows(new, 'SystemParentPeriod', 'system_id', 'parent_id'), {
            main.pk: (None, None, None), loop.pk: (main.pk, None, None), old.pk: (main.pk, None, None)})
        self.assertIsNone(new.get_model('farm', 'SamplingPoint').objects.get(pk=point.pk).inactive_since)

        with connection.cursor() as cursor:
            cursor.execute('SELECT clock_timestamp()')
            moment = cursor.fetchone()[0]
        new.get_model('farm', 'Tank').objects.filter(pk=units[1].pk).update(system=loop.pk)
        [first, second] = new.get_model('farm', 'UnitSystemPeriod').objects.filter(unit=units[1].pk).order_by('id')
        self.assertEqual((first.system_id, first.valid_from, second.system_id, second.valid_to), (None, None, loop.pk, None))
        self.assertEqual(first.valid_to, second.valid_from)
        self.assertGreaterEqual(second.valid_from, moment)

        back = self.migrate(BEFORE)
        self.assertEqual(back.get_model('farm', 'Tank').objects.get(pk=units[1].pk).system_id, loop.pk)
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('unit_system_periods'), to_regclass('system_parent_periods')")
            self.assertEqual(cursor.fetchone(), (None, None))
