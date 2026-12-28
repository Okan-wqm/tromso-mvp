"""The library's PDF reader, run as a process of its own by knowledge.extraction: `python -m knowledge.pdftext <limits>`, the
PDF on its standard input, what it read as JSON on its standard output. It knows nothing of Django, the database or the
server's settings, and is ended from outside when it takes too long.

Its limits (a JSON object: pages, characters, seconds, bytes) hold inside it too: more pages or text than allowed ends the
reading at once, more memory than allowed is refused by the kernel, and one whose server is gone ends by its processor time.

A hostile or broken PDF can make any reader fail in its own way (pypdf raises many kinds of errors), so every error becomes
an answer with its type and message: nothing is swallowed.

Each page's text is normalised to NFKC, so the ligatures a PDF stores (ﬁ, ﬂ, ﬃ) read as the letters people
type and a subscript ₂ as 2 ("CO₂" reads "CO2"). A raised digit or sign and a fraction stay as they are: 10⁶ is not 106,
nor 1½ 11⁄2; the search finds them typed either way (core.find). Control characters are removed: PostgreSQL text
cannot hold NUL, and the search's highlight markers (knowledge.search) can then never occur in a text; so is half a
character (a lone surrogate, from a broken font map), which no text can hold. Line breaks, tabs and form feeds stay.
"""
import io
import json
import os
import re
import sys
import unicodedata

LABEL_LENGTH = 30           # DocumentPage.label
KEPT_CONTROLS = {'\n', '\t', '\f'}
RAISED = re.compile('([\u2070\u00b9\u00b2\u00b3\u2074-\u207b\u00bc-\u00be\u2150-\u215f\u2189]+)')    # ⁰¹²³⁴…⁹⁺⁻ and ¼½¾⅐…⅟↉


def clean(text):
    """A page's text as it is stored: NFKC but for raised digits and fractions, without control characters, trimmed."""
    text = (text or '').encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'ignore')     # halves of a pair joined
    text = ''.join(part if RAISED.match(part) else unicodedata.normalize('NFKC', part) for part in RAISED.split(text))
    return ''.join(ch for ch in text if ch in KEPT_CONTROLS or unicodedata.category(ch) != 'Cc').strip()


def read(stream, pages, characters):
    """{'pages': [[label, text], ...]} of the PDF in `stream`; {'refused': why} (password, pages, characters, memory);
    {'error': the reader's own words}."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(stream)
        if reader.is_encrypted and not reader.decrypt(''):
            return {'refused': 'password'}
        if len(reader.pages) > pages:
            return {'refused': 'pages'}
        labels, found, total = _labels(reader), [], 0
        for number, (label, page) in enumerate(zip(labels, reader.pages), 1):
            text = clean(page.extract_text())
            total += len(text)
            if total > characters:
                return {'refused': 'characters'}
            found.append([label if label != str(number) else '', text])
        return {'pages': found}
    except MemoryError:
        return {'refused': 'memory'}
    except Exception as error:   # any failure of the reader on this file, recorded on the document
        return {'error': clean(f'{type(error).__name__}: {error}')}


def _labels(reader):
    """The page labels the PDF declares (a journal's page numbers), one per page; a file without them, or with
    labels the reader cannot make sense of, numbers its pages 1, 2, 3."""
    count = len(reader.pages)
    try:
        labels = [str(label)[:LABEL_LENGTH] for label in reader.page_labels]
    except Exception:   # labels are a nicety: a broken label tree must not cost the text
        labels = []
    return labels if len(labels) == count else [str(number) for number in range(1, count + 1)]


def main():
    import resource
    limits = json.loads(sys.argv[1])
    resource.setrlimit(resource.RLIMIT_AS, (limits['bytes'], limits['bytes']))
    seconds = int(limits['seconds']) + 5        # the server ends it first, by the clock; this is for a server that is gone
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    os.nice(10)                                 # the pages people wait for go first
    try:
        with open('/proc/self/oom_score_adj', 'w') as score:
            score.write('1000')                 # and when memory runs out in the container, the server's processes stay
    except OSError:
        pass
    answer, sys.stdout = sys.stdout, sys.stderr
    json.dump(read(io.BytesIO(sys.stdin.buffer.read()), limits['pages'], limits['characters']), answer)


if __name__ == '__main__':
    main()
