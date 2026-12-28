"""7-G9 and 0-G8 (behaviour catalogue, chapters 7 and 0; REVIEW-06-08 M4, the coordinator's call): how long a session
lasts. Before, Django's default held: two weeks from the session's last save, which only a sign-in or a change of panel
made, so a person working every day in one panel was sent to the sign-in page every fortnight and the form they sent then
was lost (the walk's grading); and renewing it on every request alone would keep a shared floor tablet signed in as its
last person for as long as anyone used it (0-G8).

Now (settings.SESSION_IDLE_MINUTES and SESSION_MAX_DAYS, from the environment; README › Security in the pages, How
long a session lasts):
- a session ends 8 hours (a shift) after its last use: every page or form sent slides it on, renewed at most every
  SESSION_RENEW_SECONDS so a page is not a session write;
- a poll (frontend/poll.ts sends X-Poll: the status strip, the rail's badges, a list's new rows, the monitoring cards on
  a desk) is no use: a page left open idles out like any other; a monitoring wall's polls are its use, so a wall stays up
  (monitoring/tests/test_pages.WallTests);
- whatever the use, a session ends 14 days after its sign-in, and the person signs in again."""
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

CLOCK = 'django.utils.timezone.now'
HOUR, DAY = 60, 24 * 60
IDLE, MAX = 8 * HOUR, 14 * DAY


class SessionTimeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        self.start = timezone.now()

    def at(self, minutes):
        return mock.patch(CLOCK, return_value=self.start + timedelta(minutes=minutes))

    def sign_in(self, minutes=0):
        with self.at(minutes):
            self.client.force_login(self.user)

    def get(self, minutes, url=None, poll=False):
        with self.at(minutes):
            return self.client.get(url or reverse('home'), headers={'X-Poll': '1'} if poll else {})

    def expires(self):
        return Session.objects.get(pk=self.client.session.session_key).expire_date

    def assertSignedOut(self, response, path='/'):
        """Sent to the sign-in page, which brings them back to where they were."""
        self.assertRedirects(response, f'{reverse("login")}?next={path}', fetch_redirect_response=False)
        with self.at(MAX * 2):
            page = self.client.get(response['Location'])
        self.assertContains(page, 'name="password"')

    def test_the_numbers(self):
        self.assertEqual((getattr(settings, 'SESSION_IDLE_MINUTES', None), getattr(settings, 'SESSION_MAX_DAYS', None)),
                         (8 * 60, 14))
        self.assertEqual(settings.SESSION_COOKIE_AGE, 8 * 60 * 60)
        self.assertFalse(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)
        self.assertFalse(settings.SESSION_SAVE_EVERY_REQUEST)        # renewed at most every SESSION_RENEW_SECONDS

    def test_eight_hours_and_a_minute_without_use_end_a_session(self):
        self.sign_in()
        self.assertEqual(self.get(IDLE - 1).status_code, 200)             # 7 h 59 min after the sign-in: signed in
        self.assertSignedOut(self.get(IDLE - 1 + IDLE + 1))               # 8 hours and a minute after that page

    def test_use_every_hour_keeps_a_session_and_slides_it_on(self):
        self.sign_in()
        for minutes in range(HOUR, 3 * DAY, HOUR):                        # three days of a page an hour
            self.assertEqual(self.get(minutes).status_code, 200, minutes)
        last = 3 * DAY - HOUR
        self.assertEqual(self.expires(), self.start + timedelta(minutes=last + IDLE))

    def test_a_poll_is_no_use(self):
        self.sign_in()
        self.get(10)                                                      # used: it ends 8 hours after it
        strip = reverse('core:ui_strip')
        for minutes in range(40, 10 + IDLE, 30):
            self.assertEqual(self.get(minutes, strip, poll=True).status_code, 200, minutes)
        self.assertEqual(self.expires(), self.start + timedelta(minutes=10 + IDLE))
        self.assertSignedOut(self.get(10 + IDLE + 1, strip, poll=True), strip)

    def test_a_poll_never_moves_the_panel(self):
        """A poll's address is a fragment's, never the panel the person is in (core.middleware.WorkspaceMiddleware): a
        page of the Company panel polling the Messages badge of the Production panel keeps the panel, and the session is
        not written (a write would renew it: the page would never idle out)."""
        from core import navigation
        self.user.is_superuser = True
        self.user.save()
        self.sign_in()
        company, badge = reverse('core:user_list'), reverse('messaging:unread')
        self.assertEqual((navigation.workspace_of(company), navigation.workspace_of(badge)), ('company', 'production'))
        self.assertEqual(self.get(10, company).status_code, 200)
        first = self.expires()
        self.get(20, badge, poll=True)
        self.assertEqual(self.client.session[navigation.SESSION_KEY], 'company')
        self.assertEqual(self.expires(), first)

    def test_a_renewal_is_written_at_most_every_few_minutes(self):
        every = settings.SESSION_RENEW_SECONDS // 60
        self.sign_in()
        self.get(10)
        first = self.expires()
        self.get(10 + every - 1)                                         # a page a minute before the next renewal
        self.assertEqual(self.expires(), first)
        self.get(10 + every)
        self.assertEqual(self.expires(), first + timedelta(minutes=every))

    def test_fourteen_days_after_the_sign_in_the_session_ends_however_used(self):
        self.sign_in()
        for minutes in range(7 * HOUR, MAX + 1, 7 * HOUR):              # a page every 7 hours for 14 days
            self.assertEqual(self.get(minutes).status_code, 200, minutes)
        self.assertSignedOut(self.get(MAX + HOUR))
        self.sign_in(MAX + HOUR + 1)                                      # signed in again: the 14 days start again
        self.assertEqual(self.get(MAX + 2 * HOUR).status_code, 200)

    def test_a_sign_in_through_the_page_starts_the_fourteen_days(self):
        self.user.set_password('a-long-pass-phrase-1')
        self.user.save()
        with self.at(0):
            self.client.post(reverse('login'), {'username': 'ola', 'password': 'a-long-pass-phrase-1'})
        for minutes in range(7 * HOUR, MAX, 7 * HOUR):
            self.assertEqual(self.get(minutes).status_code, 200, minutes)
        self.assertSignedOut(self.get(MAX + 1))

    def test_a_session_from_before_these_rules_is_ended(self):
        """REVIEW-1 L7: a session with no sign-in time (one signed in before these rules were deployed) counted its 14
        days from its next request, so a session up to 14 days old could live 28. It is ended: everyone signs in once
        after the deploy (the go-live checklist says so)."""
        from core.middleware import SIGNED_IN
        self.sign_in()
        session = self.client.session
        del session[SIGNED_IN]
        session.save()
        self.assertSignedOut(self.get(10))

    def test_the_numbers_are_checked_when_the_server_starts(self):
        """REVIEW-1 L7: SESSION_IDLE_MINUTES 0 ended every session at once, one below the renewal interval before its
        renewal, SESSION_MAX_DAYS 0 on the first request; a system check (an error: `runserver`, `migrate` and `check`
        stop) asks for an idle time of at least 5 minutes and no more than the maximum, and a maximum of no more than 90
        days. The renewal is written at most every 5 minutes, and at most every half of the idle time."""
        from django.test import override_settings

        from core.checks import session_times

        def found(**numbers):
            with override_settings(**numbers):
                return [error.id for error in session_times(None)]

        self.assertEqual(found(), [])
        self.assertEqual(found(SESSION_IDLE_MINUTES=5, SESSION_MAX_DAYS=1), [])
        self.assertEqual(found(SESSION_MAX_DAYS=90), [])
        self.assertEqual(found(SESSION_IDLE_MINUTES=4), ['core.E010'])
        self.assertEqual(found(SESSION_IDLE_MINUTES=0), ['core.E010'])
        self.assertEqual(found(SESSION_IDLE_MINUTES=2 * DAY, SESSION_MAX_DAYS=1), ['core.E010'])
        self.assertEqual(found(SESSION_MAX_DAYS=91), ['core.E010'])
        self.assertEqual(found(SESSION_MAX_DAYS=0), ['core.E010'])
        from core.middleware import renew_seconds
        self.assertEqual(renew_seconds(), 5 * 60)
        with override_settings(SESSION_IDLE_MINUTES=6):
            self.assertEqual(renew_seconds(), 3 * 60)              # half of a short idle time, renewed before it ends


class ButtonSentSignedOutTests(TestCase):
    """COR-1: a button pressed after its session ended (Clock in, Acknowledge, Start a task) has an address that only
    takes a form sent; the way back from the sign-in led there, an empty page with nothing said on it."""

    PASSWORD = 'a-long-pass-phrase-1'

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('ola', 'ola@example.com', self.PASSWORD)
        self.button = reverse('hr:production_punch', args=['in'])
        self.held = reverse('hr:production_attendancerecord_list') + '?day=2026-10-05'
        self.client.post(reverse('login'), {'username': 'ola', 'password': self.PASSWORD})
        self.client.post(reverse('logout'))

    def pressed(self, **headers):
        """Where the person lands: the button pressed signed out, then the sign-in as the page sends it."""
        self.client.post(self.button, headers=headers)
        signed = self.client.post(reverse('login'), {'username': 'ola', 'password': self.PASSWORD, 'next': self.button})
        self.assertRedirects(signed, self.button, fetch_redirect_response=False)
        return self.client.get(self.button, follow=True)

    def test_the_way_back_is_the_page_that_held_the_button_and_it_says_nothing_was_saved(self):
        page = self.pressed(referer=f'http://testserver{self.held}')
        self.assertEqual([where for where, _ in page.redirect_chain], [self.held])
        self.assertContains(page, 'What you entered was NOT saved')
        self.assertNotContains(self.client.get(self.held), 'What you entered was NOT saved')      # said once
        self.assertEqual(self.client.get(self.button).status_code, 405)

    def test_without_a_page_of_this_site_it_is_the_overview(self):
        for referer in ({}, {'referer': 'https://elsewhere.example/hr/'}, {'referer': f'http://testserver{self.button}'}):
            with self.subTest(referer=referer):
                page = self.pressed(**referer)
                self.assertEqual([where for where, _ in page.redirect_chain], [reverse('home')])
                self.assertContains(page, 'What you entered was NOT saved')
                self.client.post(reverse('logout'))

    def test_a_mark_of_the_server_before_leads_to_the_overview(self):
        from core.middleware import UNSAVED, signed_in_as
        self.client.force_login(self.user)
        session = self.client.session
        session[UNSAVED] = [timezone.now().timestamp(), signed_in_as(self.user)]
        session.save()
        self.assertContains(self.client.get(self.button, follow=True), 'What you entered was NOT saved')

    def test_an_address_typed_opens_the_overview_and_a_scripts_request_keeps_the_refusal(self):
        self.client.force_login(self.user)
        typed = self.client.get(self.button, headers={'sec-fetch-dest': 'document'})
        self.assertRedirects(typed, reverse('home'), fetch_redirect_response=False)
        for headers in ({}, {'sec-fetch-dest': 'empty'}, {'sec-fetch-dest': 'document', 'x-poll': '1'},
                        {'sec-fetch-dest': 'document', 'x-modal': '1'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.get(self.button, headers=headers).status_code, 405)


class SentFromTests(SimpleTestCase):
    """The page a request came from is an address of this site, never another site's and never the request's own."""

    def test_only_an_address_of_this_site(self):
        from core.middleware import sent_from
        for referer, page in (
                ('http://testserver/tasks/?done=1', '/tasks/?done=1'), ('http://testserver//elsewhere.example/x', '/elsewhere.example/x'),
                ('http://testserver/tasks/7/start/', None), ('http://testserver/tasks/7/start/?a=1', None),
                ('https://elsewhere.example/tasks/', None), ('//elsewhere.example/', None), ('javascript:alert(1)', None),
                ('http://testserver', None), ('', None), ('not an address', None)):
            with self.subTest(referer=referer):
                request = RequestFactory().post('/tasks/7/start/', headers={'referer': referer})
                self.assertEqual(sent_from(request), page)
