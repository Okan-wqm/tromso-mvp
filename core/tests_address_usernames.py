"""A username is never an e-mail address (REVIEW-12b M1, 12b-G1; a go-live gate: before the first real account). Every
row of the activity log keeps the username of who wrote it for good (`user_name`, docs/erasure.md), and every History
tab, the activity log and the knowledge pages print it to colleagues: an address there could never be erased. The Users
form refused nothing ("Letters, digits and @ . + - _ only"); now it refuses "@" on its field, every way an account is
made or renamed is held to the same rule (core.people.refuse_address_username: `createsuperuser` stops with the
sentence), an account named so before the rule still signs in and is saved until a person renames it, and
`manage.py check --database default` counts such accounts (core.W007)."""
from io import StringIO

from django.contrib.auth import get_user_model
from django.core import checks
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from .tests import AdminTestCase, user_data

SAID = ('A username cannot be an e-mail address: it is shown on every record the person saves and kept in the activity '
        'log for good. Use a name such as kari.nordmann, without @.')


class UsersFormTests(AdminTestCase):
    def test_a_new_account_named_by_an_address_is_refused_on_its_field(self):
        sent = self.client.post(reverse('core:user_create'), user_data(username='kari.nordmann@farm.no'))
        self.assertNotEqual(sent.status_code, 302, 'saved')
        self.assertEqual(sent.context['form'].errors['username'], [SAID])
        self.assertFalse(get_user_model().objects.filter(username__contains='@').exists())

    def test_an_account_is_not_renamed_to_an_address(self):
        self.client.post(reverse('core:user_create'), user_data())
        kari = get_user_model().objects.get(username='kari')
        sent = self.client.post(reverse('core:user_edit', args=[kari.pk]),
                                user_data(username='kari@farm.no'))
        self.assertNotEqual(sent.status_code, 302, 'saved')
        self.assertIn(SAID, sent.context['form'].errors['username'])
        kari.refresh_from_db()
        self.assertEqual(kari.username, 'kari')

    def test_the_help_says_so(self):
        form = self.client.get(reverse('core:user_create')).context['form']
        self.assertIn('never an e-mail address', str(form.fields['username'].help_text))
        self.assertNotIn('@', str(form.fields['username'].help_text))


class EveryWayInTests(TestCase):
    def test_createsuperuser_stops_with_the_sentence(self):
        with self.assertRaises(CommandError) as caught:
            call_command('createsuperuser', interactive=False, username='owner@farm.no', email='owner@farm.no',
                         stdout=StringIO(), stderr=StringIO())
        self.assertIn(SAID, str(caught.exception))
        self.assertFalse(get_user_model().objects.filter(username='owner@farm.no').exists())
        call_command('createsuperuser', interactive=False, username='owner', email='owner@farm.no', stdout=StringIO())
        self.assertTrue(get_user_model().objects.filter(username='owner', is_superuser=True).exists())

    def test_a_script_cannot_make_or_rename_one_either(self):
        users = get_user_model().objects
        with self.assertRaises(ValidationError):
            users.create_user('ola@farm.no', 'ola@farm.no', 'x')
        ola = users.create_user('ola', 'ola@farm.no', 'x')
        ola.username = 'ola@farm.no'
        with self.assertRaises(ValidationError):
            ola.save()
        self.assertEqual(users.get(pk=ola.pk).username, 'ola')

    def test_an_account_named_so_before_the_rule_still_signs_in_and_is_saved(self):
        users = get_user_model().objects
        old = users.create_user('old', 'old@farm.no', 'pass-word-123')
        users.filter(pk=old.pk).update(username='old@farm.no')                  # as the database may hold it
        self.assertTrue(self.client.login(username='old@farm.no', password='pass-word-123'))   # last_login saved
        old = users.get(pk=old.pk)
        old.first_name = 'Old'
        old.save()
        old.username = 'old.account'                                           # renamed by a person
        old.save()
        self.assertEqual(users.get(pk=old.pk).username, 'old.account')


def address_usernames():
    return [found for found in checks.run_checks(tags=[checks.Tags.database], databases=['default'])
            if found.id == 'core.W007']


class CheckTests(TestCase):
    def test_the_database_check_counts_them_and_names_none(self):
        self.assertEqual(address_usernames(), [])
        users = get_user_model().objects
        for name in ('a', 'b'):
            user = users.create_user(name, f'{name}@farm.no', 'x')
            users.filter(pk=user.pk).update(username=f'{name}@farm.no')
        found = address_usernames()
        self.assertEqual(len(found), 1, 'core.W007 counts them')
        warning = found[0]
        self.assertEqual(warning.id, 'core.W007')
        self.assertIn('2 account(s)', warning.msg)
        self.assertNotIn('farm.no', warning.msg + warning.hint)
