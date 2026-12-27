"""The store's words read right in a sentence (INV-V3 of the correctness audit of 2026-12-26), and one of them alone: the
stock operation "Issue" (taking stock out for use) is a word of its own in every language: it shared its message
with a journal's issue (knowledge.Document.issue), so Turkish read it as "Sayı" (a number) on the storage page."""
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from farm.models import Medicine
from knowledge.models import Document

from .. import services
from ..models import InventoryLine, OperationKind
from ..views import DEPARTURES
from .helpers import D, StoreTestCase

STOCK_ISSUE = {'tr': 'Çıkış', 'nb': 'Uttak', 'en': 'Issue'}
JOURNAL_ISSUE = {'tr': 'Sayı', 'nb': 'Hefte', 'en': 'Issue'}


class IssueWordTests(SimpleTestCase):
    def test_a_stock_issue_is_not_a_journal_issue(self):
        for language in ('en', 'tr', 'nb'):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(str(OperationKind.ISSUE.label), STOCK_ISSUE[language])
                self.assertEqual(str(DEPARTURES['issue'][1]), STOCK_ISSUE[language])
                self.assertEqual(str(Document._meta.get_field('issue').verbose_name), JOURNAL_ISSUE[language])


class WordTests(StoreTestCase):
    def test_a_turkish_category_in_a_refusal_has_no_stray_dot(self):
        """Python lowers the capital İ of "İlaçlar ve aşılar" to an i with a combining dot above it."""
        medicine = Medicine.objects.create(name='MedX', kind='antibacterial', administration='bath', active_substance='x')
        rows = [(medicine, '', None, self.store, D(5), None, '')]
        with translation.override('tr'):
            wrong_supplier = self.refused(services.receive, self.user, supplier=self.mill, day=self.day(1), units={medicine: 'kg'},
                                          lines=[(medicine, 'M1', self.day(-60), *rows[0][3:])])
            no_number = self.refused(services.receive, self.user, supplier=self.vet, day=self.day(1), lines=rows,
                                     units={medicine: 'kg'})
        for said in (wrong_supplier['supplier'][0], no_number['lines'][0]):
            self.assertIn('ilaçlar ve aşılar', said)

    def test_a_price_is_said_per_the_unit_it_is_for(self):
        self.receive('1000', cost='12.5', currency='NOK')
        with translation.override('en'):
            said = render_to_string('inventory/_line.html', {'line': InventoryLine.objects.get()})
        self.assertIn('12.50 NOK per kg', said)
