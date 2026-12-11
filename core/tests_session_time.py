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
from django.test import TestCase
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
