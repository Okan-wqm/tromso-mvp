"""What a page reads from its address follows one rule (F-006, F-176, F-120): a value that is not well formed, or lies
outside what the page can show, is taken as not given (None). Days are core.dates' (read_day, cross review F8); this
module holds the numbers and the years, on the same calendar."""
import re
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Count
from django.test import SimpleTestCase, TestCase

from . import dates, query


class ParserTests(SimpleTestCase):
    def test_days_are_read_in_one_place(self):
        self.assertFalse(hasattr(query, 'day'))

    def test_a_number_is_ascii_digits_within_its_bounds(self):
        self.assertEqual(query.number('42'), 42)
        self.assertEqual(query.number('7', least=1, most=10), 7)
        for value in ('²', '٣', '-1', '1e3', ' 4', '', None, '99999999999999999999'):
            self.assertIsNone(query.number(value), value)
        self.assertIsNone(query.number('11', most=10))
        self.assertIsNone(query.number('0', least=1))

    def test_a_year_lies_in_the_calendar_the_dates_read(self):
        self.assertEqual(query.year('2026'), 2026)
        self.assertEqual((query.year(str(dates.FIRST.year)), query.year(str(dates.LAST.year))),
                         (dates.FIRST.year, dates.LAST.year))
        for value in ('²', '0', str(dates.FIRST.year - 1), str(dates.LAST.year + 1), '99999', '-2026', ''):
            self.assertIsNone(query.year(value), value)


class PageTests(TestCase):
    """A list is cut in one way, `query.paged`: each row on one page and no other, also among rows that tie."""

    @classmethod
    def setUpTestData(cls):
        cls.names = [f'tied-{number}' for number in range(7)]
        User.objects.bulk_create([User(username=name, last_name='One name') for name in cls.names])
        cls.rows = User.objects.filter(last_name='One name')

    def test_rows_that_tie_are_each_on_one_page(self):
        for rows in (self.rows.order_by('last_name'), self.rows, self.rows.order_by('last_name').values_list('pk', flat=True)):
            pages = [query.paged(rows, 3, str(number)) for number in (1, 2, 3)]
            self.assertEqual(pages[0].object_list.query.order_by[-1], 'pk')
            found = [getattr(row, 'pk', row) for page in pages for row in page]
            self.assertEqual(sorted(found), sorted(self.rows.values_list('pk', flat=True)))

    def test_an_order_given_is_kept_and_counted_rows_stay_as_they_are(self):
        self.assertEqual([user.username for user in query.paged(self.rows.order_by('-username'), 3, 1)],
                         [*reversed(self.names)][:3])
        counted = self.rows.values('last_name').annotate(people=Count('pk')).order_by('last_name')
        self.assertEqual(list(query.paged(counted, 3, 1)), [{'last_name': 'One name', 'people': 7}])
        self.assertEqual(list(query.paged([3, 1, 2], 2, 'nonsense')), [3, 1])

    def test_values_told_apart_stay_apart(self):
        """The key put beside them told every row apart again: a page said one value twice and the last one stood on none."""
        User.objects.create_user('alone', last_name='Another name')
        apart = User.objects.exclude(last_name='').order_by('last_name').values_list('last_name', flat=True).distinct()
        self.assertEqual([list(query.paged(apart, 1, number)) for number in (1, 2)], [['Another name'], ['One name']])

    def test_no_list_is_cut_another_way(self):
        """`Paginator` is named in core/query.py, and in the activity log's page, which counts its entries only so far."""
        root = Path(settings.BASE_DIR)
        own = [Path(config.path) for config in apps.get_app_configs() if Path(config.path).is_relative_to(root)]
        found = {str(path.relative_to(root)) for app in own for path in app.rglob('*.py')
                 if 'tests' not in str(path.relative_to(root)) and re.search(r'\bPaginator\b', path.read_text())}
        self.assertEqual(found, {'core/query.py', 'core/views.py'})
