"""Reading a PDF's text has limits (SEC-2): pages, characters, seconds and memory (config/settings.py), in a process of its
own that is ended at the time limit, and before the save's transaction. Over a limit the document is kept and says so."""
import html
import io
import json
import signal
import subprocess
from unittest import mock

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from .. import extraction
from ..models import Document, TextStatus
from .helpers import make_pdf, upload
from .test_documents import DocumentTestCase, stored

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
        the save after it, ends well before, and three at once fit beside the server."""
        self.assertLessEqual(settings.KNOWLEDGE_READ_SECONDS, 60)
        self.assertLessEqual(settings.KNOWLEDGE_READ_BYTES, 512 * 1024 * 1024)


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
