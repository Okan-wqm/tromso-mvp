"""Reading the text of an uploaded PDF, page by page (pypdf, in knowledge.pdftext).

The text is what the library searches and what the AI agents will later read and cite: it is kept per page,
so a hit, a quote or an agent's citation can say "p. 4". The outcome is one of three, never an exception:

- the text of each page (`TEXT_FOUND`), when at least one page has text;
- no text (`NO_TEXT`): a PDF that opens but holds only images, a scan. It is not an error; its text needs
  OCR, which is not done yet;
- could not be read (`FAILED`), with the reason: a damaged or password-protected file, or one over a limit. The PDF is kept
  all the same (a browser may still show it); the reason is shown on the document.

How much work a PDF is cannot be told from its size, so the reading has limits of its own (settings, KNOWLEDGE_READ_*: pages,
characters, seconds, memory) and is done in a process of its own that is ended when its time is up: a thread of the web
server could not be ended. A document over a limit has no text at all, never a part of it: a search that finds nothing in it
must not look like a search of the whole.

And only so many are read at once by the whole server (KNOWLEDGE_READ_AT_ONCE), whoever sends them: each holds the thread of its
request, and the pages need most of those. A reading takes one of so many places in the database, tried and never waited for;
one that finds none is refused before anything is saved. A place is a lock of the request's own session, so the place of a
request, a process or a server that dies is free again by itself.
"""
import json
import logging
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils.translation import gettext, gettext_lazy as _, gettext_noop

from .pdftext import LABEL_LENGTH, clean

__all__ = ['ERROR_LENGTH', 'LABEL_LENGTH', 'Extraction', 'Page', 'clean', 'read_pdf', 'reading_of', 'said']

TEXT_FOUND, NO_TEXT, FAILED = 'extracted', 'no_text', 'failed'
ERROR_LENGTH = 500          # Document.text_error

# Why a text was not read, in our own words: stored in English, said in the reader's language (`said`).
PASSWORD = gettext_noop('The PDF is protected by a password.')
TOO_MANY_PAGES = gettext_noop('The PDF has more pages than the library reads from one file.')
TOO_MUCH_TEXT = gettext_noop('The PDF holds more text than the library reads from one file.')
TOO_MUCH_WORK = gettext_noop('Reading the PDF takes more time or memory than the library gives one file.')
OVER_A_LIMIT = (TOO_MANY_PAGES, TOO_MUCH_TEXT, TOO_MUCH_WORK)
REFUSED = {'password': PASSWORD, 'pages': TOO_MANY_PAGES, 'characters': TOO_MUCH_TEXT, 'memory': TOO_MUCH_WORK}

# Why a file was not read now: nothing of it is wrong.
ALL_PLACES_TAKEN = _('Not saved: the library is reading as many PDFs as it reads at once. Wait a minute, then save again. If the '
                     'File field is empty, choose the PDF again.')
PLACE = 426_160_730         # the advisory lock class of a reading's place (with its number): an identity

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Page:
    number: int      # 1 for the first page of the file
    label: str       # the page's own number as the PDF labels it ('237', 'iv'); '' when it has none of its own
    text: str


@dataclass(frozen=True)
class Extraction:
    status: str
    pages: list = field(default_factory=list)   # every page of the file, with or without text
    error: str = ''

    @property
    def page_count(self):
        return len(self.pages) if self.status != FAILED else None


def read_pdf(stream):
    """The text of the PDF in `stream` (a binary file object), page by page. The stream is read from its
    start and left at its start, ready to be stored."""
    limits = {'pages': settings.KNOWLEDGE_READ_PAGES, 'characters': settings.KNOWLEDGE_READ_CHARACTERS,
              'seconds': settings.KNOWLEDGE_READ_SECONDS, 'bytes': settings.KNOWLEDGE_READ_BYTES}
    stream.seek(0)
    try:
        done = subprocess.run(
            [sys.executable, '-m', 'knowledge.pdftext', json.dumps(limits)], input=stream.read(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=settings.KNOWLEDGE_READ_SECONDS,
            cwd=settings.BASE_DIR, env={'LANG': 'C.UTF-8'})     # none of the server's environment: a file from outside is read
    except subprocess.TimeoutExpired:       # the process was ended
        return Extraction(FAILED, error=TOO_MUCH_WORK)
    finally:
        stream.seek(0)
    if done.returncode:
        logger.warning('The process reading a PDF ended with status %s.', done.returncode)
        return Extraction(FAILED, error=TOO_MUCH_WORK)
    answer = json.loads(done.stdout)
    if 'pages' not in answer:
        return Extraction(FAILED, error=REFUSED[answer['refused']] if 'refused' in answer else answer['error'][:ERROR_LENGTH])
    pages = [Page(number, label, text) for number, (label, text) in enumerate(answer['pages'], 1)]
    return Extraction(TEXT_FOUND if any(page.text for page in pages) else NO_TEXT, pages)


@contextmanager
def _place():
    """One of the server's places for a reading, given back however the reading ends; ValidationError when all are taken."""
    with connection.cursor() as cursor:
        for number in range(settings.KNOWLEDGE_READ_AT_ONCE):
            cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [PLACE, number])
            if cursor.fetchone()[0]:
                break
        else:
            raise ValidationError(ALL_PLACES_TAKEN, code='busy')
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [PLACE, number])


def reading_of(upload):
    """What reading an uploaded file gave: read once, whoever asks first. The document's form asks before its save opens a
    transaction, which a long reading would hold open; Document.save asks for one no form has read. ValidationError when the
    server reads as many as it does at once: nothing is saved then."""
    if not hasattr(upload, 'reading'):
        with _place():
            upload.reading = read_pdf(upload)
    return upload.reading


def said(reason):
    """Why a text could not be read, in the reader's language, and what can be done about a file over a limit. The words of
    the PDF reader itself stay as they are."""
    if reason in OVER_A_LIMIT:
        return ' '.join([gettext(reason), gettext('The file is kept and can be opened, but the search does not find its words. '
                                                  'Split into smaller files, it can be read.')])
    return gettext(reason) if reason in REFUSED.values() else reason
