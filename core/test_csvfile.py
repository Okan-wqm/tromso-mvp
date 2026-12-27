"""The cells of the files a page gives as comma-separated text (core/csvfile.py)."""
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import translation

from . import csvfile


class GuardedTests(SimpleTestCase):
    def test_what_a_spreadsheet_would_run_is_marked_and_a_plain_number_is_not(self):
        for text in ('-120.0', '-3', '0', '12.500', '987654321', 'M-01', '', 'a=1'):
            self.assertEqual(csvfile.guarded(text), text)
        for text in ('=1+0', '=HYPERLINK("http://x")', '+47 98989898', '+47', '-1+1', '-', '- dead fish', '@x', '\t=1', '-1.', '-1\n',
                     '-1,5', '-１'):
            self.assertEqual(csvfile.guarded(text), f"'{text}")
        for value in (None, True, 5, -5, Decimal('-1.5')):
            self.assertIs(csvfile.guarded(value), value)


class ForExcelTests(SimpleTestCase):
    """HRP-15 and HRP-C4: a program's file opened in a Norwegian or Turkish spreadsheet stood in one column, or had 12.5 as a
    day in May and 2.125 as 2125; its æ, ø, ı came out broken."""
    ROWS = [('name', 'figure', 'day'), ('Ålesund', '-120.0', '2026-10-28'), ('=1+0', Decimal('2.125'), 12.5)]

    def test_a_norwegian_and_a_turkish_spreadsheet(self):
        for language in ('nb', 'tr'):
            with translation.override(language):
                self.assertEqual(csvfile.for_excel(self.ROWS), '\ufeffname;figure;day\r\nÅlesund;-120,0;2026-10-28\r\n'
                                                               "'=1+0;2,125;12,5\r\n")

    def test_an_english_one(self):
        with translation.override('en'):
            self.assertEqual(csvfile.for_excel(self.ROWS), '\ufeffname,figure,day\r\nÅlesund,-120.0,2026-10-28\r\n'
                                                           "'=1+0,2.125,12.5\r\n")

    def test_a_name_stays_what_it_is(self):
        """A unit called 1.10 is no day in October, and 007 is not 7: marked as text, the way a formula is."""
        names = [csvfile.Name(text) for text in ('987654321', 'M-01', '0', '1.10', '007', '+47 98989898', '-3')]
        with translation.override('nb'):
            self.assertEqual(csvfile.for_excel([names]),
                             "\ufeff987654321;M-01;0;'1.10;'007;'+47 98989898;'-3\r\n")

    def test_the_program_file_is_the_same_in_every_language(self):
        files = set()
        for language in ('en', 'nb', 'tr'):
            with translation.override(language):
                answer = csvfile.answer([('a', 'b'), ('=1', '-2.5')], 'plan-T-01')
                files.add((answer.content, answer['Content-Type'], answer['Content-Disposition']))
        self.assertEqual(files, {(b"a,b\r\n'=1,-2.5\r\n", 'text/csv; charset=utf-8', 'attachment; filename="plan-T-01.csv"')})
        self.assertEqual(csvfile.answer([('a',)], 'plan', excel=True)['Content-Disposition'],
                         'attachment; filename="plan-excel.csv"')
