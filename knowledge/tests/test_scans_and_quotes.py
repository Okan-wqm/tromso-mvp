"""What the library's search could not look into, and where a citation stands (package 10, E6): a scan has no text, so a word in
it is never found, and the search says which documents those are; an entry's page says on which page of the PDF its quote was
found. Both worked out on read, in both looks."""
import re
from html import unescape

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import softdelete
from core.island_props import props_of
from farm.tests.helpers import make_species, role

from ..models import Document, KnowledgeEntry
from .helpers import KnowledgeTestCase, make_pdf, upload
from .test_entries import EntryTestCase

LIST = reverse('knowledge:document_list')
LOOKS = ('classic', 'next')
SCAN = (None, None)                                       # two pages that are pictures


class LibraryCase(KnowledgeTestCase):
    def document(self, title, pdf=None, **fields):
        document = Document(title=title, **fields)
        if pdf is not None:
            document.file = upload(pdf)
        document.save()
        return document

    def searched(self, look='classic', **query):
        """(the page as text, its notice's words, {title: address} of the documents it names)."""
        response = self.client.get(LIST, {'q': 'nephrocalcinosis', 'ui': look, **query})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        if look == 'next':
            notices = [each for each in props_of(html, 'list-page')['notices'] if each['key'] == 'unsearched']
            if not notices:
                return '', {}
            notice, = notices
            return notice['text'], {link['label']: link['href'] for link in [notice['link'], *notice.get('more', [])]}
        found = re.search(r'<p class="notice" id="unsearched"><span>(.*?)</span></p>', html, re.S)
        if found is None:
            return '', {}
        links = re.findall(r'<a href="([^"]+)">([^<]+)</a>', found[1])
        return ' '.join(unescape(found[1].split('<a ')[0]).split()), {unescape(title): address for address, title in links}


class NotSearchedTests(LibraryCase):
    def test_the_search_says_which_documents_it_could_not_look_into(self):
        scan = self.document('Old vet report', make_pdf(*SCAN))
        other = self.document('A scanned thesis', make_pdf(None))
        read = self.document('Kidney health', make_pdf('Nephrocalcinosis was seen.'))
        self.document('Known by its reference only')      # no file: there is no text to look into
        for look in LOOKS:
            with self.subTest(look=look):
                said, named = self.searched(look)
                self.assertEqual(said, 'The text of 2 documents could not be searched: none was read from their PDFs, as with '
                                       'scans.')
                self.assertEqual(named, {each.title: reverse('knowledge:document_detail', args=[each.pk])
                                         for each in (scan, other)})
                self.assertEqual(list(named), ['A scanned thesis', 'Old vet report'])                    # by title
                # said when nothing is found too: there it matters most
                self.assertEqual(self.searched(look, q='zebrafish')[0], said)
                # nobody looked for anything: the list's own rows say "No text found"
                self.assertEqual(self.searched(look, q=''), ('', {}))
        for gone in (read, scan):
            softdelete.execute(softdelete.plan_delete(gone), self.user)
        for look in LOOKS:                                # a deleted one is not there to be looked into
            self.assertEqual(self.searched(look)[0], 'The text of 1 document could not be searched: none was read from its '
                                                     'PDF, as with a scan.')

    def test_a_file_that_could_not_be_read_is_said_too(self):
        broken = self.document('Broken file', b'%PDF-1.4 this is no document')
        self.assertEqual(broken.text_status, 'failed')
        for look in LOOKS:
            self.assertEqual(list(self.searched(look)[1]), ['Broken file'])

    def test_it_is_said_of_the_documents_the_filters_leave(self):
        salmon = make_species()
        self.document('Old', make_pdf(None), year=1998, topics=['water_quality'])
        limited = self.document('New', make_pdf(None), year=2020, topics=['health'])
        limited.species.add(salmon)
        for look in LOOKS:
            self.assertEqual(sorted(self.searched(look)[1]), ['New', 'Old'])
            self.assertEqual(list(self.searched(look, year='1998')[1]), ['Old'])
            self.assertEqual(list(self.searched(look, topic='health')[1]), ['New'])
            self.assertEqual(list(self.searched(look, species=str(salmon.pk))[1]), ['New'])

    def test_nothing_is_said_when_every_file_was_read(self):
        self.document('Kidney health', make_pdf('Nephrocalcinosis was seen.'))
        self.document('Known by its reference only')
        for look in LOOKS:
            self.assertEqual(self.searched(look), ('', {}))

    def test_many_are_counted_and_the_first_named(self):
        for number in range(8):
            self.document(f'Scan {number}', make_pdf(None))
        self.searched()                                   # what a first page reads once and keeps
        with CaptureQueriesContext(connection) as many:
            said, named = self.searched()
        self.assertEqual(said, 'The text of 8 documents could not be searched: none was read from their PDFs, as with scans. '
                               'The first 5 by title:')
        self.assertEqual(list(named), [f'Scan {number}' for number in range(5)])
        Document.objects.filter(title__in=[f'Scan {number}' for number in range(1, 8)]).delete()
        with CaptureQueriesContext(connection) as one:
            self.assertEqual(list(self.searched()[1]), ['Scan 0'])
        self.assertLessEqual(len(many), len(one))


class WhereTheQuoteStandsTests(EntryTestCase, LibraryCase):
    def entry_page(self, entry, look='classic'):
        response = self.client.get(reverse('knowledge:knowledgeentry_detail', args=[entry.pk]), {'ui': look})
        self.assertEqual(response.status_code, 200)
        return unescape(response.content.decode())

    def cited(self, pdf, quote, **fields):
        return self.make(document=self.document_of(pdf), quote=quote, **fields)

    def document_of(self, pdf):
        return LibraryCase.document(self, 'Smolt kidneys', pdf)

    def text_link(self, entry, number, screen=1):
        return f'{reverse("knowledge:document_text", args=[entry.document_id])}?page={screen}#page-{number}'

    def setUp(self):
        super().setUp()
        self.cited_document = self.document
        self.document = None

    def test_the_entry_says_on_which_page_its_quote_was_found(self):
        entry = self.cited(make_pdf('Methods and tanks', 'Nephrocalcinosis was seen in\nall tanks above 15 mg/L.'),
                           'Nephrocalcinosis was seen in all tanks')
        for look in LOOKS:
            page = self.entry_page(entry, look)
            self.assertIn('The quote is in the text of the PDF:', page)
            self.assertIn(f'<a href="{self.text_link(entry, 2)}">p. 2</a>', page)
        # worked out on read: another PDF in its place, and it says so at once
        entry.document.file = upload(make_pdf('Nephrocalcinosis was seen in all tanks'), name='other.pdf')
        entry.document.save()
        self.assertIn(f'<a href="{self.text_link(entry, 1)}">p. 1</a>', self.entry_page(entry))
        entry.document.file = upload(make_pdf('Something else'), name='third.pdf')
        entry.document.save()
        for look in LOOKS:
            page = self.entry_page(entry, look)
            self.assertIn('The quote was not found in the text of the PDF: check that it is copied exactly, and from this '
                          'document.', page)
            self.assertNotIn('The quote is in the text of the PDF:', page)

    def test_a_journals_own_page_number_is_said(self):
        entry = self.cited(make_pdf('Methods', 'Above 15 mg/L it was seen', first_label=236), 'Above 15 mg/L')
        self.assertIn(f'<a href="{self.text_link(entry, 2)}">p. 237</a>', self.entry_page(entry))

    def test_a_quote_over_a_pages_end_and_one_in_parts_name_every_page(self):
        pdf = make_pdf('Methods', 'Nephrocalcinosis was seen in', 'all tanks above 15 mg/L.', 'Nothing here', 'Growth fell.')
        over = self.cited(pdf, 'was seen in all tanks')
        self.assertIn(f'<a href="{self.text_link(over, 2)}">p. 2</a>, <a href="{self.text_link(over, 3)}">p. 3</a>',
                      self.entry_page(over))
        parts = self.make(document=over.document, quote='Nephrocalcinosis was seen … Growth fell.')
        page = self.entry_page(parts)
        self.assertIn('p. 2</a>, <a', page)
        self.assertIn('p. 5</a>', page)
        self.assertNotIn('p. 3</a>', page)
        self.assertIn('was not found', self.entry_page(self.make(document=over.document, quote='Growth fell … sharply')))

    def test_of_several_places_the_one_on_the_page_cited_is_named(self):
        entry = self.cited(make_pdf('Growth fell.', 'Methods', 'Growth fell.', first_label=40), 'Growth fell', pages='42')
        self.assertIn(f'<a href="{self.text_link(entry, 3)}">p. 42</a>', self.entry_page(entry))
        entry = self.make(document=entry.document, quote='Growth fell', pages='')
        self.assertIn(f'<a href="{self.text_link(entry, 1)}">p. 40</a>', self.entry_page(entry))

    def test_a_quote_from_a_scan_could_not_be_looked_for(self):
        entry = self.cited(make_pdf(*SCAN), 'Growth fell')
        for look in LOOKS:
            page = self.entry_page(entry, look)
            self.assertIn('No text was read from the PDF, so the quote could not be looked for in it.', page)
            self.assertNotIn('was not found', page)
        # a document without a file, an entry without a quote, another kind of source: nothing to look for, nothing said
        for quiet in (self.make(document=self.cited_document, quote='Growth fell'), self.make(document=entry.document),
                      self.make(source_kind='external', document=None, citation='Handbook', quote='Growth fell')):
            page = self.entry_page(quiet)
            self.assertNotIn('text of the PDF', page)
            self.assertNotIn('looked for', page)

    def test_who_may_not_read_the_library_is_given_no_link_into_it(self):
        entry = self.cited(make_pdf('Growth fell.'), 'Growth fell')
        self.user.groups.set([role('Entries only', 'view_knowledgeentry')])
        page = self.entry_page(entry)
        self.assertIn('p. 1', page)
        self.assertNotIn(reverse('knowledge:document_text', args=[entry.document_id]), page)
        self.assertEqual(KnowledgeEntry.objects.get(pk=entry.pk).version, entry.version)
