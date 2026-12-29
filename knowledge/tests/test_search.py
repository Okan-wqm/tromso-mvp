"""The library's and the entries' full-text search (knowledge.search), on real PDFs and through the list pages."""
from django.urls import reverse

from ..models import Document, DocumentPage, KnowledgeEntry
from .. import search
from ..search import highlight, parse, search_documents
from .helpers import KnowledgeTestCase, make_pdf, upload


class SearchTestCase(KnowledgeTestCase):
    def document(self, title, pdf=None, **fields):
        document = Document(title=title, **fields)
        if pdf is not None:
            document.file = upload(pdf)
        document.save()
        return document

    def found(self, query, **filters):
        response = self.client.get(reverse('knowledge:document_list'), {'q': query, **filters})
        self.assertEqual(response.status_code, 200)
        return list(response.context['objects'])

    def found_entries(self, query):
        return list(self.client.get(reverse('knowledge:knowledgeentry_list'), {'q': query}).context['objects'])


class DocumentSearchTests(SearchTestCase):
    def test_the_text_of_an_uploaded_pdf_is_found_with_its_page_and_passage(self):
        document = self.document('Kidney health of smolt', make_pdf('Methods and tanks', 'Nephrocalcinosis was seen '
                                                                    'above 15 mg/L of free CO2.'))
        self.document('Feeding tables')
        response = self.client.get(reverse('knowledge:document_list'), {'q': 'nephrocalcinosis'})
        self.assertEqual(list(response.context['objects']), [document])
        hit = response.context['objects'][0]
        self.assertEqual((hit.hit_page, hit.hit_label), (2, ''))
        self.assertIn('<mark>Nephrocalcinosis</mark>', str(highlight(hit.hit_text)))
        self.assertContains(response, '<span class="hit-page">p. 2</span>', html=True)
        detail = self.client.get(reverse('knowledge:document_detail', args=[document.pk]), {'q': 'nephrocalcinosis'})
        self.assertContains(detail, '<mark>Nephrocalcinosis</mark>')
        self.assertContains(detail, f"{reverse('knowledge:document_text', args=[document.pk])}?page=1#page-2")

    def test_a_title_hit_ranks_above_a_hit_in_the_text(self):
        in_text = self.document('Recirculation basics', make_pdf('Salinity is kept at 12 g/kg.'))
        in_abstract = self.document('Growth of cod', abstract='Salinity had no effect on growth.')
        in_title = self.document('Salinity and smolt quality')
        self.assertEqual(self.found('salinity'), [in_title, in_abstract, in_text])

    def test_a_word_is_found_in_any_of_the_three_languages(self):
        english = self.document('Disease in sea cages')
        norwegian = self.document('Rapport', abstract='Fiskehelse og velferd i oppdrett.', language='no')
        turkish = self.document('Rapor', abstract='Balıklarda hastalık ve refah.', language='tr')
        self.assertEqual(self.found('diseases'), [english])
        self.assertEqual(self.found('fisken'), [norwegian])
        self.assertEqual(self.found('balıklar'), [turkish])
        self.assertEqual(self.found('VELFERD'), [norwegian])

    def test_every_word_must_be_in_the_document_but_may_be_in_different_parts_of_it(self):
        document = self.document('Kidney health', make_pdf('Nephrocalcinosis in smolt'), authors='Olsen, Bjørn')
        self.assertEqual(self.found('Olsen nephrocalcinosis'), [document])
        self.assertEqual(self.found('Olsen zebrafish'), [])

    def test_short_stems_and_numbers_match_whole(self):
        ph = self.document('pH and alkalinity')
        self.document('Phosphorus in feed')
        fifteen = self.document('CO2 above 15 mg/L')
        self.document('CO2 above 150 mg/L')
        self.assertEqual(self.found('pH'), [ph])
        self.assertEqual(self.found('15'), [fifteen])

    def test_what_is_typed_is_never_read_as_query_syntax(self):
        document = self.document("Salmon's welfare & (oxygen)")
        for query in ("salmon's", "salmon & | ! ( ) :* \\ '", 'oxygen)', "welfare:*A"):
            self.assertIn(document, self.found(query), query)
        self.assertIsNone(parse('& | ! ( )'))
        response = self.client.get(reverse('knowledge:document_list'), {'q': '&|!'})
        self.assertEqual(list(response.context['objects']), [])
        self.assertContains(response, 'No documents match')

    def test_a_deleted_document_is_not_found_nor_its_pages(self):
        document = self.document('Lumpfish welfare', make_pdf('Lumpfish need shelter'))
        document.soft_delete(self.user)
        self.assertEqual(self.found('lumpfish'), [])
        self.assertEqual(self.found('shelter'), [])

    def test_search_and_filters_combine(self):
        health = self.document('Gill health', topics=['health'], year=2020)
        self.document('Gill design of feeders', topics=['equipment'], year=2020)
        self.document('Smolt quality', year=2021)
        self.assertEqual(self.found('gill', topic='health'), [health])
        self.assertEqual(self.found('gill', year='2021'), [])
        self.assertEqual(len(self.found('gill', year='2020')), 2)

    def test_a_passage_is_escaped_with_only_the_found_words_marked(self):
        document = self.document('Odd text', make_pdf('<script>alert(1)</script> oxygen'))
        response = self.client.get(reverse('knowledge:document_list'), {'q': 'oxygen'})
        self.assertNotContains(response, '<script>alert')
        self.assertContains(response, '<mark>oxygen</mark>')
        self.assertEqual(str(highlight('a <b>\x02x & y\x03')), 'a &lt;b&gt;<mark>x &amp; y</mark>')
        self.assertEqual(highlight(None), '')
        self.assertEqual(self.found('oxygen'), [document])


class LettersTests(SearchTestCase):
    """The library folds its letters as every search does (core.find; COM-3, COM-8), and more of what a PDF's text holds."""

    def test_every_way_to_write_a_word_finds_it(self):
        texts = {
            'Free CO₂ in RAS': ('CO2', 'co2', 'CO₂', 'co₂'), 'Total NH₄⁺ and NH₃-N': ('NH4', 'nh₄⁺', 'NH3', 'NH3-N'),
            'H₂S i anlegget': ('H2S', 'h₂s'), 'A\u030asen settefisk': ('Åsen', 'åsen', 'A\u030asen', 'ÅSEN'),
            'BALIK SAĞLIĞI VE REFAHI': ('balık', 'balik', 'BALIK', 'sağlık', 'sağlığı', 'SAĞLIĞI', 'refah'),
            'Balık sağlığı': ('balık', 'balik', 'BALIK', 'sağlık', 'SAĞLIĞI', 'sağlığı'),
            'İZMİR ÇİFTLİĞİ': ('izmir', 'İzmir', 'IZMIR', 'ızmır', 'çiftlik', 'çiftliği', 'ÇİFTLİK'),
            'Tromsø ved sjøen': ('tromsø', 'TROMSØ'), 'Oksijen ISI': ('ısı', 'isi', 'ISI'),
            '10⁶ cells': ('10⁶', '106'), 'Deniz kanadı için': ('kanadı',), 'ağacı': ('ağaç', 'AĞAÇ')}
        for text, queries in texts.items():
            for place in ('title', 'abstract', 'page'):
                document = self.document(text if place == 'title' else 'Some title', abstract=text if place == 'abstract' else '')
                if place == 'page':
                    DocumentPage.objects.create(document=document, number=1, text=text)
                for query in queries:
                    with self.subTest(text=text, place=place, query=query):
                        self.assertIn(document, search_documents(Document.objects.filter(pk=document.pk), query))
        entry = KnowledgeEntry.objects.create(statement='CO₂ above 15 mg/L harms smolt.', topics=['health'],
                                              source_kind='expert', expert='IŞIK')
        for query in ('co2', 'CO₂', 'ışık', 'işik'):
            self.assertEqual(self.found_entries(query), [entry], query)

    def test_words_that_differ_by_more_stay_apart(self):
        """No letter without its mark, and no English word for another: a Turkish stem's last letter softens, "feet" does not."""
        feed, head = self.document('Feed tables'), self.document('Head kidney')
        self.document('Çiftlik')
        for query in ('feet', 'heat', 'ciftlik'):
            self.assertEqual(self.found(query), [], query)
        self.assertEqual((self.found('feed'), self.found('head')), ([feed], [head]))
        self.assertEqual([search.softened(stem) for stem in ('sağlık', 'ağaç', 'başlat', 'feet', 'group', 'balıklar', 'çok')],
                         ['sağlığ', 'ağac', 'başlad', None, None, None, None])

    def test_the_words_of_a_turkish_text_are_marked_whichever_i_is_typed(self):
        document = self.document('Rapor')
        DocumentPage.objects.create(document=document, number=1, text='Balıklarda hastalık ve sağlığın korunması.')
        for query in ('balık', 'BALIK', 'balik', 'balıklar'):
            hit = search_documents(Document.objects.all(), query).get(pk=document.pk)
            self.assertIn('<mark>Balıklarda</mark>', str(highlight(hit.hit_text)), query)

    def test_a_word_broken_at_a_lines_end_is_found_whole_and_in_its_parts(self):
        document = self.document('Kidneys', make_pdf('Smolt showed severe nephro-\ncalcinosis after long expo-\nsure to CO2 and '
                                                     'long-\nterm stress, 15-\n20 days'))
        for query in ('nephrocalcinosis', 'severe nephrocalcinosis', 'exposure', 'long', 'term', 'calcinosis', '15'):
            self.assertEqual(self.found(query), [document], query)
        self.assertEqual(self.found('1520'), [])

    def test_a_title_hit_still_ranks_above_a_page_that_says_the_word_often(self):
        often = self.document('Basics', make_pdf('salinity ' * 40))
        once = self.document('Salinity of smolt')
        self.assertEqual(self.found('salinity'), [once, often])

    def test_a_page_of_any_length_is_kept_whole_and_its_beginning_is_searched(self):
        """COM-7: a table printed as one page of a million characters was a server error (one vector holds 1 MB)."""
        long = 'oksygen ' + ' '.join(f'verdi{number:07}' for number in range(100_000))
        document = self.document('Målinger')
        page = DocumentPage.objects.create(document=document, number=1, text=long)
        page.refresh_from_db()
        self.assertEqual(len(page.text), len(long))
        self.assertGreater(len(long), 1_200_000)
        self.assertEqual(self.found('oksygen verdi0000100'), [document])
        hard = ' '.join(f'{"".join(chr(0x430 + int(digit)) for digit in f"{number:06}")}-{"".join(chr(0x440 + int(digit)) for digit in f"{number * 7919 % 1_000_000:06}")}'
                        for number in range(20_000))
        self.assertEqual(DocumentPage.objects.create(document=document, number=2, text=hard).number, 2)


class EntrySearchTests(SearchTestCase):
    def test_entries_are_found_by_their_words_and_by_those_of_the_document_they_cite(self):
        olsen = self.document('Kidney health of smolt', authors='Olsen, Bjørn')
        cited = KnowledgeEntry.objects.create(statement='CO2 above 15 mg/L causes nephrocalcinosis.',
                                              topics=['health'], source_kind='document', document=olsen)
        observed = KnowledgeEntry.objects.create(statement='Feed orders arrive three days after they are placed.',
                                                 topics=['procurement'], source_kind='expert',
                                                 expert='Kari Nordmann')
        self.assertEqual(self.found_entries('nephrocalcinosis'), [cited])
        self.assertEqual(self.found_entries('Olsen'), [cited])
        self.assertEqual(self.found_entries('ordered'), [observed])
        self.assertEqual(self.found_entries('Nordmann'), [observed])
        self.assertEqual(self.found_entries('placed Nordmann'), [observed])
        self.assertEqual(self.found_entries('zebrafish'), [])

    def test_the_statement_ranks_above_the_quote(self):
        in_quote = KnowledgeEntry.objects.create(statement='Smolt need clean water.', quote='Turbidity above 10 NTU.',
                                                 topics=['water_quality'], source_kind='external', citation='A')
        in_statement = KnowledgeEntry.objects.create(statement='Turbidity above 10 NTU stresses smolt.',
                                                     topics=['water_quality'], source_kind='external', citation='B')
        self.assertEqual(self.found_entries('turbidity'), [in_statement, in_quote])
