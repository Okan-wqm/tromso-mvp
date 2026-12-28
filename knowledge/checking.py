"""Whether what an entry cites is in the PDF it cites (D4): the page and the quote, compared with the pages read from the file
when an entry is saved. Said to the person, never refused: a file's text may be read badly, and a page may be numbered in a
way nothing in the file says. Nothing is said of a document without text (a scan, no file): there is nothing to compare with.
"""
import re
import unicodedata

from django.utils.translation import gettext as _, ngettext

from .models import SourceKind, TextStatus

# A page as typed: digits with the letters some journals put before them ("4", "e12"), or a roman number ("iv").
PAGE = re.compile(r'\b(?:[a-z]{0,2}[0-9]+|[ivxlcdm]+)\b', re.IGNORECASE)
RANGE = re.compile(r'^\D*([0-9]+)\s*[-‐-―]+\s*([0-9]+)\D*$')
# What a person leaves out of a quote, and what never tells two texts apart: spaces, the hyphens of line ends, the shape of
# quotation marks (a PDF's text has them as the printer set them).
LEFT_OUT = re.compile(r'\[?(?:…|\.{3,}|(?:\. ){2,}\.)\]?')
IGNORED = re.compile(r'[\s\-\u00ad‐-―"\'“”„«»‘’‚`´]+')


def doubts(entry):
    """What there is to say against the page and the quote of a saved entry, a list of sentences: [] when both are found, or
    when there is nothing to compare them with."""
    document = entry.document if entry.source_kind == SourceKind.DOCUMENT else None
    if document is None or document.text_status != TextStatus.EXTRACTED:
        return []
    found = []
    missing = missing_pages(entry.pages, document)
    if missing:
        found.append(ngettext('Page %(pages)s is not in the PDF, which has %(count)d page: check the page.',
                              'Page %(pages)s is not in the PDF, which has %(count)d pages: check the page.',
                              document.page_count) % {'pages': ', '.join(missing), 'count': document.page_count})
    if entry.quote and not has_quote(entry.quote, document):
        found.append(_('The quote was not found in the text of the PDF: check that it is copied exactly, and from this '
                       'document.'))
    return found


def missing_pages(typed, document):
    """The page numbers in `typed` ("4", "12–13", "4, 7") that are no page of the PDF: neither its nth page, nor a page it
    labels so (a journal's own number), nor within the pages of the reference ("45–67" of a file without labels). Only
    numbers are judged: "iv" or "e12" of a file without such labels may well be printed there."""
    numbers = [part for part in PAGE.findall(typed) if part.isdecimal()]
    if not numbers:
        return []
    labels = set(document.pages.exclude(label='').values_list('label', flat=True))
    printed = RANGE.match(document.page_range)
    first, last = (int(each) for each in printed.groups()) if printed else (1, 0)
    return [number for number in dict.fromkeys(numbers)
            if not 1 <= int(number) <= document.page_count and number not in labels and not first <= int(number) <= last]


def has_quote(quote, document):
    """Whether the words of `quote` are in the document's text, each part of it when it leaves something out ("…"). The pages
    are read as one text: a quote may run over a page's end."""
    text = _letters(' '.join(document.pages.order_by('number').values_list('text', flat=True)))
    return all(part in text for part in map(_letters, LEFT_OUT.split(quote)))


def _letters(text):
    return IGNORED.sub('', unicodedata.normalize('NFKC', text)).casefold()
