"""A cited document that becomes another source takes the reviews of its entries back (12b-G10), through the pages, and what
an entry says of its source is held against the PDF it cites (D4) and the calendar (D5)."""
import html
import re
from datetime import timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import softdelete
from core.audit import message
from core.models import AuditLog
from farm.clocks import clocks

from ..models import Document, KnowledgeEntry
from .helpers import document_data, make_pdf, upload
from .test_entries import EntryTestCase, stored


class SourceTestCase(EntryTestCase):
    def setUp(self):
        super().setUp()
        self.add_document()

    def add_document(self):
        Document.objects.all().update(doi='')
        self.document = Document(title='Carbon dioxide and growth', authors='Olsen, Bjørn\nHansen, Kari', year=2019,
                                 doi='10.1000/co2')
        self.document.file = upload(make_pdf('First page', 'Above 15 mg/L, nephro-\ncalcinosis was seen', 'Third'))
        self.document.save()

    def edit_document(self, **overrides):
        document = Document.objects.get(pk=self.document.pk)
        data = document_data(title=document.title, authors=document.authors, year=document.year or '', doi=document.doi,
                             version=document.version)
        response = self.client.post(reverse('knowledge:document_edit', args=[document.pk]), {**data, **overrides}, follow=True)
        self.assertTrue(response.redirect_chain, 'the edit was refused')
        return html.unescape(response.content.decode())


class ReviewUndoneTests(SourceTestCase):
    def test_another_file_doi_author_or_year_makes_the_reviewed_entries_drafts(self):
        changes = {'file': {'file': upload(make_pdf('another text'), name='other.pdf')}, 'authors': {'authors': 'Berg, Carl'},
                   'year': {'year': '2001'}, 'doi': {'doi': '10.1000/other'}, 'file taken away': {'file-clear': 'on'}}
        for name, change in changes.items():
            with self.subTest(name):
                self.add_document()
                entry, draft = self.make(pages='2'), self.make(statement='Never reviewed')
                self.review(entry)
                page = self.edit_document(**change)
                self.assertEqual(stored(entry, 'status', 'reviewed_by', 'reviewed_at', 'version', 'updated_by'),
                                 ('draft', None, None, 3, self.user))
                self.assertEqual(stored(draft, 'status', 'version'), ('draft', 1))
                self.assertIn('1 reviewed entry that cites it is a draft again, until it is reviewed anew.', page)
                logged = AuditLog.objects.get(entity_id=entry.pk, changes__has_key='Reason')
                field = name.split()[0]
                self.assertEqual(logged.changes['Status'], [message('Reviewed'), message('Draft')])
                self.assertEqual(logged.changes['Reason'], [None, message('The document it cites changed')])
                self.assertEqual(logged.changes['Changed in the document'],
                                 [None, [message({'file': 'PDF file', 'doi': 'DOI'}.get(field, field.capitalize()))]])

    def test_what_does_not_make_it_another_source_keeps_the_review(self):
        entry = self.make(pages='2')
        self.review(entry)
        for change in ({'title': 'Carbon dioxide and the growth of salmon'}, {'venue': 'Aquaculture', 'volume': '512'},
                       {'abstract': 'What it is about'}, {'authors': ' Olsen,  Bjørn \n\nHansen, Kari'},
                       {'doi': 'https://doi.org/10.1000/CO2'}):
            page = self.edit_document(**change)
            self.assertEqual(stored(entry, 'status', 'version'), ('reviewed', 2), change)
            self.assertNotIn('draft again', page)
        Document.objects.all().update(doi='', year=None, authors='')
        self.edit_document(doi='10.1000/found', year='2019', authors='Olsen, Bjørn')     # the reference completed
        self.assertEqual(stored(entry, 'status', 'version'), ('reviewed', 2))

    def test_the_form_says_first_how_many_reviews_it_would_undo(self):
        said = '2 reviewed entries cite this document: a change of its file, authors, year or DOI makes them drafts again'
        url = reverse('knowledge:document_edit', args=[self.document.pk])
        self.assertNotIn('reviewed entr', self.client.get(url).content.decode())
        for number in range(2):
            self.review(self.make(statement=f'Statement {number}'))
        for look in ('classic', 'next'):
            self.assertIn(said, html.unescape(self.client.get(f'{url}?ui={look}').content.decode()), look)

    def test_a_deleted_entry_does_not_come_back_with_a_review_of_the_old_source(self):
        entry = self.make()
        self.review(entry)
        softdelete.execute(softdelete.plan_delete(KnowledgeEntry.objects.get()), self.user)
        page = self.edit_document(year='2001')
        self.assertNotIn('draft again', page)        # none of the live ones
        softdelete.restore(KnowledgeEntry.all_objects.get(pk=entry.pk), self.user)
        self.assertEqual(stored(entry, 'status', 'is_deleted'), ('draft', False))

    def test_a_review_of_the_document_as_it_was_is_refused(self):
        """The reviewer read the entry and its source; the PDF is replaced; they press Mark as reviewed."""
        entry = self.make()
        for look in ('classic', 'next'):
            page = html.unescape(self.client.get(f'{reverse("knowledge:knowledgeentry_edit", args=[entry.pk])}?ui={look}')
                                 .content.decode())
            self.assertIn('source_version', page, look)
        read = {'status': 'reviewed', 'version': str(entry.version), 'source_version': str(self.document.version)}
        self.edit_document(file=upload(make_pdf('another text')))
        url = reverse('knowledge:entry_review', args=[entry.pk])
        refused = self.client.post(url, read, follow=True)
        self.assertContains(refused, 'Someone changed the document this entry cites while you were reading it.')
        self.assertEqual(stored(entry, 'status'), ('draft',))
        read['source_version'] = str(Document.objects.get(pk=self.document.pk).version)
        self.client.post(url, read)
        self.assertEqual(stored(entry, 'status'), ('reviewed',))

    def test_the_entries_are_locked_before_the_document(self):
        entry = self.make()
        self.review(entry)
        with CaptureQueriesContext(connection) as queries:
            self.edit_document(year='2001')
        locks = [query['sql'] for query in queries if 'FOR UPDATE' in query['sql'] or 'FOR NO KEY UPDATE' in query['sql']]
        locked = [re.search(r'FOR (?:NO KEY )?UPDATE OF "(\w+)"', sql)[1] for sql in locks]
        self.assertIn('documents', locked)
        self.assertEqual(locked[0], 'knowledge_entries')


class CheckedAgainstThePdfTests(SourceTestCase):
    PAGE = 'is not in the PDF, which has 3 pages'
    QUOTE = 'The quote was not found in the text of the PDF'

    def saved(self, **overrides):
        """What the page says after an entry is saved."""
        response = self.client.post(reverse('knowledge:knowledgeentry_create'),
                                    {**{'statement': 'CO2 harms smolt.', 'topics': ['health'], 'source_kind': 'document',
                                        'document': str(self.document.pk)}, **overrides}, follow=True)
        self.assertTrue(response.redirect_chain, 'the entry was refused')
        return html.unescape(response.content.decode())

    def test_a_page_or_a_quote_that_is_not_in_the_pdf_is_said_and_saved(self):
        page = self.saved(pages='900', quote='No fish was harmed')
        self.assertIn(f'Page 900 {self.PAGE}: check the page.', page)
        self.assertIn(self.QUOTE, page)
        self.assertEqual(KnowledgeEntry.objects.get().pages, '900')

    def test_what_is_there_is_not_doubted(self):
        for pages, quote in (('2', 'Above 15 mg/L, nephrocalcinosis was seen'), ('1–3', 'above 15 mg/l, … was  seen'),
                             ('', 'First page Above 15'), ('iv', '')):
            page = self.saved(pages=pages, quote=quote)
            self.assertNotIn(self.PAGE, page, pages)
            self.assertNotIn(self.QUOTE, page, quote)

    def test_a_journals_own_page_numbers_count(self):
        from ..checking import missing_pages
        self.assertEqual(missing_pages('2, 46–47, 90', self.document), ['46', '47', '90'])
        self.document.page_range = '45–67'
        self.assertEqual(missing_pages('2, 46–47, 90', self.document), ['90'])
        self.document.page_range = ''
        self.document.file = upload(make_pdf('One', 'Two', first_label=237))
        self.document.save()
        self.assertEqual(missing_pages('238', self.document), [])
        self.assertEqual(missing_pages('239', self.document), ['239'])

    def test_a_document_without_text_is_not_compared(self):
        self.document.file = upload(make_pdf(None))
        self.document.save()
        page = self.saved(pages='900', quote='No fish was harmed')
        self.assertNotIn('is not in the PDF', page)
        self.assertNotIn(self.QUOTE, page)


class ObservedOnTests(EntryTestCase):
    def test_a_day_that_has_not_come_yet_is_refused(self):
        latest = max(clock.today for clock in clocks())
        def observed(day):
            return self.create(source_kind='expert', expert='Kari', document='', observed_on=day.isoformat())
        self.assertEqual(self.errors(observed(latest + timedelta(days=1)))['observed_on'], ['The date cannot be in the future.'])
        self.assertFalse(KnowledgeEntry.objects.exists())
        observed(latest)
        self.assertEqual(KnowledgeEntry.objects.get().observed_on, latest)
