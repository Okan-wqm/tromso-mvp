"""REVIEW-1 M6 (7-G9's other side): a form sent after its session ended is not saved, and the way back must not let
anyone think it was. The session ended (8 hours without use with a dialog open, or the 14-day maximum in the middle of
an entry); the feeder sends the meal; the sign-in page follows, and after the sign-in the same dialog, empty or
prefilled with the next meal, which looked like the one they sent: a meal not entered again shows as not given on the
board (the next shift feeds it again), and for a medicated feed no withdrawal starts. So the sign-in page says it, and
so does the form they come back to: "What you entered was NOT saved — enter it again."

The farm: the feeding tests' 10,000 salmon in T-01; the feeder signed in through the page."""
import html
import re
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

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
            self.assertEqual((where.path, asked), (reverse('login'), {'next': [f'{self.url()}&unsaved=1'],
                                                                      'unsaved': ['1']}))
            self.assertContains(self.client.get(sent['Location']), NOT_SAVED)
            signed = self.client.post(sent['Location'], {'username': 'ali', 'password': PASSWORD,
                                                         'next': asked['next'][0]})
            self.assertRedirects(signed, asked['next'][0], fetch_redirect_response=False)
            back = self.client.get(signed['Location'])
            self.assertContains(back, NOT_SAVED)
            self.assertContains(back, 'name="amount_kg"')
            # the page is the dialog without the notice: its form, and every link built from its address, never carry it
            self.assertNotIn('unsaved=1', back.content.decode())
            action = re.search(r'<form[^>]*method="post"[^>]*action="([^"]*)"', back.content.decode())
            # sent again from there, it is saved, and the page it leads to never says it was not saved
            saved = self.client.post(html.unescape(action.group(1)) if action and action.group(1) else self.url(),
                                     self.data(amount_kg='40'), headers={'X-Modal': '1'})
            self.assertEqual(saved.status_code, 204, saved.content[:300])
            self.assertNotContains(self.client.get(saved['X-Modal-Redirect']), NOT_SAVED)
        self.assertEqual(list(FeedingRecord.objects.values_list('amount_kg', flat=True)), [40])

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
