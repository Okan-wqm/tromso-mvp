"""The cells of the files a page gives as comma-separated text (core/csvfile.py)."""
from decimal import Decimal

from django.test import SimpleTestCase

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
