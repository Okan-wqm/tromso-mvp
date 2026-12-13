"""Migration farm/0064 (a planned handling's time, a handling rule's longest fast) through the migration executor on a
database that already holds rows (REVIEW-2 of core-fixes-4+5, pre-landing L3; the class rule of the 2026-12-13
migration incident: every RunPython is run on rows by an executor test). From 0063, as a farm's release finds it: the
four starting rules of 0017, one of them changed by the farm, a rule the farm wrote, and a planned harvest, each with
its kept versions (core.versions). 0064 adds both columns and their checks, then gives the starting rules the farm left
as 0017 wrote them their minimum and a day, writes nothing else, adds both keys, empty, to every kept version, and goes
back."""
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

BEFORE = [('farm', '0063_feeding_entered_again')]
AFTER = [('farm', '0064_plan_time_fast_maximum')]


class FastMaximumMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # every app back to its leaf, not farm's alone, and registered before the first step, so a test that fails on
        # the way still leaves the next test in this worker the whole schema (the medicine-stock-1 incident: a test
        # that went back to farm 0026 restored only farm's leaf and left inventory unapplied)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def columns(self, table):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, table)}

    def versions(self, apps, table, row_id):
        return [data for (data,) in apps.get_model('core', 'RowVersion').objects.filter(
            table_name=table, row_id=str(row_id)).values_list('data')]

    def test_the_starting_rules_the_farm_left_get_their_maximum_and_nothing_else_is_written(self):
        get = lambda name: self.old.get_model('farm', name)          # noqa: E731
        Rule = get('HandlingRule')
        starting = {rule.kind: rule for rule in Rule.objects.filter(species__isnull=True, created_by__isnull=True,
                                                                    is_deleted=False)}
        self.assertEqual(set(starting), {'harvest', 'transport', 'grading', 'treatment'})     # 0017's, in every database
        # the farm raised the transport rule's minimum: its rule now
        Rule.objects.filter(pk=starting['transport'].pk).update(min_fasting_hours=30)
        user = self.old.get_model('auth', 'User').objects.create(username='test.vet')
        species = get('Species').objects.create(code='SAL', common_name='Atlantic salmon', scientific_name='Salmo salar',
                                                freshwater=True, saltwater=True)
        written = Rule.objects.create(kind='harvest', species=species, min_fasting_hours=60, note='Our vet.',
                                      created_by=user)
        site = get('Site').objects.create(name='Test Site', code='TS')
        hall = get('ProductionDepartment').objects.create(site=site, name='Test Hall', code='TH')
        unit = get('Tank').objects.create(name='Unit T-01', code='T-01', kind='tank', production_department=hall,
                                          water_type='freshwater', shape='circular', material='fiberglass',
                                          diameter=2, depth=1.5, max_density_kg_m3=60)
        batch = get('Batch').objects.create(code='B-2026-001', species=species, input_stage='fry',
                                            origin='own_hatchery', provenance='farmed', input_date=date(2026, 11, 1))
        facility = get('SlaughterFacility').objects.create(name='Test Slaughter', approval_number='M123')
        plan = get('HandlingPlanItem').objects.create(kind='harvest', date=date(2026, 12, 20), unit=unit, batch=batch,
                                                      planned_count=100, facility=facility)
        self.assertNotIn('max_fasting_hours', self.columns('handling_rules'))
        self.assertTrue(self.versions(self.old, 'handling_rules', starting['harvest'].pk))     # kept already
        self.assertTrue(self.versions(self.old, 'handling_plan_items', plan.pk))

        new = self.migrate(AFTER)
        maxima = dict(new.get_model('farm', 'HandlingRule').objects.filter(
            pk__in=[rule.pk for rule in starting.values()]).values_list('kind', 'max_fasting_hours'))
        self.assertEqual(maxima, {'harvest': 96, 'transport': None, 'grading': 48, 'treatment': 48})
        self.assertIsNone(new.get_model('farm', 'HandlingRule').objects.get(pk=written.pk).max_fasting_hours)
        self.assertIsNone(new.get_model('farm', 'HandlingPlanItem').objects.get(pk=plan.pk).time)
        # every version kept before has both keys, empty, so a plan from a past start reads them as the columns
        for table, row_id, key in (('handling_rules', starting['transport'].pk, 'max_fasting_hours'),
                                   ('handling_rules', written.pk, 'max_fasting_hours'),
                                   ('handling_plan_items', plan.pk, 'time')):
            with self.subTest(table=table, key=key):
                found = self.versions(new, table, row_id)
                self.assertTrue(found)
                self.assertTrue(all(key in data and data[key] in (None, 96, 48) for data in found), found)

        self.migrate(BEFORE)
        self.assertNotIn('max_fasting_hours', self.columns('handling_rules'))
        self.assertNotIn('time', self.columns('handling_plan_items'))
        self.assertFalse(any('max_fasting_hours' in data for data in
                             self.versions(self.old, 'handling_rules', starting['harvest'].pk)))

    def test_its_steps_write_no_row_before_the_last_alter(self):
        """The class rule (2026-12-13): every schema step before the first write, so no ALTER meets a row's pending
        trigger events in the same transaction."""
        from importlib import import_module

        from django.db import migrations

        from core.operations import RewriteVersions
        operations = import_module('farm.migrations.0064_plan_time_fast_maximum').Migration.operations
        writes = [index for index, step in enumerate(operations) if isinstance(step, (migrations.RunPython,
                                                                                     RewriteVersions))]
        schema = [index for index, step in enumerate(operations) if isinstance(step, (migrations.AddField,
                                                                                     migrations.AddConstraint))]
        self.assertTrue(writes and schema)
        self.assertLess(max(schema), min(writes))
