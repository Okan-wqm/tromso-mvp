"""Migration reports/0018 (a filed report keeps the platform settings it was worked out by) through the migration executor on a
database that already holds a filed report, as a farm's release finds it. The report keeps what it filed and gets the one
setting whose value then is known, the 30 days a weighing counted while the code held them; the trigger that keeps what was
filed from being changed still stands; and it goes back."""
from datetime import date, datetime, timezone

from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE = [('reports', '0017_form_on_the_authoritys_site')]
AFTER = [('reports', '0018_settings_in_force')]


class SettingsInForceMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # every app back to its leaf, registered before the first step (farm/tests/test_migration_fast_maximum.py)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def snapshots(self, apps):
        return list(apps.get_model('reports', 'ReportSnapshot').objects.values())

    def test_a_report_filed_before_it_keeps_what_it_filed_and_gets_the_days_the_code_held(self):
        user = self.old.get_model('auth', 'User').objects.create(username='test.user')
        site = self.old.get_model('farm', 'Site').objects.create(name='Test Site', code='TS', timezone='Europe/Oslo')
        report = self.old.get_model('reports', 'Report').objects.create(
            kind='biomass', site_id=site.pk, period_start=date(2026, 9, 1), contact_name='Test', channel='api', reference='AR1',
            submitted_at=datetime(2026, 10, 5, 9, tzinfo=timezone.utc), submitted_by_id=user.pk, created_by_id=user.pk)
        self.old.get_model('reports', 'ReportSnapshot').objects.create(
            report=report, format_version=1, content={'kind': 'biomass'}, content_sha256='a' * 64, sources_fingerprint='b' * 64,
            scope_version=2)
        filed, = self.snapshots(self.old)

        new = self.migrate(AFTER)
        self.assertEqual(self.snapshots(new), [{**filed, 'rules': {'report_weighing_days': 30}}])
        with self.assertRaises(DatabaseError), transaction.atomic():
            new.get_model('reports', 'ReportSnapshot').objects.update(rules={'report_weighing_days': 20})

        self.assertEqual(self.snapshots(self.migrate(BEFORE)), [filed])
