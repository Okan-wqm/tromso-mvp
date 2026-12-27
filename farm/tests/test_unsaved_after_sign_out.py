"""REVIEW-1 M6 (7-G9's other side): a form sent after its session ended is not saved, and the way back must not let
anyone think it was. The session ended (8 hours without use with a dialog open, or the 14-day maximum in the middle of
an entry); the feeder sends the meal; the sign-in page follows, and after the sign-in the same dialog, empty or
prefilled with the next meal, which looked like the one they sent: a meal not entered again shows as not given on the
board (the next shift feeds it again), and for a medicated feed no withdrawal starts. So the sign-in page says it, and
so does the form they come back to: "What you entered was NOT saved — enter it again." Once (REVIEW-2 L2): the mark is
the session's, never the address's, so Back to that page or a reload after the meal was entered again says nothing.

The farm: the feeding tests' 10,000 salmon in T-01; the feeder signed in through the page."""
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from ..models import FeedingRecord
from .test_feeding import FeedingTestCase

NOT_SAVED = 'What you entered was NOT saved — enter it again.'
PASSWORD = 'eski-sifre-123'


class UnsavedAfterSignOutTests(FeedingTestCase):
    def later(self, minutes):
        return mock.patch('django.utils.timezone.now', return_value=self.start + timedelta(minutes=minutes))

    def setUp(self):
        super().setUp()
        self.start = timezone.now()
        self.client.logout()
        with self.later(0):
            self.client.post(reverse('login'), {'username': 'ali', 'password': PASSWORD})

    def test_a_meal_sent_after_the_session_ended_is_said_not_saved_on_the_way_back(self):
        with self.later(8 * 60 + 1):                                 # the dialog was left open 8 hours and a minute
            sent = self.client.post(self.url(), self.data(amount_kg='40'), headers={'X-Modal': '1'})
            self.assertEqual(sent.status_code, 302)
            where = urlsplit(sent['Location'])
            asked = parse_qs(where.query)
            # the address is the plain way back: the mark is the session's, never in an address
            self.assertEqual((where.path, asked), (reverse('login'), {'next': [self.url()]}))
            self.assertContains(self.client.get(sent['Location']), NOT_SAVED)
            wrong = self.client.post(sent['Location'], {'username': 'ali', 'password': 'wrong', 'next': self.url()})
            self.assertContains(wrong, NOT_SAVED)                    # said again while the person signs in
            signed = self.client.post(sent['Location'], {'username': 'ali', 'password': PASSWORD, 'next': self.url()})
            self.assertRedirects(signed, self.url(), fetch_redirect_response=False)
            # a poll from a page left open neither says it nor takes it
            self.client.get(self.url(), headers={'X-Poll': '1'})
            back = self.client.get(signed['Location'])
            self.assertContains(back, NOT_SAVED)
            self.assertContains(back, 'name="amount_kg"')
            self.assertNotRegex(back.content.decode(), r'[?&;]unsaved=')     # in no address on the page
            # sent again from there, it is saved, and neither the page it leads to, nor Back to the dialog or a reload of
            # it, says it was not saved: a second meal is never invited
            saved = self.client.post(signed['Location'], self.data(amount_kg='40'), headers={'X-Modal': '1'})
            self.assertEqual(saved.status_code, 204, saved.content[:300])
            self.assertNotContains(self.client.get(saved['X-Modal-Redirect']), NOT_SAVED)
            for again in ('back', 'reload'):
                with self.subTest(again=again):
                    self.assertNotContains(self.client.get(signed['Location']), NOT_SAVED)
            # nor does an address typed with the old mark
            self.assertNotContains(self.client.get(f'{self.url()}&unsaved=1'), NOT_SAVED)
        self.assertEqual(list(FeedingRecord.objects.values_list('amount_kg', flat=True)), [40])

    def test_another_person_signing_in_on_that_browser_is_never_told(self):
        """REVIEW-2 NIT A: the notice is for the person whose form it was. Ali's meal was refused; Veli signs in on the
        same browser a minute later: the sign-in page said it (it is the browser's), the page after it does not, and
        the mark is gone, Ali's own sign-in after Veli's included."""
        veli = get_user_model().objects.create_user('veli', 'veli@example.com', PASSWORD)
        veli.groups.set(self.user.groups.all())
        veli.user_permissions.set(self.user.user_permissions.all())
        with self.later(8 * 60 + 1):
            sent = self.client.post(self.url(), self.data(amount_kg='40'), headers={'X-Modal': '1'})
            self.assertContains(self.client.get(sent['Location']), NOT_SAVED)
        with self.later(8 * 60 + 2):
            signed = self.client.post(sent['Location'], {'username': 'veli', 'password': PASSWORD, 'next': self.url()})
            self.assertRedirects(signed, self.url(), fetch_redirect_response=False)
            self.assertNotContains(self.client.get(signed['Location']), NOT_SAVED)
            self.client.post(reverse('logout'))
            again = self.client.post(reverse('login'), {'username': 'ali', 'password': PASSWORD, 'next': self.url()})
            self.assertNotContains(self.client.get(again['Location']), NOT_SAVED)

    def test_a_mark_left_longer_than_half_an_hour_greets_nobody(self):
        """On a shared PC: the feeder walked away from the sign-in page; whoever signs in an hour later is not told that
        what they entered was not saved."""
        with self.later(8 * 60 + 1):
            sent = self.client.post(self.url(), self.data(amount_kg='40'), headers={'X-Modal': '1'})
        with self.later(8 * 60 + 1 + 31):
            self.assertNotContains(self.client.get(sent['Location']), NOT_SAVED)
            signed = self.client.post(sent['Location'], {'username': 'ali', 'password': PASSWORD, 'next': self.url()})
            self.assertNotContains(self.client.get(signed['Location']), NOT_SAVED)

    def test_a_page_asked_for_after_the_session_ended_says_nothing_of_the_kind(self):
        with self.later(8 * 60 + 1):
            asked = self.client.get(self.url())
            self.assertEqual(urlsplit(asked['Location']).path, reverse('login'))
            self.assertNotIn('unsaved', asked['Location'])
            self.assertNotContains(self.client.get(asked['Location']), NOT_SAVED)

    def test_signing_out_after_the_session_ended_says_nothing_of_the_kind(self):
        """Sign out sends a form too: nothing of what the person entered is lost there."""
        with self.later(8 * 60 + 1):
            out = self.client.post(reverse('logout'))
            self.assertNotIn('unsaved', out['Location'])
            self.assertNotContains(self.client.get(out['Location']), NOT_SAVED)
