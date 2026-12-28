"""0-G5: an edit of a record without a version (a person's account, a role: Django's own tables) that crossed another
one. The page saved everything it had shown, so admin 2, whose page was open since before, took away the role admin 1 had
just given while putting an address right, without a word (and gave back a right just taken). Its form now carries a mark
of what it showed (core.crud.TabbedForm.mark), compared under the record's lock."""
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.urls import reverse

from core.crud import SHOWN
from core.models import AuditLog
from core.tests_noop_edits import Posted

CHANGED = 'Someone else changed this {} while you were editing it.'


def drawn(page):
    """{name: [values]} of what the page's edit form posts, as a browser sends it."""
    parser = Posted()
    parser.feed(page.content.decode())
    form = next(each for each in parser.forms if any(name == SHOWN for name, _value in each))
    sent = {}
    for name, value in form:
        sent.setdefault(name, []).append(value)
    return sent


class CrossedAccountEditTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admins = [Client(), Client()]
        for number, client in enumerate(self.admins):
            client.force_login(User.objects.create_superuser(f'admin{number}', f'admin{number}@example.com', 'x'))
        self.vet, self.feeder = Group.objects.create(name='Vet'), Group.objects.create(name='Feeder')
        self.kari = User.objects.create_user('kari', 'kari@example.com')
        self.kari.groups.add(self.feeder)
        self.url = reverse('core:user_edit', args=[self.kari.pk])

    def test_a_role_given_meanwhile_stays_and_the_second_admin_is_told(self):
        opened = drawn(self.admins[1].get(self.url))
        given = drawn(self.admins[0].get(self.url))
        self.admins[0].post(self.url, {**given, 'groups': [self.feeder.pk, self.vet.pk]})
        page = self.admins[1].post(self.url, {**opened, 'email': 'kari@farm.example'}, follow=True)
        self.assertContains(page, CHANGED.format('user'))
        self.kari.refresh_from_db()
        self.assertEqual((set(self.kari.groups.all()), self.kari.email), ({self.vet, self.feeder}, 'kari@example.com'))
        # the page shown again is theirs: the change made on it is saved
        self.admins[1].post(self.url, {**drawn(page), 'email': 'kari@farm.example'})
        self.kari.refresh_from_db()
        self.assertEqual((set(self.kari.groups.all()), self.kari.email), ({self.vet, self.feeder}, 'kari@farm.example'))

    def test_a_language_kept_on_the_profile_counts_and_a_sign_in_does_not(self):
        opened = drawn(self.admins[1].get(self.url))
        self.kari.set_password('a-long-pass-phrase-1')
        self.kari.save()
        Client().login(username='kari', password='a-long-pass-phrase-1')
        self.admins[1].post(self.url, {**opened, 'first_name': 'Kari'})
        self.kari.refresh_from_db()
        self.assertEqual(self.kari.first_name, 'Kari')
        opened = drawn(self.admins[1].get(self.url))
        self.admins[0].post(self.url, {**drawn(self.admins[0].get(self.url)), 'language': 'nb'})
        page = self.admins[1].post(self.url, {**opened, 'first_name': 'Kari Anne'}, follow=True)
        self.assertContains(page, CHANGED.format('user'))
        self.kari.refresh_from_db()
        self.assertEqual(self.kari.first_name, 'Kari')

    def test_a_right_taken_from_a_role_meanwhile_is_not_given_back(self):
        site, tank = (Permission.objects.get(codename=code, content_type__app_label='farm')
                      for code in ('view_site', 'view_tank'))
        self.vet.permissions.set([site, tank])
        url = reverse('core:group_edit', args=[self.vet.pk])
        opened = drawn(self.admins[1].get(url))
        self.admins[0].post(url, {**drawn(self.admins[0].get(url)), 'permissions': [site.pk]})
        page = self.admins[1].post(url, {**opened, 'name': 'Veterinarian'}, follow=True)
        self.assertContains(page, CHANGED.format('role'))
        self.vet.refresh_from_db()
        self.assertEqual((self.vet.name, list(self.vet.permissions.all())), ('Vet', [site]))

    def test_the_same_form_sent_twice_is_saved_once_and_said_saved(self):
        sent = {**drawn(self.admins[1].get(self.url)), 'email': 'kari@farm.example', 'groups': [self.vet.pk]}
        for _again in range(2):
            page = self.admins[1].post(self.url, sent, follow=True)
            self.assertNotContains(page, 'while you were editing it')
        self.assertEqual(AuditLog.objects.filter(entity_type='user', entity_id=str(self.kari.pk), action='update').count(), 1)

    def test_a_refused_form_keeps_its_mark(self):
        opened = drawn(self.admins[1].get(self.url))
        self.admins[0].post(self.url, {**drawn(self.admins[0].get(self.url)), 'groups': [self.vet.pk]})
        refused = self.admins[1].post(self.url, {**opened, 'username': ''})
        self.assertEqual(drawn(refused)[SHOWN], opened[SHOWN])

    def test_both_looks_carry_it_and_a_new_record_has_none(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.admins[0].get(self.url, {'ui': look}).content.decode()
                self.assertRegex(page, re.compile(rf'{SHOWN}.{{1,120}}?[0-9a-f]{{64}}', re.S))
        self.assertNotIn(SHOWN, self.admins[0].get(reverse('core:user_create'), {'ui': 'classic'}).content.decode())
