"""A count correction in the monthly biomass report to Fiskeridirektoratet (REVIEW-06-08 M3): its lines go to the loss
cause "counting error" (reports/compute/biomass.py, ADJUSTMENT_CAUSE), never to the dead fish or the escapes, in both
directions: fish found missing are a counting error of so many fish and kilos, fish found above the book one of minus
so many. A count correction starts no escape notice (reports/due.py reads the escape records; it has none).

M-01 on the sea site: 1,000 salmon of 500 g stocked on 1 October; on 10 October a recount finds 20 fewer, on 15 October
another finds 5 more."""
import csv
import io
from decimal import Decimal

from django.urls import reverse

from farm.models import Batch
from farm.stock import services

from .. import compute, exports
from ..models import Report
from .helpers import OCTOBER, ReportTestCase, day


class CountCorrectionInTheBiomassReportTests(ReportTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.m1, 1000, '500', day(10, 1))
        Batch.all_objects.update(year_class=2026)

    def correct(self, delta, on):
        return services.record_count_correction(self.user, unit=self.m1, batch=self.batch, day=on, count_delta=delta,
                                                reason='Counted at the vaccination')

    def row(self):
        result = compute.compute(self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea))
        self.assertEqual(result.problems, [])
        row, = result.content['units'].values()
        return row

    def test_fewer_fish_found_are_a_counting_error(self):
        self.correct(-20, day(10, 10))
        row = self.row()
        self.assertEqual(row['losses'], [{'species': 'SAL', 'cause': 'counting_error', 'fish': 20, 'kg': '10.0'}])
        self.assertEqual([item['fish'] for item in row['stock']], [980])
        self.assertReportsAddUp()

    def test_more_fish_found_are_a_counting_error_of_minus_so_many(self):
        self.correct(5, day(10, 15))
        row = self.row()
        self.assertEqual(row['losses'], [{'species': 'SAL', 'cause': 'counting_error', 'fish': -5, 'kg': '-2.5'}])
        self.assertEqual([item['fish'] for item in row['stock']], [1005])
        self.assertReportsAddUp()

    def test_the_file_keeps_them_as_numbers(self):
        """HRP-13: minus two and a half kilos was `'-2.5`, text to whoever reads the file."""
        self.correct(5, day(10, 15))
        report = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        rows = csv.reader(io.StringIO(exports.csv_text(report, compute.compute(report).content)))
        self.assertEqual([value for _section, field, value in rows if '.losses[0].' in field], ['SAL', 'counting_error', '-5', '-2.5'])

    def test_the_file_for_a_spreadsheet_of_the_readers_language(self):
        """HRP-15 and HRP-C4: beside the program's file, which no reader's language changes."""
        self.correct(5, day(10, 15))
        report = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        self.assertContains(self.client.get(reverse('reports:report_detail', args=[report.pk])), 'export.excel')
        address = reverse('reports:report_export', args=[report.pk, 'excel'])
        program = {self.client.get(reverse('reports:report_export', args=[report.pk, 'csv']),
                                   headers={'accept-language': language}).content for language in ('en', 'nb', 'tr')}
        self.assertEqual(len(program), 1)
        for language in ('nb', 'tr'):
            response = self.client.get(address, headers={'accept-language': language})
            self.assertTrue(response['Content-Disposition'].endswith('-not-filed-excel.csv"'))
            self.assertTrue(response.content.startswith(b'\xef\xbb\xbfsection;field;value'))
            rows = {field: value for _section, field, value in
                    csv.reader(io.StringIO(response.content.decode('utf-8-sig')), delimiter=';')}
            self.assertEqual([value for field, value in rows.items() if field.endswith('.losses[0].kg')], ['-2,5'])
            self.assertEqual(rows['lokalitetsnummer'], str(self.sea.lokalitetsnummer))
            self.assertEqual(rows['telefonnummer'], "'+47 98989898")

    def test_both_directions_in_one_month_and_no_dead_fish_or_escape(self):
        self.correct(-20, day(10, 10))
        self.correct(5, day(10, 15))
        row = self.row()
        self.assertEqual(row['losses'], [{'species': 'SAL', 'cause': 'counting_error', 'fish': 20, 'kg': '10.0'},
                                         {'species': 'SAL', 'cause': 'counting_error', 'fish': -5, 'kg': '-2.5'}])
        self.assertFalse([loss for loss in row['losses'] if loss['cause'] in ('dead', 'escape')])
        self.assertEqual([item['fish'] for item in row['stock']], [985])
        self.assertEqual(Decimal(row['stock'][0]['biomass_kg']), Decimal('492.5'))
