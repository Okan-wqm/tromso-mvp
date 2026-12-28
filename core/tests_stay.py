"""A form a page sends itself (frontend/save.ts, X-Stay) is told where to go next instead of being sent there, so the page
keeps what was typed until the answer has come (core.middleware.StayMiddleware; FIELD, point 1). The browser's half is
frontend/test/savepage.browser.test.ts, modal.browser.test.ts and recordform.browser.test.ts."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.crud import ENTRY_KEY
from core.middleware import UNSAVED
from farm.models import Site

STAY = {'X-Stay': '1'}


class StayTests(TestCase):
    def setUp(self):
        self.person = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(self.person)
        self.url = reverse('farm:site_create')

    def data(self):
        form = self.client.get(self.url).context['form']
        sent = {field.html_name: '' if field.value() is None else field.value() for field in form if field.value() is not False}
        return {**sent, 'name': 'Test site', 'code': 'TS'}

    def test_a_saved_form_is_told_its_next_page_and_that_page_still_says_the_message(self):
        data = self.data()
        answer = self.client.post(self.url, data, headers=STAY)
        self.assertEqual((answer.status_code, answer.content), (204, b''), answer.context and answer.context['form'].errors)
        self.assertNotIn('Location', answer)
        site = Site.objects.get()
        page = self.client.get(answer['X-Go-To'])
        self.assertContains(page, 'class="flash flash-success"')
        # the answer lost on the way and the form sent again: the same record, and the same way
        again = self.client.post(self.url, data, headers=STAY)
        self.assertEqual((again.status_code, again['X-Go-To']), (204, answer['X-Go-To']))
        self.assertEqual(Site.objects.get(), site)
        self.assertTrue(data[ENTRY_KEY])

    def test_a_form_the_browser_sends_is_redirected_as_before(self):
        answer = self.client.post(self.url, self.data())
        self.assertEqual(answer.status_code, 302)
        self.assertNotIn('X-Go-To', answer)

    def test_a_refused_form_is_the_page_with_its_errors(self):
        answer = self.client.post(self.url, {**self.data(), 'name': ''}, headers=STAY)
        self.assertEqual(answer.status_code, 200)               # a tab's form; a dialog of its own answers 422
        self.assertNotIn('X-Go-To', answer)
        self.assertIn('name', answer.context['form'].errors)
        self.assertFalse(Site.objects.exists())

    def test_signed_out_it_is_told_the_sign_in_page_which_does_not_say_that_the_entry_is_gone(self):
        data = self.data()
        self.client.logout()
        answer = self.client.post(self.url, data, headers=STAY)
        self.assertEqual(answer.status_code, 204)
        self.assertTrue(answer['X-Go-To'].startswith(reverse('login')))
        self.assertNotIn(UNSAVED, self.client.session)
        self.assertNotContains(self.client.get(reverse('login')), 'What you entered was NOT saved')
        # a form the browser sent is gone from its page, and is said so
        self.client.post(self.url, data)
        self.assertContains(self.client.get(reverse('login')), 'What you entered was NOT saved')
