"""Signing in: a growing wait after wrong passwords (0-G2) and the record of who signed in, out or was refused (0-G4),
one table for both (core.signin, core.models.SignIn). Through the pages: the console's sign-in and Django's admin's."""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from . import accountmail, signin
from .models import PlatformSettings, SignIn

PASSWORD, WRONG = 'eski-sifre-123', 'not-the-password'
HELD = 'Too many wrong passwords for this username'


class SignInCase(TestCase):
    def setUp(self):
        self.now = timezone.now()
        clock = mock.patch('core.signin.now', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.ali = get_user_model().objects.create_user('ali', 'ali@example.com', PASSWORD)
        self.page = reverse('login')

    def later(self, **delta):
        self.now += timedelta(**delta)

    def try_in(self, password=WRONG, name='ali', browser=None, page=None):
        """'in', 'refused' or the sentence of a held try."""
        response = (browser or Client()).post(page or self.page, {'username': name, 'password': password})
        if response.status_code == 302:
            return 'in'
        said = ' '.join(response.context['form'].non_field_errors())
        return said if HELD in said else 'refused'

    def kinds(self, **which):
        return list(SignIn.objects.filter(**which).order_by('pk').values_list('kind', flat=True))


class WaitTests(SignInCase):
    def test_the_wait_starts_after_five_wrong_passwords_grows_and_ends(self):
        self.assertEqual([self.try_in() for _ in range(5)], ['refused'] * 5)
        for seconds, said in ((30, '30 s'), (60, '60 s'), (120, '2 min'), (240, '4 min'), (480, '8 min'),
                              (900, '15 min'), (900, '15 min')):
            self.assertIn(f'wait {said} and', self.try_in(PASSWORD))       # the right one too: it is not tried
            self.later(seconds=seconds - 1)
            self.assertIn('wait 1 s and', self.try_in(PASSWORD))
            self.later(seconds=1)
            self.assertEqual(self.try_in(), 'refused')
        self.later(minutes=15)
        self.assertEqual(self.try_in(PASSWORD), 'in')
        self.assertEqual([self.try_in() for _ in range(5)], ['refused'] * 5, 'a success clears it')
        self.assertIn(HELD, self.try_in())

    def test_the_figures_are_the_platform_owners(self):
        PlatformSettings.get()
        PlatformSettings.objects.update(signin_tries=2, signin_wait_seconds=200, signin_wait_max_minutes=5)
        self.assertEqual([self.try_in(), self.try_in()], ['refused'] * 2)
        self.assertIn('wait 4 min and', self.try_in())                      # 200 s, never said shorter than it is
        self.later(seconds=200)
        self.assertEqual(self.try_in(), 'refused')
        self.assertIn('wait 5 min and', self.try_in())
        for field, value in (('signin_tries', 0), ('signin_tries', 21), ('signin_wait_seconds', 4),
                             ('signin_wait_seconds', 901), ('signin_wait_max_minutes', 0),
                             ('signin_wait_max_minutes', 61), ('signin_log_days', 29), ('signin_log_days', 1096)):
            with self.subTest(field=field, value=value), self.assertRaises(IntegrityError), transaction.atomic():
                PlatformSettings.objects.update(**{field: value})

    def test_a_browser_the_person_signed_in_on_is_never_held_by_others(self):
        own, stranger = Client(), Client()
        self.assertEqual(self.try_in(PASSWORD, browser=own), 'in')
        own.post(reverse('logout'))
        for _ in range(5):
            self.try_in(browser=stranger)
        self.assertIn(HELD, self.try_in(PASSWORD, browser=stranger))
        self.assertEqual(self.try_in(PASSWORD, browser=own), 'in')           # the night shift gets in
        self.assertIn(HELD, self.try_in(PASSWORD, browser=stranger), 'and does not clear the stranger\'s count')
        # its own wrong passwords hold it, and nobody else
        own.post(reverse('logout'))
        self.later(days=2)
        for _ in range(5):
            self.assertEqual(self.try_in(browser=own), 'refused')
        self.assertIn(HELD, self.try_in(PASSWORD, browser=own))
        self.assertEqual(self.try_in(PASSWORD, browser=stranger), 'in')

    def test_the_mark_of_a_browser_is_signed_and_for_the_accounts_signed_in_on_it(self):
        get_user_model().objects.create_user('kari', 'kari@example.com', PASSWORD)
        shared = Client()                                                     # a PC two people use
        for name in ('ali', 'kari'):
            self.assertEqual(self.try_in(PASSWORD, name, shared), 'in')
            shared.post(reverse('logout'))
        cookie = shared.cookies[signin.COOKIE]
        self.assertTrue(cookie['httponly'])
        self.assertNotIn('ali', cookie.value)
        get_user_model().objects.create_user('ola', 'ola@example.com', PASSWORD)
        for name in ('ali', 'kari', 'ola'):
            for _ in range(5):
                self.try_in(name=name)
        self.assertEqual([self.try_in(PASSWORD, name, shared) for name in ('ali', 'kari')], ['in', 'in'])
        self.assertIn(HELD, self.try_in(PASSWORD, 'ola', shared))             # never signed in there
        forged = Client()
        forged.cookies[signin.COOKIE] = cookie.value[:-2] + 'xx'
        self.assertIn(HELD, self.try_in(PASSWORD, 'ali', forged))

    def test_a_link_from_the_mail_is_the_way_in_past_others_tries(self):
        for _ in range(5):
            self.try_in()
        browser = Client()
        self.assertIn(HELD, self.try_in(PASSWORD, browser=browser))
        link = reverse('password_reset_confirm', args=[urlsafe_base64_encode(force_bytes(self.ali.pk)),
                                                       accountmail.tokens.make_token(self.ali)])
        form = browser.get(link, follow=True)
        browser.post(form.redirect_chain[-1][0], {'new_password1': 'ny-parole-456', 'new_password2': 'ny-parole-456'})
        self.assertEqual(self.try_in('ny-parole-456', browser=browser), 'in')
        self.assertIn(HELD, self.try_in('ny-parole-456'))                     # any other browser waits on

    def test_an_unknown_name_is_answered_the_same_and_its_text_is_kept_nowhere(self):
        for name in ('nobody', 'ali'):
            self.assertEqual([self.try_in(name=name) for _ in range(5)], ['refused'] * 5, name)
            self.assertIn('wait 30 s and', self.try_in(name=name))
        self.assertIn(HELD, self.try_in(name='NOBODY'), 'however it is written')
        row = SignIn.objects.filter(user=None).values().first()
        self.assertNotIn('nobody', repr(row).lower())
        self.assertRegex(row['name_key'], r'^[0-9a-f]{8}$')

    def test_the_admins_own_sign_in_counts_with_it(self):
        admin = reverse('admin:login')
        self.assertEqual([self.try_in(page=admin) for _ in range(5)], ['refused'] * 5)
        self.assertIn(HELD, self.try_in(PASSWORD, page=admin))
        self.assertIn(HELD, self.try_in(PASSWORD))

    def test_every_form_that_takes_a_password_to_sign_in_holds(self):
        from django.contrib import admin

        from config.urls import urlpatterns
        login = next(item for item in urlpatterns if getattr(item, 'name', '') == 'login')
        forms = [login.callback.view_initkwargs['authentication_form'], admin.site.login_form]
        for form in forms:
            self.assertTrue(issubclass(form, AuthenticationForm) and issubclass(form, signin.Held), form)


class RecordTests(SignInCase):
    def test_in_out_refused_and_held_are_kept(self):
        browser = Client()
        self.try_in()
        self.try_in(PASSWORD, browser=browser)
        browser.post(reverse('logout'))
        for _ in range(5):
            self.try_in()
        for _ in range(3):
            self.try_in()                                                     # a wait is one row, however often tried
        self.assertEqual(self.kinds(user=self.ali), ['refused', 'in', 'out', *['refused'] * 5, 'held'])

    def test_a_session_that_ran_out_is_said_so(self):
        browser = Client()
        self.try_in(PASSWORD, browser=browser)
        session = browser.session
        session['session_signed_in'] = session['session_worked'] = 1
        session.save()
        browser.get(reverse('home'))
        self.assertEqual(self.kinds(), ['in', 'ended'])

    def test_the_persons_page_lists_them_for_the_platform_admin_alone(self):
        self.try_in()
        self.try_in(PASSWORD)
        url = reverse('core:user_edit', args=[self.ali.pk])
        root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        for look in ('classic', 'next'):
            page = self.client.get(url, {'ui': look}).content.decode()
            self.assertEqual(len(re.findall(r'Wrong password\b', page)), 1, look)
            self.assertIn('Signed in', page)
        from django.contrib.auth.models import Permission
        clerk = get_user_model().objects.create_user('clerk', 'clerk@example.com', 'x')
        clerk.user_permissions.set(Permission.objects.filter(content_type__app_label='auth',
                                                             codename__in=['view_user', 'change_user']))
        self.client.force_login(clerk)
        for look in ('classic', 'next'):
            response = self.client.get(url, {'ui': look})
            if response.status_code == 200:
                self.assertNotIn('Wrong password', response.content.decode(), look)

    def test_the_daily_job_clears_what_is_older_than_the_platform_owners_figure(self):
        self.try_in()
        self.try_in(name='nobody')
        self.later(days=2)
        call_command('clear_kept_sendings', verbosity=0)
        self.assertEqual(sorted(SignIn.objects.values_list('user', 'name_key'), key=str),
                         sorted([(self.ali.pk, signin.name_key('ali')), (None, '')], key=str))
        self.later(days=362)
        call_command('clear_kept_sendings', verbosity=0)
        self.assertEqual(SignIn.objects.count(), 2)
        self.later(days=2)
        call_command('clear_kept_sendings', verbosity=0)
        self.assertEqual(SignIn.objects.count(), 0)
        self.assertEqual(PlatformSettings.get().signin_log_days, 365)
