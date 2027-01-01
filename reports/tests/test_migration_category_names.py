"""Migration reports/0019 (the name of a loss category of a kind is one, whatever its capitals) through the migration
executor on a database that already holds rows: with a pair in it the release's pre-flight and the migration itself stop,
naming it, and nothing is changed; once one of the two is renamed the constraints hold, and it goes back."""
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('reports', '0018_settings_in_force')], [('reports', '0019_category_names_whatever_their_case')]


class NamesMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def stopped(self, *said):
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command('check_pending_constraints', stdout=out)
        for sentence in said:
            self.assertIn(sentence, out.getvalue())
        with self.assertRaises(RuntimeError) as stopped:
            self.migrate(AFTER)
        self.assertEqual(str(stopped.exception), 'reports 0019: nothing was changed. ' + ' '.join(said))

    def refused(self, model, **values):
        with self.subTest(model=model.__name__), self.assertRaises(IntegrityError), transaction.atomic():
            model.objects.create(**values)

    def test_a_pair_stops_the_release_by_name_and_nothing_is_renamed(self):
        Category = self.old.get_model('reports', 'LossCategory')
        kinds = ('mortality', 'cull')
        Category.objects.create(kind=kinds[0], name='Winter wounds')
        small = Category.objects.create(kind=kinds[0], name='winter wounds')
        Category.objects.create(kind=kinds[1], name='WINTER WOUNDS')                        # one of another kind is no clash
        names = list(Category.objects.filter(name__iexact='winter wounds', kind=kinds[0]).order_by('name')
                     .values_list('name', flat=True))
        self.stopped(f'Loss categories: {" and ".join(names)} are one but for their capitals: rename all but one of them.')

        Category.objects.filter(pk=small.pk).update(name='Sores')
        new = self.migrate(AFTER)
        self.refused(new.get_model('reports', 'LossCategory'), kind=kinds[0], name='SORES')
        self.migrate(BEFORE)
        self.old.get_model('reports', 'LossCategory').objects.create(kind=kinds[0], name='SORES').delete()
