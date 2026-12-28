"""A document cited as APA 7 has it (knowledge.citation): organisations, two authors, several pages, initials."""
import html
import json

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from .. import citation
from ..citation import apa_author, plain, reference, short
from ..models import Document, KnowledgeEntry
from .helpers import KnowledgeTestCase, document_data, make_pdf, upload

MINISTRY = 'Norwegian Ministry of Trade, Industry and Fisheries'


class CitationTests(SimpleTestCase):
    def test_an_organisation_in_quotation_marks_is_cited_as_written(self):
        """COM-12: its comma made it a person, "Norwegian Ministry of Trade, I. a. F."."""
        for line in (f'"{MINISTRY}"', f'“{MINISTRY}”', f'«{MINISTRY}»', f'„{MINISTRY}“', f'”{MINISTRY}”'):
            with self.subTest(line):
                law = Document(title='Regulations', authors=line, year=2008)
                self.assertEqual(plain(law), f'{MINISTRY}. (2008). Regulations.')
                self.assertEqual(short(law), f'{MINISTRY} (2008)')
        self.assertIn(f'Berg, K., &amp; {MINISTRY}. (2008)', reference(Document(
            title='Regulations', authors=f'Berg, Kari\n“{MINISTRY}”', year=2008)))
        self.assertEqual(apa_author('Mattilsynet'), 'Mattilsynet')
        self.assertEqual(apa_author("O'Neil, Þór"), "O'Neil, Þ.")
        self.assertEqual(citation.names(f'“{MINISTRY}”\nBerg, Kari'), citation.names(f'{MINISTRY}\nBerg, Kari'))

    def test_two_authors_are_joined_by_and_in_a_sentence_and_by_an_ampersand_in_the_list(self):
        two = Document(title='Growth', authors='Olsen, Bjørn\nHansen, Kari', year=2019)
        self.assertEqual(short(two), 'Olsen and Hansen (2019)')
        self.assertEqual(plain(two), 'Olsen, B., & Hansen, K. (2019). Growth.')
        self.assertEqual(short(Document(title='G', authors='A, B\nC, D\nE, F', year=2019)), 'A et al. (2019)')

    def test_several_pages_are_pp_with_a_dash_between_the_first_and_the_last(self):
        for typed, cited in {'4': 'p. 4', 'e12': 'p. e12', 'iv': 'p. iv', 'A-12': 'p. A-12', '12–13': 'pp. 12–13', '12-13': 'pp. 12–13',
                             '12 - 13': 'pp. 12–13', '4, 7': 'pp. 4, 7', '4, 7-9': 'pp. 4, 7–9', 'iv-vi': 'pp. iv–vi',
                             '4 and 7': 'pp. 4 and 7', '4 & 7': 'pp. 4 & 7', 'e12-e14': 'pp. e12–e14'}.items():
            with self.subTest(typed):
                self.assertEqual(citation.pages(typed), cited)
        article = Document(title='Growth', authors='Olsen, Bjørn', year=2019, venue='Aquaculture', volume='512', page_range='45-67')
        self.assertEqual(plain(article), 'Olsen, B. (2019). Growth. Aquaculture, 512, 45–67.')

    def test_initials_keep_their_hyphen(self):
        for line, cited in {'Berg, Kari Anne': 'Berg, K. A.', 'Berg, K.-A.': 'Berg, K.-A.', 'Berg, Kari-Anne': 'Berg, K.-A.',
                            'Berg, K.A.': 'Berg, K. A.', 'Berg, K. A.': 'Berg, K. A.', 'Berg, J.-P. M.': 'Berg, J.-P. M.',
                            'Berg, ': 'Berg', 'Olsen, Bjørn Erik': 'Olsen, B. E.'}.items():
            with self.subTest(line):
                self.assertEqual(apa_author(line), cited)


class CitedOnThePagesTests(KnowledgeTestCase):
    def test_an_entrys_pages_read_the_same_in_the_list_and_on_the_document(self):
        document = Document.objects.create(title='Growth', authors='Olsen, Bjørn\nHansen, Kari', year=2019)
        KnowledgeEntry.objects.create(statement='Smolt grow.', topics=['growth'], source_kind='document', document=document,
                                      pages='12-13')
        for look in ('classic', 'next'):
            listed = self.client.get(reverse('knowledge:knowledgeentry_list'), {'ui': look})
            said = 'Olsen and Hansen (2019), pp. 12–13'
            self.assertIn(said if look == 'classic' else json.dumps(said)[1:-1], html.unescape(listed.content.decode()), look)
            self.assertContains(self.client.get(reverse('knowledge:document_detail', args=[document.pk]), {'ui': look}),
                                'pp. 12–13')

    def test_a_pdf_without_pages_is_not_called_a_scan(self):
        """COM-13."""
        empty = make_pdf()
        self.client.post(reverse('knowledge:document_create'), document_data(title='Empty', file=upload(empty)))
        document = Document.objects.get(title='Empty')
        with translation.override('en'):
            self.assertEqual((document.text_status, document.page_count), ('no_text', 0))
            self.assertEqual(document.text_summary(), 'The file has no pages: check that it is the right one, and complete.')
            page = self.client.get(reverse('knowledge:document_detail', args=[document.pk]))
        self.assertContains(page, 'The file has no pages')
        self.assertNotContains(page, 'scan')
