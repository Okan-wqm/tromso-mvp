"""Migration reports/0015 (the authority's loss categories, the causes they take and the questions left open; LAW-1) through the
migration executor on a database that already holds rows, as a farm's release finds it: the twelve open questions, one of
them answered by the farm, a question the farm numbered T1 itself, a filed report. 0015 adds its two tables and its rows,
writes no other row, keeps the farm's own T1, and goes back without them."""
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from core.testing import MigrationTestCase

BEFORE = [('reports', '0014_snapshot_scope_version')]
AFTER = [('reports', '0015_loss_categories')]
TABLES = {'regulatory_loss_categories', 'regulatory_loss_placements'}


class LossesMigrationTests(MigrationTestCase):

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # every app back to its leaf, registered before the first step (farm/tests/test_migration_fast_maximum.py)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def rows(self, apps, name):
        """{id: every column} of a model's rows."""
        return {row['id']: row for row in apps.get_model('reports', name).objects.values()}

    def test_it_adds_its_rows_and_writes_no_other(self):
        self.assertFalse(TABLES & set(connection.introspection.table_names()))
        user = self.old.get_model('auth', 'User').objects.create(username='test.user')
        Question = self.old.get_model('reports', 'OpenQuestion')
        self.assertEqual(Question.objects.count(), 12)
        Question.objects.filter(code='Q1').update(status='answered', answer='Their mail', answered_on=date(2026, 11, 5))
        own = Question.objects.create(code='T1', authority='Mattilsynet', affects='Lice', question='Ours?', status='open',
                                      created_by=user)
        site = self.old.get_model('farm', 'Site').objects.create(name='Test Site', code='TS',
                                                                      timezone='Europe/Oslo')
        self.old.get_model('reports', 'Report').objects.create(
            kind='biomass', site=site, period_start=date(2026, 11, 1), contact_name='Test', created_by=user)
        questions, reports = self.rows(self.old, 'OpenQuestion'), self.rows(self.old, 'Report')

        new = self.migrate(AFTER)
        Category, Placement = (new.get_model('reports', name) for name in ('LossCategory', 'LossPlacement'))
        self.assertEqual((Category.objects.count(), Category.objects.exclude(official_code='').count()), (13, 0))
        self.assertEqual((Placement.objects.count(), Placement.objects.exclude(category=None).count()), (44, 27))
        after = self.rows(new, 'OpenQuestion')
        self.assertEqual({pk: row for pk, row in after.items() if pk in questions}, questions)
        self.assertEqual(sorted(row['code'] for pk, row in after.items() if pk not in questions),
                         ['T2', 'T3', 'T4', 'T5', 'T6'])                  # the farm's own T1 stays the only one
        self.assertEqual(self.rows(new, 'Report'), reports)

        # back, with a placement a person made: the tables and the system's questions go, the farm's rows stay
        Placement.objects.filter(kind='mortality', cause='stress').update(category=Category.objects.first(), updated_by=user,
                                                                          updated_at=timezone.now())
        old = self.migrate(BEFORE)
        self.assertFalse(TABLES & set(connection.introspection.table_names()))
        self.assertEqual(self.rows(old, 'OpenQuestion'), questions)
        self.assertIn(own.pk, questions)
        self.assertEqual(self.rows(old, 'Report'), reports)
