"""The one way out (seamap/client.py): two hosts over https, no redirect followed, a service that fails left alone, few
questions at once, a memory that is bounded."""
import http.client
import io
import threading
import time
import urllib.error
from email.message import Message
from unittest import mock

from django.test import SimpleTestCase

from seamap import client

URL = f'https://{client.COPERNICUS}/teroWmts?x=1'


class Response(io.BytesIO):
    def __init__(self, body=b'ok', status=200, kind='text/plain'):
        super().__init__(body)
        self.status, self.headers = status, Message()
        self.headers['Content-Type'] = kind


def refusal(code):
    return urllib.error.HTTPError(URL, code, 'no', Message(), io.BytesIO(b'why'))


class FetchTests(SimpleTestCase):
    def setUp(self):
        client.rest_over()
        self.addCleanup(client.rest_over)

    def answering(self, *answers):
        patch = mock.patch.object(client._opener, 'open', side_effect=list(answers))
        self.addCleanup(patch.stop)
        return patch.start()

    def test_only_the_two_services_over_https(self):
        opened = self.answering()
        for url in ('https://example.com/', f'http://{client.COPERNICUS}/', 'file:///etc/passwd',
                    f'https://{client.COPERNICUS}.example.com/', f'https://user@example.com/{client.COPERNICUS}'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                client.fetch(url)
        opened.assert_not_called()

    def test_a_question_carries_nothing_of_the_company(self):
        opened = self.answering(Response())
        self.assertEqual(client.fetch(URL).body, b'ok')
        request = opened.call_args.args[0]
        self.assertEqual({name.lower(): value for name, value in request.header_items()}, {'user-agent': 'sea-map/1.0'})

    def test_a_redirect_is_not_followed(self):
        self.assertIsNone(client._Stay().redirect_request(None, None, 302, 'Found', {}, 'https://example.com/'))

    def test_a_refusal_is_an_answer_and_a_failure_is_not(self):
        self.answering(refusal(400), refusal(500), TimeoutError(), urllib.error.URLError('no route'))
        self.assertEqual(client.fetch(URL).status, 400)
        for reason in ('down', 'timeout', 'down'):
            with self.assertRaises(client.Unavailable) as caught:
                client.fetch(URL)
            self.assertEqual(caught.exception.reason, reason)

    def test_after_three_failures_the_service_is_left_alone_and_then_asked_again(self):
        opened = self.answering(refusal(503), refusal(503), refusal(503), Response())
        for _time in range(5):
            with self.assertRaises(client.Unavailable):
                client.fetch(URL)
        self.assertEqual(opened.call_count, 3)
        later = time.monotonic() + client.REST + 1
        with mock.patch.object(client.time, 'monotonic', return_value=later):
            self.assertEqual(client.fetch(URL).status, 200)

    def test_an_answer_without_end_is_cut(self):
        self.answering(Response(b'x' * 1000))
        with self.assertRaises(client.Unavailable):
            client.fetch(URL, limit=999)

    def test_an_answer_that_trickles_in_is_late(self):
        clock, reads = [1000.0], []

        class Trickle(Response):
            def read1(self, _size=-1):
                clock[0] += 4                           # each part well inside the 10 s, all of them never
                reads.append(1)
                return b'x'
        self.answering(Trickle())
        with mock.patch.object(client.time, 'monotonic', side_effect=lambda: clock[0]), \
                self.assertRaises(client.Unavailable) as caught:
            client.fetch(URL, timeout=10, limit=50)
        self.assertEqual((caught.exception.reason, len(reads)), ('timeout', 3))

    def test_an_answer_that_was_cut_off_is_none(self):
        cut = Response(b'half')
        cut.length = 5                                  # what http.client still waits for
        self.answering(cut, http.client.IncompleteRead(b''))
        for _how in ('short', 'broken'):
            with self.assertRaises(client.Unavailable) as caught:
                client.fetch(URL)
            self.assertEqual(caught.exception.reason, 'down')


class SlotTests(SimpleTestCase):
    def test_no_free_place_is_said_at_once_and_a_place_is_given_back_after_an_error(self):
        with mock.patch.dict(client._slots, tile=threading.BoundedSemaphore(1)):
            with client.slot('tile'):
                with self.assertRaises(client.Unavailable) as caught, client.slot('tile'):
                    pass
            self.assertEqual(caught.exception.reason, 'busy')
            with self.assertRaises(ZeroDivisionError), client.slot('tile'):
                1 / 0
            with client.slot('tile'):
                pass


class KeptTests(SimpleTestCase):
    def test_the_oldest_used_goes_first_and_an_entry_ends(self):
        kept = client.Kept(30)
        for name in 'abc':
            kept.put(name, name, 60, 10)
        kept.get('a')
        kept.put('d', 'd', 60, 10)
        self.assertEqual([kept.get(name) for name in 'abcd'], ['a', None, 'c', 'd'])
        kept.put('large', 'x', 60, 31)
        self.assertIsNone(kept.get('large'))
        kept.put('a', 'again', -1, 10)
        self.assertIsNone(kept.get('a'))
        self.assertEqual(kept.size, 20)

    def test_the_same_is_made_once_for_all_who_ask_and_an_error_is_not_kept(self):
        kept, made = client.Kept(1000), []

        def make():
            made.append(1)
            time.sleep(.02)
            return 'value', 60, 10
        found = []
        threads = [threading.Thread(target=lambda: found.append(kept.once('key', make))) for _n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((found, len(made)), (['value'] * 6, 1))
        with self.assertRaises(ZeroDivisionError):
            kept.once('other', lambda: 1 / 0)
        self.assertEqual(kept.once('other', make), 'value')

    def test_who_will_not_wait_is_told_it_is_busy(self):
        kept, started, go_on = client.Kept(1000), threading.Event(), threading.Event()

        def slow():
            started.set()
            go_on.wait(5)
            return 'value', 60, 10
        thread = threading.Thread(target=lambda: kept.once('key', slow))
        thread.start()
        started.wait(5)
        with self.assertRaises(client.Unavailable) as caught:
            kept.once('key', slow, wait=0)
        go_on.set()
        thread.join()
        self.assertEqual(caught.exception.reason, 'busy')
