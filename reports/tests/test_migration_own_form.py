"""Migration reports/0017 (LAW-23: a report can be filed through the authority's own web form, and the open question Q7 asks for
what is left of it) through the migration executor on a database that already holds rows: a filed report, and Q7 as the
release finds it. It keeps every report as it was filed, words Q7 again only while it is open and nobody worded it
otherwise, goes back, and does not go back over a report filed through the new way."""
from datetime import date, datetime, timezone

from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE = [('reports', '0016_question_answered_differently')]
AFTER = [('reports', '0017_form_on_the_authoritys_site')]


class OwnFormMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # every app back to its leaf, registered before the first step (farm/tests/test_migration_fast_maximum.py)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)
        self.user = self.old.get_model('auth', 'User').objects.create(username='test.user')
        self.site = self.old.get_model('farm', 'Site').objects.create(name='Test Site', code='TS', timezone='Europe/Oslo')

    def rows(self, apps, name):
        """{id: every column} of a model's rows."""
        return {row['id']: row for row in apps.get_model('reports', name).objects.values()}

    def filed(self, apps, month, channel):
        return apps.get_model('reports', 'Report').objects.create(
            kind='biomass', site_id=self.site.pk, period_start=date(2026, month, 1), contact_name='Test', channel=channel,
            reference='AR1', submitted_at=datetime(2026, month + 1, 5, 9, tzinfo=timezone.utc), submitted_by_id=self.user.pk,
            created_by_id=self.user.pk)

    def test_a_filed_report_keeps_its_way_and_the_open_question_asks_what_is_left(self):
        self.filed(self.old, 5, 'altinn')
        questions, reports = self.rows(self.old, 'OpenQuestion'), self.rows(self.old, 'Report')
        seven = next(pk for pk, row in questions.items() if row['code'] == 'Q7')

        new = self.migrate(AFTER)
        self.assertEqual(self.rows(new, 'Report'), reports)
        after = self.rows(new, 'OpenQuestion')
        self.assertEqual(after[seven]['affects'], 'Yearly stock of a land site, and a site taken into use or emptied (R21)')
        self.assertNotIn('monthly biomass', after[seven]['question'])
        self.assertEqual(after[seven]['version'], questions[seven]['version'] + 1)       # a dialog open on it is told
        worded = ('affects', 'question', 'version')
        self.assertEqual({key: value for key, value in after[seven].items() if key not in worded},
                         {key: value for key, value in questions[seven].items() if key not in worded})
        self.assertEqual({pk: row for pk, row in after.items() if pk != seven},
                         {pk: row for pk, row in questions.items() if pk != seven})

        old = self.migrate(BEFORE)
        back = self.rows(old, 'OpenQuestion')[seven]
        self.assertEqual([back[key] for key in worded[:2]], [questions[seven][key] for key in worded[:2]])
        self.assertEqual(self.rows(old, 'Report'), reports)

    def test_a_question_the_farm_answered_or_worded_itself_is_left_as_it_is(self):
        Question = self.old.get_model('reports', 'OpenQuestion')
        cases = {'answered': {'status': 'answered', 'answer': 'By the API', 'answered_on': date(2026, 12, 1)},
                 'worded': {'question': 'Where is the escape form now?'}}
        first = Question.objects.filter(code='Q7').values().get()
        for name, changed in cases.items():
            with self.subTest(name):
                Question.objects.filter(code='Q7').update(**{**first, **changed})
                kept = self.rows(self.old, 'OpenQuestion')
                self.assertEqual(self.rows(self.migrate(AFTER), 'OpenQuestion'), kept)
                self.assertEqual(self.rows(self.migrate(BEFORE), 'OpenQuestion'), kept)

    def test_it_does_not_go_back_over_a_report_filed_through_the_new_way(self):
        new = self.migrate(AFTER)
        report = self.filed(new, 5, 'form')
        with self.assertRaises(IntegrityError):
            self.migrate(BEFORE)
        self.assertEqual(self.rows(new, 'Report')[report.pk]['channel'], 'form')
