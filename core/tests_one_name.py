"""One name is one account and one role, however its letters are written (1-G10; core.people.same_name, the unique indexes
of core 0032): Test.Lead beside test.lead, and the roles Vet, vet and VET, were all made, and a list or the activity log
then named one for the other."""
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.urls import reverse

from .find import fold, folded
from .people import same_name
from .tests import user_data

SAID = '{} is this name already: capital and small letters make no other name.'


class OneNameTests(TestCase):
    def setUp(self):
        self.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(self.root)
        self.lead = get_user_model().objects.create_user('test.lead', 'lead@example.com', 'x')
        self.vet = Group.objects.create(name='Vet')

    def errors(self, url, field, **data):
        response = self.client.post(url, data)
        return [] if response.status_code == 302 else response.context['form'].errors.get(field, [])

    def test_a_second_account_with_other_letters_is_refused_and_the_first_named(self):
        for name in ('Test.Lead', 'TEST.LEAD'):
            self.assertEqual(self.errors(reverse('core:user_create'), 'username', **user_data(username=name)),
                             [SAID.format('test.lead')], name)
        self.assertEqual(self.errors(reverse('core:user_create'), 'username', **user_data(username='test.lead')),
                         ['A user with that username already exists.'])                 # the very same name: as it was
        kari = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
        self.assertEqual(self.errors(reverse('core:user_edit', args=[kari.pk]), 'username',
                                     **user_data(username='Test.Lead')), [SAID.format('test.lead')])
        # an account keeps its own name, and may change how it is written
        self.assertEqual(self.errors(reverse('core:user_edit', args=[self.lead.pk]), 'username',
                                     **user_data(username='Test.Lead', email='lead@example.com')), [])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.username, 'Test.Lead')

    def test_a_second_role_with_other_letters_is_refused_the_turkish_i_included(self):
        Group.objects.create(name='İzleyici')
        for name, first in (('VET', 'Vet'), (' vet ', 'Vet'), ('izleyici', 'İzleyici'), ('IZLEYICI', 'İzleyici')):
            self.assertEqual(self.errors(reverse('core:group_create'), 'name', name=name), [SAID.format(first)], name)
        self.assertEqual(self.errors(reverse('core:group_edit', args=[self.vet.pk]), 'name', name='VET'), [])
        self.assertEqual(self.errors(reverse('core:group_create'), 'name', name='Vets'), [])

    def test_two_saved_at_once_leave_one_and_the_second_is_told_on_the_field(self):
        """Both pass the form's checks; the database refuses the second, the same name too (it was a server error)."""
        for name in ('Test.Lead', 'test.lead'):
            with mock.patch('core.forms.refuse_same_name'), mock.patch('django.forms.models.BaseModelForm.validate_unique'):
                self.assertEqual(self.errors(reverse('core:user_create'), 'username', **user_data(username=name)),
                                 [SAID.format(name)])
        with mock.patch('core.forms.refuse_same_name'), mock.patch('django.forms.models.BaseModelForm.validate_unique'):
            self.assertEqual(self.errors(reverse('core:group_create'), 'name', name='VET'), [SAID.format('VET')])

    def test_the_database_folds_as_every_search_does(self):
        """The migration keeps the expression as it was that day: it must stay core.find.folded's."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexname, pg_get_expr(i.indexprs, i.indrelid) FROM pg_index i "
                           "JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_indexes p ON p.indexname = c.relname "
                           "WHERE c.relname IN ('uniq_auth_user_username_folded', 'uniq_auth_group_name_folded')")
            self.assertEqual(len(cursor.fetchall()), 2)
        for first, second in (('Ærfugl', 'ærfugl'), ('ILIK', 'ılık'), ('CO₂', 'co2'), ('A\u030Ase', 'åse')):
            self.assertEqual(fold(first), fold(second))
            role = Group.objects.create(name=first)
            self.assertEqual(Group.objects.annotate(folded=folded('name')).get(pk=role.pk).folded, fold(first))
            self.assertEqual(same_name(Group, 'name', second), role)
            with self.assertRaises(IntegrityError), transaction.atomic():
                Group.objects.create(name=second)
        Group.objects.create(name='Çift')
        Group.objects.create(name='Cift')                       # another letter is another name

    def test_a_preset_role_written_otherwise_is_the_role_there_is(self):
        kept = Group.objects.create(name='production WORKER')
        call_command('ready_roles', 'production-worker', stdout=StringIO())
        self.assertEqual(same_name(Group, 'name', 'Production worker'), kept)
        self.assertFalse(kept.permissions.exists())             # left as it is, whatever was changed in it
        found = Group.objects.create(name='research collaborator')
        call_command('ready_roles', 'research-collaborator', stdout=StringIO())
        self.assertEqual(same_name(Group, 'name', 'Research collaborator'), found)
