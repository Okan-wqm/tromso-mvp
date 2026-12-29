"""A document as a reference list cites it, in the shape of APA 7:

    Olsen, B. E., & Hansen, K. (2019). Carbon dioxide and growth of Atlantic salmon. Aquaculture, 512(3),
    45–67. https://doi.org/10.1016/j.aquaculture.2019.01.001

and as a text cites it in passing: "Olsen and Hansen (2019)", "Olsen et al. (2019)" ("&" stands only in the list and
between brackets).

Authors are the document's lines, family name first ("Olsen, Bjørn Erik"); a line without a comma (an
organisation, "Mattilsynet") is cited as it is written, and so is one in quotation marks, without them: an organisation
with a comma in its name (“Norwegian Ministry of Trade, Industry and Fisheries”). The venue (the journal) and its volume are in italics;
a document without authors is cited by its title, one without a year with "n.d.". One builder serves the HTML
of the pages and the plain text an agent will quote, so the two never differ.
"""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

DOI_LINK = 'https://doi.org/'
# The quotation marks an organisation's name is put in, the opening with its closing ones.
QUOTED = re.compile(r'^(?:"(.+)"|[“”„](.+)[“”]|«(.+)»|»(.+)«|[‘’‚](.+)[‘’]|\'(.+)\')$')
HYPHENS = '-\u2010\u2011'         # as typed or as a PDF has them: the plain one, the hyphen, the one that never breaks
# Two page numbers with something between them ("12–13", "4, 7", "iv-vi"); "A-12" is one page, an appendix's.
_NUMBER = r'(?:[0-9]+|[ivxlcdm]+)'
RANGE = re.compile(rf'(?<=[0-9ivxlcdm])\s*[{HYPHENS}]\s*(?=[A-Za-z]{{0,2}}[0-9]|[ivxlcdm])')
SEVERAL = re.compile(rf'(?<![A-Za-z]){_NUMBER}\s*(?:[{HYPHENS}\u2012-\u2014,;&]|\s(?:and|og|ve)\s)\s*[A-Za-z]{{0,2}}{_NUMBER}')
APA_LISTED = 20     # APA 7 lists up to 20 authors; beyond that the first 19, an ellipsis and the last


def author_lines(text):
    """The authors, one per line, in their order."""
    return [line.strip() for line in (text or '').splitlines() if line.strip()]


def organisation(line):
    """The name of an organisation written in quotation marks, without them; None for any other line."""
    found = QUOTED.match(line)
    return next(name for name in found.groups() if name).strip() if found else None


def names(text):
    """The authors as they are cited, to tell whether two texts name the same ones: quotation marks change nobody."""
    return [organisation(line) or line for line in author_lines(text)]


def family_name(line):
    return organisation(line) or line.split(',', 1)[0].strip()


def initials(given):
    """'Bjørn Erik' as 'B. E.', 'Bjørn-Erik' and 'B.-E.' as 'B.-E.', 'B.E.' as 'B. E.'."""
    parts = re.findall(rf'([{HYPHENS}]?)([^{HYPHENS}\s.]+)', given)
    return ''.join(f'{"-" if hyphen else " "}{name[0]}.' for hyphen, name in parts).lstrip(' -')


def apa_author(line):
    """'Olsen, Bjørn Erik' as 'Olsen, B. E.'; an organisation as written."""
    if organisation(line):
        return organisation(line)
    if ',' not in line:
        return line
    family, given = (part.strip() for part in line.split(',', 1))
    shown = initials(given)
    return f'{family}, {shown}' if shown else family


def apa_authors(lines):
    """The author part of a reference: 'A', 'A, & B', 'A, B, & C'; past 20, the first 19, '…' and the last."""
    names = [apa_author(line) for line in lines]
    if len(names) <= 1:
        return ''.join(names)
    if len(names) > APA_LISTED:
        return ', '.join(names[:APA_LISTED - 1]) + ', … ' + names[-1]
    return ', '.join(names[:-1]) + ', & ' + names[-1]


def short_authors(lines):
    """How a text names the authors in passing: 'Olsen', 'Olsen and Hansen', 'Olsen et al.'."""
    families = [family_name(line) for line in lines]
    if len(families) > 2:
        return _('%(first)s et al.') % {'first': families[0]}
    if len(families) == 2:
        return _('%(first)s and %(second)s') % {'first': families[0], 'second': families[1]}
    return ''.join(families)


def year_of(document):
    return str(document.year) if document.year else _('n.d.')


def dashed(pages):
    """Page numbers with a dash between the first and the last: '45-67' as '45–67'."""
    return RANGE.sub('–', pages)


def pages(typed):
    """The pages a text cites: 'p. 4', 'pp. 12–13', 'pp. 4, 7'."""
    if SEVERAL.search(typed):
        return _('pp. %(pages)s') % {'pages': dashed(typed)}
    return _('p. %(page)s') % {'page': typed}


def sentence(text):
    """A title or a name as a sentence of the reference: it ends with a full stop unless it ends with one already
    (or with ? or !)."""
    text = text.strip()
    return text if text.endswith(('.', '?', '!')) else f'{text}.'


def short(document):
    """'Olsen et al. (2019)'; a document without authors by its title."""
    lines = author_lines(document.authors)
    who = short_authors(lines) if lines else document.short_title()
    return f'{who} ({year_of(document)})'


def link(document):
    """Where the document is found: its DOI as a link, else its address; '' when it has neither."""
    return f'{DOI_LINK}{document.doi}' if document.doi else document.url


def _build(document, text, italic, linked):
    """The reference made of `text` (plain or escaped), `italic` and `linked` pieces."""
    lines = author_lines(document.authors)
    if lines:
        head = f'{text(sentence(apa_authors(lines)))} ({text(year_of(document))}). {text(sentence(document.title))}'
    else:
        head = f'{text(sentence(document.title))} ({text(year_of(document))}).'
    source = []
    if document.venue:
        source.append(italic(document.venue))
    if document.volume or document.issue:
        volume = italic(document.volume) if document.volume else ''
        source.append(volume + (f'({text(document.issue)})' if document.issue else ''))
    if document.page_range:
        source.append(text(dashed(document.page_range)))
    parts = [head]
    if source:
        parts.append(', '.join(source) + '.')
    if link(document):
        parts.append(linked(link(document)))
    return ' '.join(parts)


def reference(document):
    """The reference as HTML: the venue and the volume in italics, the link clickable."""
    return mark_safe(_build(
        document, escape, lambda value: f'<i>{escape(value)}</i>',
        lambda url: f'<a href="{escape(url)}" rel="noopener noreferrer">{escape(url)}</a>'))


def plain(document):
    """The reference as plain text, as an agent will quote it or a person copies it into a paper."""
    same = lambda value: value
    return _build(document, same, same, same)
