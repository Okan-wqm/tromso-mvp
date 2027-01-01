"""Migration hr/0020 (an employee number, and the name of an office department under its parent, is one, whatever its
capitals) through the migration executor on a database that already holds rows: with a pair in it the release's pre-flight
and the migration itself stop, naming it, and nothing is changed; once one of the two is renamed the constraints hold, and
it goes back."""
from datetime import date
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('hr', '0019_proposed_clock_outs')], [('hr', '0020_numbers_and_names_whatever_their_case')]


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
        self.assertEqual(str(stopped.exception), 'hr 0020: nothing was changed. ' + ' '.join(said))

    def refused(self, model, **values):
        with self.subTest(model=model.__name__), self.assertRaises(IntegrityError), transaction.atomic():
            model.objects.create(**values)

    def test_a_pair_stops_the_release_by_name_and_nothing_is_renamed(self):
        Person, Office = self.old.get_model('hr', 'Employee'), self.old.get_model('hr', 'OfficeDepartment')
        Person.objects.create(employee_number='E-1', first_name='Ada', last_name='A', joined_on=date(2026, 1, 5))
        small = Person.objects.create(employee_number='e-1', first_name='Bo', last_name='B', joined_on=date(2026, 1, 5))
        Person.objects.create(employee_number='e-1', first_name='Gone', last_name='G', joined_on=date(2026, 1, 5), is_deleted=True)     # no clash
        top = Office.objects.create(name='Finance', code='F1')
        capitals = Office.objects.create(name='FINANCE', code='F2')                         # two without a parent
        Office.objects.create(name='finance', code='F3', parent=top)                        # nor one under another
        numbers = Person.objects.filter(is_deleted=False).order_by('employee_number').values_list('employee_number', flat=True)
        names = Office.objects.filter(parent=None).order_by('name').values_list('name', flat=True)
        self.stopped(f'Employees: {" and ".join(numbers)} are one but for their capitals: rename all but one of them.',
                     f'Office departments: {" and ".join(names)} are one but for their capitals: rename all but one of them.')
        self.assertEqual(Person.objects.filter(is_deleted=False).count(), 2)

        Person.objects.filter(pk=small.pk).update(employee_number='E-2')
        Office.objects.filter(pk=capitals.pk).update(name='Purchasing')
        new = self.migrate(AFTER)
        self.refused(new.get_model('hr', 'Employee'), employee_number='e-2', first_name='Cy', last_name='C', joined_on=date(2026, 1, 5))
        self.refused(new.get_model('hr', 'OfficeDepartment'), name='finance', code='F4')
        self.refused(new.get_model('hr', 'OfficeDepartment'), name='FINANCE', code='F5', parent_id=top.pk)
        self.migrate(BEFORE)
        self.old.get_model('hr', 'Employee').objects.create(employee_number='e-2', first_name='Di', last_name='D', joined_on=date(2026, 1, 5)).delete()
