"""Migration farm/0084 (one name is one live site and one department of a site, whatever its capitals; FAC-11) through the
migration executor on a database that already holds rows: with a pair in it the release's pre-flight and the migration itself
stop, naming it, and nothing is changed; once one of the two is renamed the constraints hold, and it goes back."""
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0083_fallow_ack')], [('farm', '0084_names_whatever_their_case')]


class NamesMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def test_a_pair_stops_the_release_by_name_and_nothing_is_renamed(self):
        Site, Hall = self.old.get_model('farm', 'Site'), self.old.get_model('farm', 'ProductionDepartment')
        north = Site.objects.create(name='North', code='N1')
        capitals = Site.objects.create(name='NORTH', code='N2')
        Site.objects.create(name='north', code='N3', is_deleted=True)                       # a deleted one is no clash
        Hall.objects.create(name='Hall A', code='H1', site=north)
        small = Hall.objects.create(name='hall a', code='H2', site=north)
        Hall.objects.create(name='HALL A', code='H3', site=capitals)                        # nor one of another site
        said = ('Sites: North and NORTH are one name but for their capitals: rename all but one of them.',
                'Production departments: Hall A and hall a are one name but for their capitals: rename all but one of them.')
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command('check_pending_constraints', stdout=out)
        for sentence in said:
            self.assertIn(sentence, out.getvalue())
        with self.assertRaises(RuntimeError) as stopped:
            self.migrate(AFTER)
        self.assertEqual(str(stopped.exception), 'farm 0084: nothing was changed. ' + ' '.join(said))
        self.assertEqual(list(Site.objects.order_by('code').values_list('name', flat=True)), ['North', 'NORTH', 'north'])

        Site.objects.filter(pk=capitals.pk).update(name='South')
        Hall.objects.filter(pk=small.pk).update(name='Hall B')
        new = self.migrate(AFTER)
        Site, Hall = new.get_model('farm', 'Site'), new.get_model('farm', 'ProductionDepartment')
        for model, values in ((Site, {'name': 'NORTH', 'code': 'N4'}),
                              (Hall, {'name': 'HALL A', 'code': 'H4', 'site_id': north.pk})):
            with self.subTest(model=model.__name__), self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.create(**values)
        self.migrate(BEFORE)
        self.old.get_model('farm', 'Site').objects.create(name='NORTH', code='N5').delete()     # a pair stops the way on
