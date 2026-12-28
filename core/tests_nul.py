"""A NUL character, which PostgreSQL's text cannot hold, never reaches the database from an address, a cookie or a posted
text (COR-8, FAC-10, HR-23, COM-11). The two notes read outside a form have theirs in hr.tests.test_leave and
alarms.tests.test_snooze, a channel's address in sensors.tests."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from farm.models import Site


class NulTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')

    def setUp(self):
        self.client.force_login(self.root)

    def test_an_address_loses_it_before_anything_reads_it(self):
        for typed, read in (('a%00b', 'ab'), ('%00', ''), ('%0%000', ''), ('%2500', '%00')):    # %2500 is the text "%00"
            with self.subTest(typed=typed):
                response = self.client.get(f'{reverse("farm:site_list")}?q={typed}')
                self.assertEqual((response.status_code, response.context['query']), (200, read))
        for url in (f'{reverse("core:activity_log")}?user=a%00b&type=%00&action=%00', f'{reverse("core:activity_log")}?%00q=1',
                    f'{reverse("knowledge:document_list")}?q=%00', f'{reverse("tasks:task_list")}?q=%00'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_cookie_that_holds_one_is_taken_as_not_given(self):
        """As a server reads it: a quoted cookie's \\000 is the character."""
        for name in (settings.LANGUAGE_COOKIE_NAME, 'ui', 'theme', 'signed_in_as'):
            with self.subTest(cookie=name):
                sent = f'{settings.SESSION_COOKIE_NAME}={self.client.session.session_key}; {name}="a\\000b"'
                self.assertEqual(self.client.get(reverse('farm:site_list'), headers={'cookie': sent}).status_code, 200)
        no_session = {'cookie': f'{settings.SESSION_COOKIE_NAME}="a\\000b"'}
        self.assertEqual(self.client.get(reverse('login'), headers=no_session).status_code, 200)
        self.assertRedirects(self.client.get(reverse('farm:site_list'), headers=no_session),
                             f'{reverse("login")}?next={reverse("farm:site_list")}', fetch_redirect_response=False)

    def test_a_form_says_it_on_the_field(self):
        response = self.client.post(reverse('farm:site_create'), {'name': 'Ber\0gen', 'code': 'BG'})
        self.assertIn('Null characters are not allowed.', response.context['form'].errors['name'])
        self.assertFalse(Site.objects.filter(code='BG').exists())
