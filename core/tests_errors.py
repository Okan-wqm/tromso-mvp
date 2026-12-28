"""The error pages (templates/403.html, 404.html, 500.html): a refused, a missing or a broken page says what happened and
offers the way back, in the console's shell for a person signed in (the menu stays), never a bare "403 Forbidden"."""
import re

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from farm.models import Site
from farm.tests.helpers import site_data


@override_settings(DEBUG=False)
class ErrorPageTests(TestCase):
    def setUp(self):
        self.person = get_user_model().objects.create_user('ali', 'ali@example.com', 'x')

    def test_a_refused_page_is_said_in_the_shell_with_the_way_back(self):
        self.client.force_login(self.person)
        response = self.client.get(reverse('farm:site_list'))
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, '403.html')
        self.assertContains(response, 'class="rail"', status_code=403)
        self.assertContains(response, 'You may not open this page', status_code=403)
        self.assertContains(response, f'href="{reverse("home")}"', status_code=403)

    def test_a_missing_page_is_said_in_the_shell_with_the_way_back(self):
        self.client.force_login(self.person)
        response = self.client.get('/no-such-page/')
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, '404.html')
        self.assertContains(response, 'class="rail"', status_code=404)
        self.assertContains(response, 'This page does not exist', status_code=404)

    def test_signed_out_a_missing_page_has_no_menu(self):
        response = self.client.get('/no-such-page/')
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, 'class="rail"', status_code=404)
        self.assertContains(response, 'This page does not exist', status_code=404)

    def test_a_broken_page_is_a_page_of_its_own_with_the_way_back(self):
        html = render_to_string('500.html')
        self.assertIn('Something went wrong', html)
        self.assertIn('href="/"', html)

    def test_in_a_dialog_a_missing_or_refused_page_is_the_dialog_sized_error(self):
        """A stale row opened in the dialog (X-Modal) gets the error in the dialog's frame, not the whole console."""
        self.client.force_login(self.person)
        for address, status, words in (('/no-such-page/', 404, 'This page does not exist'),
                                       (reverse('farm:site_list'), 403, 'You may not open this page')):
            response = self.client.get(address, headers={'X-Modal': '1'})
            self.assertEqual(response.status_code, status)
            self.assertNotContains(response, 'class="rail"', status_code=status)
            self.assertContains(response, 'class="modal-head"', status_code=status)
            self.assertContains(response, words, status_code=status)


@override_settings(DEBUG=False)
class NotSavedTests(TestCase):
    """COR-2: a form whose page was opened before the last sign-in on that browser (another tab, the next person on a shared
    tablet) was refused as "You do not have permission", or, in the new look, by a bare page without the console."""

    def setUp(self):
        self.person = get_user_model().objects.create_superuser('ali', 'ali@example.com', 'x')
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.person)
        self.url = reverse('farm:site_create')
        self.before = self.token()
        self.client.force_login(self.person)
        self.client.cookies['csrftoken'] = 'b' * 32       # a sign-in changes the browser's secret (rotate_token)

    def token(self):
        return re.search(r'name="csrfmiddlewaretoken" value="(\w+)"', self.client.get(self.url).content.decode()).group(1)

    def test_it_says_that_nothing_was_saved_in_both_looks_and_leads_back(self):
        for look in ('classic', 'next'):
            for language, words in (('en', 'What you entered was NOT saved'), ('nb', 'ble IKKE lagret')):
                with self.subTest(look=look, language=language):
                    page = self.client.post(f'{self.url}?ui={look}', {'name': 'Bergen', 'csrfmiddlewaretoken': self.before},
                                            headers={'accept-language': language})
                    self.assertContains(page, words, status_code=403)
                    self.assertContains(page, 'class="rail"' if look == 'classic' else 'ui-', status_code=403)
                    self.assertContains(page, f'href="{self.url}?ui={look}"', status_code=403)
        self.assertFalse(Site.objects.exists())

    def test_a_dialog_gets_the_mark_the_sentence_and_the_token_of_now_and_is_saved_when_pressed_again(self):
        sent = {**site_data(), 'csrfmiddlewaretoken': self.before}
        page = self.client.post(self.url, sent, headers={'X-Modal': '1'})
        self.assertEqual((page.status_code, page.headers['X-Not-Saved']), (403, '1'))
        self.assertContains(page, 'data-not-saved>Someone signed in on this browser after this page was opened', status_code=403)
        self.assertNotContains(page, 'class="rail"', status_code=403)
        self.assertFalse(Site.objects.exists())                      # never sent again by itself
        self.client.post(self.url, {**sent, 'csrfmiddlewaretoken': page.headers['X-CSRFToken']}, headers={'X-Modal': '1'})
        self.assertTrue(Site.objects.exists())

    def test_another_sites_form_gets_no_token(self):
        page = self.client.post(self.url, {'csrfmiddlewaretoken': self.before}, headers={'Origin': 'https://elsewhere.example'})
        self.assertContains(page, 'its cookies may be switched off', status_code=403)
        self.assertFalse({'X-CSRFToken', 'X-Not-Saved'} & set(page.headers))

    def test_the_sign_in_page_sent_from_an_old_tab_says_so_too(self):
        visitor = Client(enforce_csrf_checks=True)
        visitor.cookies['csrftoken'] = 'b' * 32
        page = visitor.post(reverse('login'), {'username': 'ali', 'password': 'x', 'csrfmiddlewaretoken': self.before})
        self.assertContains(page, 'Not saved', status_code=403)
        self.assertNotContains(page, 'Open the page again', status_code=403)
