"""The sign-in frame and the error pages in the new look (COVERAGE.md branch 3, C5 and C6): every page a person reads before
signing in (sign-in, the four of a password reset, a reset link that no longer works) and the two of a password change are
on the new shell or the new sign-in frame (templates/auth_base.html: data-ui, the new look's theme, the form on a plate);
403 and 404 say why as the pattern's empty state; 500 (core.views.server_error, which has no context but the look) is
drawn in the look the address or the cookie asks for, and in the classic look when reading it fails. Each says
everything its classic page says (core.pagesays) in English, Norwegian and Turkish, and is kept for the browser test
(frontend/test/prodrest.pages.ts, `auth-*`)."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.test_world import MOMENT
from core.testing import FrozenClock, LookPages

LANGUAGES = ('en', 'nb', 'tr')


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class AuthFrameNextTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.person = get_user_model().objects.create_user('kari', 'kari@example.com', 'a-long-test-password-1')

    def set_password_address(self):
        """The page a working reset link leads to (Django keeps the token in the session and drops it from the address)."""
        from core import accountmail
        link = reverse('password_reset_confirm', args=[urlsafe_base64_encode(force_bytes(self.person.pk)),
                                                       accountmail.tokens.make_token(self.person)])
        answer = self.client.get(link)
        self.assertEqual(answer.status_code, 302)
        return answer['Location']

    def test_every_page_before_sign_in_is_in_the_new_frame_in_three_languages(self):
        for language in LANGUAGES:
            pages = {
                'login': reverse('login'),
                'reset': reverse('password_reset'),
                'reset-done': reverse('password_reset_done'),
                'reset-link': self.set_password_address(),
                'reset-dead-link': reverse('password_reset_confirm', args=['MQ', 'no-such-token']),
                'reset-complete': reverse('password_reset_complete'),
            }
            for key, address in pages.items():
                with self.subTest(page=key, language=language):
                    main = self.assert_page_says_all(address, language=language, keep=f'auth-{key}-{language}',
                                                     base='auth_base.html', whole='<div class="auth">')
                    self.assertIn('class="panel-inner ui-plate"', main)
        _old, new = self.look_pages(reverse('login'))
        self.assertRegex(new, r'<html[^>]* data-theme="industry" data-ui="next"', "the new look's theme when none is chosen")

    def test_a_password_change_is_on_a_plate_in_the_shell(self):
        self.signed_in = self.person
        self.client.force_login(self.person)
        for key, address in (('change', reverse('password_change')), ('change-done', reverse('password_change_done'))):
            for language in LANGUAGES:
                with self.subTest(page=key, language=language):
                    self.assert_page_says_all(address, language=language, keep=f'auth-{key}-{language}')


@override_settings(DEBUG=False, ALLOWED_HOSTS=['localhost', 'testserver'])
class ErrorPagesNextTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.person = get_user_model().objects.create_user('ali', 'ali@example.com', 'x')

    def test_a_refused_and_a_missing_page_say_why_as_the_empty_state_signed_in_or_not(self):
        for signed_in in (False, True):     # signed out first: then the same client signs in
            if signed_in:
                self.signed_in = self.person
                self.client.force_login(self.person)
            for status, address in ((403, reverse('farm:site_list')), (404, '/no-such-page/')):
                if status == 403 and not signed_in:
                    continue            # signed out, a page asks for the sign-in instead
                for language in LANGUAGES:
                    with self.subTest(status=status, signed_in=signed_in, language=language):
                        main = self.assert_page_says_all(
                            address, language=language, status=status,
                            keep=f"auth-{status}-{'in' if signed_in else 'out'}-{language}",
                            **({} if signed_in else {'base': 'auth_base.html', 'whole': '<div class="auth">'}))
                        self.assertIn('class="ui-empty" role="alert"', main)

    def test_a_broken_page_is_drawn_in_the_look_asked_for_and_classic_when_that_cannot_be_read(self):
        from core.views import server_error
        factory = RequestFactory()
        classic = server_error(factory.get('/x/')).content.decode()
        new_request = factory.get('/x/')
        new_request.COOKIES['ui'] = 'next'
        new = server_error(new_request).content.decode()
        self.assertNotIn('data-ui', classic)
        self.assertIn('<div class="empty" role="alert">', classic)
        self.assertRegex(new, r'<html[^>]* data-theme="industry" data-ui="next">')
        self.assertIn('<div class="ui-empty" role="alert">', new)
        from core.pagesays import unsaid
        self.assertEqual(unsaid(classic, {}, new_html=new), [])
        from core.island_props import keep
        keep('auth-500-en', {'html': new[new.index('<main'):new.index('</main>') + len('</main>')], 'base': '500.html'})
        with mock.patch('core.ui.is_next', side_effect=RuntimeError('the look cannot be read')):
            broken = server_error(new_request)
        self.assertEqual(broken.status_code, 500)
        self.assertNotIn('data-ui', broken.content.decode())

    def test_a_broken_page_takes_the_chosen_theme_and_has_words_without_its_template(self):
        """Review 1, N2 and N3: the new look's 500 is drawn on the theme the person chose (a night theme stays dark); with no
        500.html to draw, the handler still answers 500 with Django's plain words, never an error of its own."""
        from django.template import TemplateDoesNotExist

        from core.views import server_error
        request = RequestFactory().get('/x/')
        request.COOKIES.update({'ui': 'next', 'theme': 'polarnatt'})
        self.assertRegex(server_error(request).content.decode(), r'<html[^>]* data-theme="polarnatt" data-ui="next">')
        request.COOKIES['theme'] = 'no-such-theme'
        self.assertRegex(server_error(request).content.decode(), r'<html[^>]* data-theme="industry" data-ui="next">')
        with mock.patch('django.template.loader.get_template', side_effect=TemplateDoesNotExist('500.html')):
            bare = server_error(request)
        self.assertEqual((bare.status_code, bare.content), (500, b'<h1>Server Error (500)</h1>'))

    def test_the_project_answers_a_broken_page_with_its_own_handler(self):
        from config import urls
        self.assertEqual(urls.handler500, 'core.views.server_error')
