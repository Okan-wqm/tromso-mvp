"""Reading a PDF's text has limits (SEC-2): pages, characters, seconds and memory (config/settings.py), in a process of its
own that is ended at the time limit, and before the save's transaction. Over a limit the document is kept and says so. The
whole server reads only so many at once, and one more is refused before anything of it is lost."""
import html
import io
import json
import signal
import subprocess
import threading
from contextlib import contextmanager
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from alarms.tests.test_worker import other_session

from .. import extraction
from ..checks import readings_leave_the_pages_their_threads
from ..models import Document, TextStatus
from .helpers import KnowledgeTestCase, document_data, make_pdf, upload
from .test_documents import DocumentTestCase, stored

WAIT = 60       # seconds: a ceiling, never a measure
LONG = 'Carbon dioxide above 15 mg/L leads to nephrocalcinosis\n' * 40


class ReadingLimitTests(SimpleTestCase):
    def reading(self, *pages, **limits):
        with override_settings(**{f'KNOWLEDGE_READ_{name.upper()}': value for name, value in limits.items()}):
            return extraction.read_pdf(io.BytesIO(make_pdf(*pages)))

    def test_a_pdf_at_the_limit_is_read_and_one_over_it_is_not(self):
        self.assertEqual(self.reading('One', 'Two', pages=2).status, extraction.TEXT_FOUND)
        for limits, reason in (({'pages': 1}, extraction.TOO_MANY_PAGES), ({'characters': 5}, extraction.TOO_MUCH_TEXT)):
            with self.subTest(limits=limits):
                reading = self.reading('One', 'Two', **limits)
                self.assertEqual((reading.status, reading.pages, reading.page_count, reading.error),
                                 (extraction.FAILED, [], None, reason))
        self.assertEqual(self.reading('One', 'Two', characters=6).status, extraction.TEXT_FOUND)

    def test_a_reading_that_takes_too_long_is_ended(self):
        """A long document (some seconds of reading) with half a second to read it in."""
        started, popen = [], subprocess.Popen

        def start(*args, **kwargs):
            started.append(popen(*args, **kwargs))
            return started[-1]
        with mock.patch.object(subprocess, 'Popen', side_effect=start), \
                mock.patch.object(subprocess, 'run', wraps=subprocess.run) as run:
            reading = self.reading(*[LONG] * 1500, seconds=0.5)
        self.assertEqual((reading.status, reading.error), (extraction.FAILED, extraction.TOO_MUCH_WORK))
        self.assertEqual(run.call_args.kwargs['timeout'], 0.5)
        # one process, ended by us at its limit and gone: it neither finished nor stopped by itself
        self.assertEqual([process.returncode for process in started], [-signal.SIGKILL])

    def test_a_reading_that_needs_too_much_memory_is_ended(self):
        reading = self.reading('One', bytes=40 * 1024 * 1024)
        self.assertEqual((reading.status, reading.error), (extraction.FAILED, extraction.TOO_MUCH_WORK))

    def test_the_reader_knows_none_of_the_servers_secrets(self):
        with mock.patch.dict('os.environ', {'DB_PASSWORD': 'x', 'DJANGO_SECRET_KEY_FILE': '/x'}), \
                mock.patch.object(subprocess, 'run', wraps=subprocess.run) as run:
            self.assertEqual(self.reading('One').status, extraction.TEXT_FOUND)
        given = json.dumps(run.call_args.kwargs['env'])
        self.assertNotIn('DB_', given)
        self.assertNotIn('DJANGO_', given)

    def test_the_limits_fit_the_servers_own(self):
        """The proxy waits 130 s for an answer (deploy/proxy) and the container has 2 GB (deploy/compose.yml): the reading, with
        the save after it, ends well before, and as many as are read at once fit beside the server."""
        self.assertLessEqual(settings.KNOWLEDGE_READ_SECONDS, 60)
        self.assertLessEqual(settings.KNOWLEDGE_READ_BYTES * 3, 1536 * 1024 * 1024)      # 3: a quarter of gunicorn's 3 x 4

    def test_a_number_that_leaves_the_pages_fewer_than_half_the_threads_is_refused(self):
        for at_once, threads, fits in ((3, 12, True), (5, 12, True), (6, 12, False), (12, 12, False), (0, 12, False), (-1, 12, False),
                                       (1, 4, True), (2, 4, False), (1, 1, True)):
            with self.subTest(at_once=at_once, threads=threads), \
                    override_settings(KNOWLEDGE_READ_AT_ONCE=at_once, SERVER_THREADS=threads):
                self.assertEqual([error.id for error in readings_leave_the_pages_their_threads(None)],
                                 [] if fits else ['knowledge.E001'])


class DocumentOverTheLimitTests(DocumentTestCase):
    @override_settings(KNOWLEDGE_READ_PAGES=2)
    def test_the_document_is_kept_and_says_why_in_the_readers_language(self):
        content = make_pdf('One', 'Two', 'Three')
        page = self.client.get(self.create(file=upload(content, name='handbook.pdf'))['Location'])
        document = Document.objects.get()
        self.assertEqual(stored(document, 'text_status', 'page_count', 'text_error', 'file_name', 'file_size'),
                         (TextStatus.FAILED, None, extraction.TOO_MANY_PAGES, 'handbook.pdf', len(content)))
        self.assertFalse(document.pages.exists())
        with document.file.open('rb') as file:
            self.assertEqual(file.read(), content)
        self.assertContains(page, extraction.TOO_MANY_PAGES)
        for look in ('classic', 'next'):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(look=look, language=language):
                    self.client.cookies['django_language'] = language
                    detail = self.client.get(f"{reverse('knowledge:document_detail', args=[document.pk])}?ui={look}",
                                             HTTP_ACCEPT_LANGUAGE=language)
                    with translation.override(language):
                        self.assertIn(document.text_summary(), html.unescape(detail.content.decode()))

    def test_every_reason_is_said_with_what_to_do_in_three_languages(self):
        for reason in (extraction.TOO_MANY_PAGES, extraction.TOO_MUCH_TEXT, extraction.TOO_MUCH_WORK):
            document = Document(title='x', text_status=TextStatus.FAILED, text_error=reason)
            said = {}
            for language in ('en', 'nb', 'tr'):
                with translation.override(language):
                    said[language] = document.text_summary()
            with self.subTest(reason=reason):
                self.assertIn(reason, said['en'])
                self.assertIn('Split into smaller files', said['en'])
                self.assertNotIn(reason, said['nb'] + said['tr'])
                self.assertEqual(len(set(said.values())), 3)

    def test_the_text_is_read_once_and_before_the_saves_transaction(self):
        """A long reading held the save's transaction open."""
        depth, read = [], extraction.read_pdf

        def watched(stream):
            depth.append(len(connection.savepoint_ids))
            return read(stream)
        outside = len(connection.savepoint_ids)
        with mock.patch.object(extraction, 'read_pdf', side_effect=watched):
            self.create(file=upload(make_pdf('One')))
            document = Document.objects.get()
            self.edit(document, file=upload(make_pdf('Two')))
        self.assertEqual(depth, [outside, outside])
        self.assertEqual(list(document.pages.values_list('text', flat=True)), ['Two'])

    def test_a_form_that_is_refused_reads_nothing(self):
        with mock.patch.object(extraction, 'read_pdf') as read:
            self.create(file=upload(make_pdf('One')), title='')
        read.assert_not_called()


@override_settings(KNOWLEDGE_READ_AT_ONCE=2)
class OnlySoManyAtOnceTests(TransactionTestCase):
    """Real requests at the same time, each on a connection of its own, as the web server's threads have."""
    serialized_rollback = True      # the rows migrations write come back for later tests
    setUp, page_of = KnowledgeTestCase.setUp, KnowledgeTestCase.errors

    def send(self, title, client=None, **headers):
        return (client or self.client).post(reverse('knowledge:document_create'),
                                            document_data(title=title, file=upload(make_pdf(title), name=f'{title}.pdf')), **headers)

    def readings(self, titles, meanwhile):
        """Sends a PDF for each of `titles` at once and calls `meanwhile` while every one of them is being read; what the
        requests were answered. The reading itself is the real one, begun when `meanwhile` is done."""
        reading, go_on, answers, run = threading.Semaphore(0), threading.Event(), {}, subprocess.run

        def held(*args, **kwargs):
            reading.release()
            go_on.wait(WAIT)
            return run(*args, **kwargs)

        def request(title):
            try:
                client = Client()
                client.force_login(self.user)
                answers[title] = self.send(title, client)
            finally:
                connections.close_all()
        threads = [threading.Thread(target=request, args=[title], daemon=True) for title in titles]
        with mock.patch.object(subprocess, 'run', side_effect=held):
            try:
                for thread in threads:
                    thread.start()
                for _title in titles:
                    self.assertTrue(reading.acquire(timeout=WAIT), 'a PDF was not read')
                meanwhile()
            finally:
                go_on.set()
                for thread in threads:
                    thread.join(WAIT)
        return answers

    def test_one_more_is_refused_with_what_was_typed_and_saved_when_there_is_a_place(self):
        def one_more():
            for look in ('classic', 'next'):
                for language in ('en', 'nb', 'tr'):
                    with self.subTest(look=look, language=language):
                        self.client.cookies['django_language'] = language
                        self.client.cookies['ui'] = look
                        page = self.send('Third', HTTP_ACCEPT_LANGUAGE=language)
                        errors = self.page_of(page)
                        with translation.override(language):
                            words = str(extraction.ALL_PLACES_TAKEN)
                            self.assertEqual(dict(errors), {'__all__': [words]})   # not the File field: the page keeps the file
                        shown = html.unescape(page.content.decode())
                        self.assertIn(json.dumps(words) if look == 'next' else words, shown)      # the new look's page is data
                        self.assertIn('Third', shown)
            self.assertFalse(Document.objects.exists())                            # nothing was saved, and nobody waited
            self.assertEqual(self.client.get(reverse('knowledge:document_list')).status_code, 200)

        answers = self.readings(['First', 'Second'], one_more)
        self.assertEqual([answers[title].status_code for title in ('First', 'Second')], [302, 302])
        self.assertEqual(self.send('Third').status_code, 302)
        self.assertEqual(sorted(Document.objects.values_list('title', 'text_status')),
                         [(title, TextStatus.EXTRACTED) for title in ('First', 'Second', 'Third')])

    def test_the_reason_is_another_in_each_language(self):
        said = set()
        for language in ('en', 'nb', 'tr'):
            with translation.override(language):
                said.add(str(extraction.ALL_PLACES_TAKEN))
        self.assertEqual(len(said), 3)

    @contextmanager
    def every_place_taken(self):
        """The session of another web server that holds them all."""
        with other_session() as session:
            for number in range(settings.KNOWLEDGE_READ_AT_ONCE):
                self.assertTrue(session.execute('SELECT pg_try_advisory_lock(%s, %s)', [extraction.PLACE, number]).fetchone()[0])
            yield session
            if not session.closed:
                session.execute('SELECT pg_advisory_unlock_all()')     # now, not when the server has seen the session end

    def test_the_places_are_the_whole_servers_and_of_one_that_dies_free_again(self):
        with self.every_place_taken() as session:
            self.assertIn('__all__', self.page_of(self.send('First')))
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_terminate_backend(%s, 10000)', [session.info.backend_pid])
                self.assertTrue(cursor.fetchone()[0])
            self.assertEqual(self.send('First').status_code, 302)
            session.close()

    def test_a_reading_that_fails_gives_its_place_back(self):
        for fault in (OSError('no process'), SystemExit(1)):
            for _again in range(settings.KNOWLEDGE_READ_AT_ONCE + 1):
                with mock.patch.object(subprocess, 'run', side_effect=fault), self.assertRaises(type(fault)):
                    extraction.reading_of(upload())
        with self.every_place_taken():
            pass

    def test_a_document_saved_without_the_form_is_not_saved_either(self):
        with self.every_place_taken(), self.assertRaises(ValidationError) as refused:
            Document(title='From a script', file=upload()).save()
        self.assertEqual(refused.exception.code, 'busy')
        self.assertFalse(Document.objects.exists())
