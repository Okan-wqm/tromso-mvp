"""Migration core/0032 (one name is one account and one role) through the migration executor on a database that already
holds rows: with a pair in it the release's pre-flight and the migration itself stop, naming the pair, and nothing is
changed; once one of the two is renamed the indexes are there, every row is as it was, and it goes back."""
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('core', '0031_expiry_warning_days')], [('core', '0032_one_name_one_account')]


class OneNameMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def indexes(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexname FROM pg_indexes WHERE indexname LIKE 'uniq_auth_%_folded' ORDER BY 1")
            return [name for (name,) in cursor.fetchall()]

    def test_pairs_stop_the_release_by_name_and_nothing_is_changed(self):
        User, Group = self.old.get_model('auth', 'User'), self.old.get_model('auth', 'Group')
        for name in ('test.lead', 'Test.Lead', 'kari'):
            User.objects.create(username=name)
        for name in ('Vet', 'VET', 'Feeder'):
            Group.objects.create(name=name)
        users = 'Users: test.lead and Test.Lead are one name but for their letters: rename all but one of them.'
        roles = 'Roles: Vet and VET are one name but for their letters: rename all but one of them.'
        out = StringIO()
        with self.assertRaisesMessage(CommandError, '2 finding(s) above would stop the unapplied migrations'):
            call_command('check_pending_constraints', stdout=out)
        self.assertIn(users, out.getvalue())
        self.assertIn(roles, out.getvalue())
        with self.assertRaises(RuntimeError) as stopped:
            self.migrate(AFTER)
        self.assertIn(f'nothing was changed. {users} {roles}', str(stopped.exception))
        self.assertEqual(self.indexes(), [])

        User.objects.filter(username='Test.Lead').update(username='test.lead2')
        Group.objects.filter(name='VET').update(name='Vet, sea')
        kept = (list(User.objects.order_by('pk').values_list()), list(Group.objects.order_by('pk').values_list()))
        call_command('check_pending_constraints', stdout=StringIO())
        self.migrate(AFTER)
        self.assertEqual(self.indexes(), ['uniq_auth_group_name_folded', 'uniq_auth_user_username_folded'])
        self.assertEqual((list(User.objects.order_by('pk').values_list()), list(Group.objects.order_by('pk').values_list())), kept)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Group.objects.create(name='VET')
        self.migrate(BEFORE)
        self.assertEqual(self.indexes(), [])
