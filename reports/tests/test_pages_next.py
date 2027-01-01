"""Regulatory reports' pages brought into the new look by COVERAGE.md branch 2, on THE test world (world(), the clock at
MOMENT, both sites set up for reports from a month back so reports and the annual duties are owed): Close without filing
and Record as done as dialogs drawn by the record-form island (reports/dialogs.py), and Duties outside this system as
plates; each says everything its classic page says (core.pagesays) in English, Norwegian and Turkish and opens no classic
dialog. A refused close or record says why on its field (422) and saves nothing; a sent one saves."""
import re
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock, LookPages
from farm.models import Site

from .. import due
from ..models import DueClosure, OutsideDutyDone

LANGUAGES = ('en', 'nb', 'tr')


def field_of(html, name):
    """The field `name` of the record-form island's props in a page."""
    return next(field for tab in props_of(html, 'record-form')['form']['tabs'] for fieldset in tab['fieldsets']
                for field in fieldset['fields'] if field['name'] == name)


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class ReportPagesNextTests(DialogPages, LookPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        Site.objects.update(production_form='matfisk', reports_from=MOMENT.date() - timedelta(days=30))

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)

    def owed(self):
        """A report owed in a period (its Close without filing) and its address."""
        row = next(row for row in due.due().rows if row.period)
        return row, f"{reverse('reports:due_close')}?{urlencode(row.start_query)}"

    def owe_duties(self):
        """Both sites report from the start of the year: a duty is owed from the reports-from date on (D3), and the year's
        duties were due on 1 October."""
        Site.objects.update(reports_from=MOMENT.date().replace(month=1, day=1))

    def duty(self):
        """An annual duty a site owes and nobody recorded yet (its Record as done) and its address."""
        self.owe_duties()
        line = next(line for line in due.due().duties if line.done is None)
        return line, f"{reverse('reports:duty_done')}?{urlencode({'duty': line.duty.code, 'site': line.site.pk, 'year': line.year})}"

    def test_close_without_filing_says_everything_the_classic_dialog_says(self):
        _row, _address = self.owed()
        # the test client's GET takes the query as data (an address's own query would be dropped)
        props = self.assert_dialog_says_all('report-close', reverse('reports:due_close'), dict(_row.start_query))
        self.assertEqual((props['submit'], props['cancel']['label'], props['danger']), ('Close without filing', 'Cancel', True))
        self.assertEqual(props['cancel']['href'], f"{reverse('reports:report_list')}?kind={_row.kind}")

    def test_a_refused_close_says_why_and_a_close_saves(self):
        row, address = self.owed()
        refused = self.client.post(f'{address}&ui=next', {'reason': ''})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(field_of(refused.content.decode(), 'reason')['errors'])
        self.assertFalse(DueClosure.objects.exists())
        sent = self.client.post(f'{address}&ui=next', {'reason': 'Test: filed elsewhere'})
        self.assertEqual(sent.status_code, 302)
        closure = DueClosure.objects.get()
        self.assertEqual((closure.kind, closure.reason), (row.kind, 'Test: filed elsewhere'))

    def test_record_as_done_says_everything_the_classic_dialog_says(self):
        line, _address = self.duty()
        props = self.assert_dialog_says_all('duty-done', reverse('reports:duty_done'), {
            'duty': line.duty.code, 'site': str(line.site.pk), 'year': str(line.year)})
        self.assertEqual((props['submit'], props['danger']), ('Record as done', False))

    def test_a_refused_record_says_why_and_a_record_saves(self):
        line, address = self.duty()
        refused = self.client.post(f'{address}&ui=next', {'done_on': '', 'reference': ''})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(field_of(refused.content.decode(), 'done_on')['errors'])
        self.assertFalse(OutsideDutyDone.objects.exists())
        sent = self.client.post(f'{address}&ui=next', {'done_on': MOMENT.date().isoformat(), 'reference': 'TEST-9'})
        self.assertEqual(sent.status_code, 302)
        record = OutsideDutyDone.objects.get()
        self.assertEqual((record.duty, record.site, record.year, record.reference), (line.duty.code, line.site, line.year,
                                                                                    'TEST-9'))

    def test_the_duties_outside_this_system_are_plates_saying_everything_in_three_languages(self):
        self.owe_duties()
        self.assertTrue(due.due().duties, 'the test world owes an annual duty')
        for language in LANGUAGES:
            with self.subTest(language=language):
                main = self.assert_page_says_all(reverse('reports:outside_duties'), language=language,
                                                 keep=f'reports-outside-duties-{language}')
                self.assertEqual(main.count('class="ui-plate"'), 2)
                self.assertEqual(main.count('role="region"'), 2)
                # each site's annual duties a card under 640 px, every cell under its column's name (review L5): its
                # Record as done in sight on a phone, never past a sideways scroll
                annual = main[main.index('<table'):main.index('</table>')]
                self.assertIn('data-cards', annual)
                self.assertEqual(len(re.findall(r'<td data-label="', annual)), 6 * len(due.due().duties))
                # and every duty's row of All the duties, six columns too (review 2, L5)
                every = main[main.rindex('<table'):main.rindex('</table>')]
                self.assertIn('data-cards', every)
                from ..duties import DUTIES
                self.assertEqual(len(re.findall(r'<td data-label="', every)), 6 * len(DUTIES))

    def test_a_duty_recorded_as_done_offers_undo_in_the_new_look(self):
        line, address = self.duty()
        self.client.post(address, {'done_on': MOMENT.date().isoformat(), 'reference': ''})
        page = self.client.get(reverse('reports:outside_duties'), {'ui': 'next'}).content.decode()
        plate = page[page.index('class="ui-plate"'):page.index('</section>', page.index('class="ui-plate"'))]
        self.assertIn(reverse('reports:duty_undo', args=[OutsideDutyDone.objects.get().pk]), plate)
        self.assertNotIn(f'duty={line.duty.code}&amp;site={line.site.pk}&amp;year={line.year}', page)
