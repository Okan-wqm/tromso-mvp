"""Operations › Production units › Stock records (farm/stock/records.py; the cross check's XCK-1): the drawer lists a unit's
last 20 operations, so an older one was on no page; it could be neither read nor voided though its day may be corrected for
31. The page lists every one, with the drawer's words and links, filters and a file; both looks say the same."""
import csv
import io
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import csvfile
from core.island_props import props_of
from core.pagesays import unsaid
from core.test_world import MOMENT, harvest_ops_world, health_ops_world, world
from core.testing import FrozenClock

from ..models import StockOperation
from ..stock import records, services, views
from .helpers import correction_window, make_facility, role
from .test_stock import StockTestCase

MODAL = {'X-Modal': '1'}


class StockRecordsTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=2000, weight='100', days_ago=30, origin='purchased', supplier=self.supplier,
                                supplier_batch_ref='2026-117', strain='Mowi', provenance='farmed')
        self.url = reverse('farm:stock_records')

    def rows(self, **query):
        page = self.client.get(self.url, {'ui': 'classic', **query})
        self.assertEqual(page.status_code, 200)
        return page.context['rows']

    def kinds(self, **query):
        return [row['operation'].kind_label() for row in self.rows(**query)]

    def test_a_record_older_than_the_drawers_last_is_found_voided_and_entered_again(self):
        deaths = [self.mortality(self.batch, 1, days_ago=25 - n) for n in range(views.HISTORY + 2)]
        oldest = deaths[0]
        drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': 'classic'})
        self.assertNotIn(oldest.pk, {item['operation'].pk for item in drawer.context['history']})
        self.assertContains(drawer, drawer.context['records_url'].replace('&', '&amp;'))

        listed = {row['operation'].pk: row for row in self.rows(unit=str(self.t1.pk))}
        self.assertEqual(set(listed), {*(each.pk for each in deaths), StockOperation.objects.get(kind='input').pk})
        answer = self.client.post(listed[oldest.pk]['void_url'], {'reason': 'typed twice'}, headers=MODAL)
        self.assertEqual(answer.status_code, 204)
        self.assertIn(self.url, str(answer.headers))                      # back to the list, its filters kept
        oldest.refresh_from_db()
        self.assertTrue(oldest.is_deleted)

        self.assertNotIn(oldest.pk, {row['operation'].pk for row in self.rows()})
        [voided] = [row for row in self.rows(voided='1') if row['operation'].pk == oldest.pk]
        self.assertEqual((voided['void_url'], voided['voided_by']), ('', 'voided by ali: typed twice'))
        self.assertIn(f'replaces={oldest.pk}', voided['again_url'])
        self.assertEqual(self.client.get(voided['again_url'], headers=MODAL).status_code, 200)

    def test_a_record_no_longer_correctable_is_read_and_offers_no_link(self):
        [stocked] = self.rows()
        self.assertTrue(stocked['void_url'])
        with correction_window(7):
            [stocked] = self.rows()
        self.assertEqual((stocked['void_url'], stocked['again_url']), ('', ''))

    def test_the_filters_and_the_kinds_as_they_are_named(self):
        services.record_escape(self.user, unit=self.t1, batch=self.batch, day=self.day(5), count=6, cause='A hole')
        services.record_count_correction(self.user, unit=self.t1, batch=self.batch, day=self.day(4), count_delta=-5,
                                         reason='counted again')
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(3), legs=[(self.t2, 300)],
                                 reason='density')
        other = self.stock(unit=self.t2, count=50, weight='100', days_ago=2)
        self.assertEqual(self.kinds(), ['Stocking', 'Transfer', 'Count correction', 'Escape', 'Stocking'])
        self.assertEqual(self.kinds(kind='escape'), ['Escape'])
        self.assertEqual(self.kinds(kind='adjustment'), ['Count correction'])
        self.assertEqual(self.kinds(kind='opening'), [])
        self.assertEqual(self.kinds(unit=str(self.t2.pk)), ['Stocking', 'Transfer'])
        self.assertEqual(self.kinds(batch=str(other.pk)), ['Stocking'])
        self.assertEqual(len(self.kinds(supplier=str(self.supplier.pk))), 4)
        self.assertEqual(len(self.kinds(strain='Mowi', kind='input')), 1)
        self.assertEqual(self.kinds(**{'from': self.day(4).isoformat(), 'to': self.day(3).isoformat()}),
                         ['Transfer', 'Count correction'])
        self.assertEqual(len(self.kinds(unit='gone', strain='gone', kind='gone')), 5)      # a stale link shows everything
        self.assertEqual(self.rows()[-1]['batches'][0][1], 'Smolt AS · 2026-117 · Mowi')

    def test_a_record_of_several_lines_says_each_and_makes_up_no_average(self):
        services.record_grading(self.user, source=self.t1, batch=self.batch, day=self.day(3),
                                outputs=[(self.t2, 500, Decimal(160), 'Large')], remainder_avg_weight_g=Decimal(80))
        row = self.rows()[0]
        self.assertEqual((row['fish'], row['average']), (-500, None))
        code = self.batch.code
        self.assertEqual(row['more'][:1], [f'T-01 · {code}: −500 fish · 160 g · Large · Grading'])
        self.assertIn(f'T-01 · {code}: average 80.0 g', row['more'])
        self.assertIn(f'T-02 · {code}: +500 fish', ' '.join(row['more']))

    def test_every_line_is_in_the_file_and_no_note_runs_as_a_formula(self):
        self.mortality(self.batch, 3, days_ago=4, notes='=HYPERLINK("x")', measured_weight_kg=Decimal('0.25'))
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(3), legs=[(self.t2, 300)],
                                 reason='density')
        answer = self.client.get(self.url, {'format': 'csv'})
        self.assertIn('stock-records.csv', answer.headers['Content-Disposition'])
        header, *lines = csv.reader(io.StringIO(answer.getvalue().decode()))
        self.assertEqual(tuple(header), records.COLUMNS)
        said = [dict(zip(header, line)) for line in lines]
        self.assertEqual([(line['unit'], line['line'], line['fish']) for line in said],
                         [('T-01', 'transfer_out', '-300'), ('T-02', 'transfer_in', '300'), ('T-01', 'mortality', '-3'),
                          ('T-01', 'input', '2000')])
        self.assertEqual((said[2]['notes'][0], Decimal(said[2]['weighed_kg'])), ("'", Decimal('0.25')))
        self.assertEqual((said[3]['supplier'], said[3]['supplier_batch_number'], said[3]['strain']),
                         ('Smolt AS', '2026-117', 'Mowi'))
        self.assertEqual(len(self.client.get(self.url, {'format': 'csv', 'kind': 'mortality'}).getvalue().splitlines()), 2)
        self.assertTrue(self.client.get(self.url, {'format': 'excel'}).getvalue().startswith('\ufeff'.encode()))

    def test_the_file_is_one_reading_sent_in_parts(self):
        """The ten-year speed work: a farm of 290,000 lines never got its file (over 180 s of building objects): one statement,
        sent as it is read, whatever the lines; the days asked, the voided ones and their order as the page has them."""
        for days_ago in range(12, 4, -1):
            self.mortality(self.batch, 1, days_ago=days_ago)
        services.void(self.user, StockOperation.objects.filter(date=self.day(7)).get(), 'typed twice')

        def lines(**query):
            with CaptureQueriesContext(connection) as asked, mock.patch.object(csvfile, 'PART', 3):
                answer = self.client.get(self.url, {'format': 'csv', **query})
                self.assertTrue(answer.streaming)
                parts = [part.decode() for part in answer.streaming_content]
            header, *found = csv.reader(io.StringIO(''.join(parts)))
            reads = [query for query in asked if 'FROM "stock_movements"' in query['sql'] and 'batch__code' in query['sql']]
            return [dict(zip(header, line)) for line in found], len(parts), len(reads)
        listed, parts, reads = lines()
        self.assertEqual([line['date'] for line in listed],
                         [self.day(ago).isoformat() for ago in (5, 6, 8, 9, 10, 11, 12, 30)])
        self.assertEqual((parts, reads), (4, 1))
        voided, _parts, _reads = lines(voided='1')
        self.assertEqual([(line['date'], line['voided_by'], line['void_reason']) for line in voided if line['voided_by']],
                         [(self.day(7).isoformat(), 'ali', 'typed twice')])
        some, _parts, _reads = lines(voided='1', **{'from': self.day(9).isoformat(), 'to': self.day(6).isoformat()})
        self.assertEqual([line['date'] for line in some], [self.day(ago).isoformat() for ago in (6, 7, 8, 9)])

    def test_who_may_read_it_and_who_may_change_it(self):
        facility = make_facility()
        services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=100,
                                measured_weight_kg=Decimal(11), facility=facility)
        reader = get_user_model().objects.create_user('leser', 'leser@example.com', 'x')
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.url, {'format': 'csv'}).status_code, 403)
        reader.groups.add(role('Reader', 'view_stockoperation'))
        rows = self.rows()
        self.assertEqual({(row['void_url'], row['again_url']) for row in rows}, {('', '')})
        self.assertIn(f'To {facility}', rows[0]['more'])

    def test_a_longer_page_asks_the_database_no_more(self):
        def asked():
            with CaptureQueriesContext(connection) as queries:
                self.rows(voided='1')
            return len(queries)
        for n in range(2):
            self.mortality(self.batch, 1, days_ago=20 - n)
        asked()
        few = asked()
        for n in range(8):
            self.mortality(self.batch, 1, days_ago=15 - n)
        self.assertEqual(asked(), few)


@override_settings(ISLANDS_MANIFEST=str(Path(__file__).resolve().parents[2] / 'core' / 'testdata'
                                        / 'islands-prodrest-manifest.json'))
class StockRecordsNextTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        health_ops_world(cls.admin)
        harvest_ops_world(cls.admin)

    def test_the_new_look_says_everything_the_classic_page_says_in_three_languages(self):
        from core.language import save_account_language
        self.client.force_login(self.admin)
        url = reverse('farm:stock_records')
        for language in ('en', 'nb', 'tr'):
            save_account_language(self.admin, language)
            self.client.cookies['django_language'] = language
            for query in ({}, {'voided': '1'}, {'from': '2040-01-01'}):
                with self.subTest(language=language, query=query):
                    old = self.client.get(url, {**query, 'ui': 'classic'}).content.decode().replace('ui=classic', 'ui=next')
                    new = self.client.get(url, {**query, 'ui': 'next'}).content.decode()
                    old = old.replace('ui%3Dclassic', 'ui%3Dnext')
                    self.assertEqual(unsaid(old, [props_of(new, 'list-page')], new_html=new), [])
