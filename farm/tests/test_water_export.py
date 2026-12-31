"""The history of Water chemistry as a file (farm/water/export.py; the owner's suggestions, D7): what the page's filters choose, as it
was measured, each value's unit and the time's offset in it."""
import csv
import io
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from farm.models import Site
from farm.water import services

from .helpers import point_of, role
from .test_water import WaterTestCase


class HistoryFileTests(WaterTestCase):
    url = reverse('farm:water')

    def rows(self, **query):
        response = self.client.get(self.url, {'view': 'history', 'format': 'csv', **query})
        self.assertEqual(response.headers['Content-Type'], 'text/csv; charset=utf-8')
        return list(csv.DictReader(io.StringIO(response.content.decode())))

    def test_a_row_a_sample_with_its_units_its_times_and_who(self):
        Site.objects.filter(pk=self.bergen.pk).update(timezone='Europe/Oslo')
        sample = services.record(self.user, point=point_of(self.t1), measured_at=self.ago(hours=1), source='lab',
                                 values={'temperature_c': D('8'), 'salinity_ppt': D('34'), 'ph': D('8.00'), 'phosphate_p_mg_l': D('0.30')},
                                 ph_scale='total', phosphate_unit='po4', notes='=1+1')
        [row] = self.rows()
        self.assertEqual((row['sample'], row['site'], row['place'], row['place_code'], row['point'], row['point_kind'], row['source']),
                         (str(sample.pk), 'Bergen', 'unit', 'T-01', 'Middle', 'middle', 'lab'))
        self.assertEqual((row['temperature_c'], row['salinity_ppt'], row['oxygen_mg_l']), ('8.0', '34.0', ''))
        self.assertEqual((row['ph'], row['ph_scale'], row['ph_as_measured']), (str(sample.ph), 'total', '8.00'))
        self.assertEqual((row['phosphate_p_mg_l'], row['phosphate_unit'], row['phosphate_as_measured']),
                         (str(sample.phosphate_p_mg_l), 'po4', '0.30'))
        self.assertEqual(row['measured_at_utc'], self.ago(hours=1).strftime('%Y-%m-%dT%H:%M:%SZ'))
        self.assertRegex(row['measured_at'], r'\+0[12]:00$')                      # the site's own clock
        self.assertEqual((row['notes'], row['recorded_by'], row['voided_by']), ("'=1+1", 'ali', ''))        # no formula

    def test_the_filters_of_the_page_choose_and_a_voided_one_says_why(self):
        self.limit('oxygen_mg_l', critical_low='6')
        self.stock()
        low, other = self.sample(self.t1, oxygen_mg_l='4', temperature_c='8'), self.sample(self.t2, ph='7')
        old = self.sample(self.t1, hours=24 * 20, ph='7')
        new = services.record(self.user, point=self.mid2, measured_at=other.measured_at, source='manual', values={'ph': D('7.1')},
                              replaces=other.pk, void_reason='Typed wrong')
        self.assertEqual({row['sample'] for row in self.rows()}, {str(each.pk) for each in (low, other, old, new)})
        self.assertEqual({row['sample'] for row in self.rows(unit=self.t1.pk)}, {str(low.pk), str(old.pk)})
        self.assertEqual({row['sample'] for row in self.rows(alerts='1')}, {str(low.pk)})
        since = (self.now - timedelta(days=5)).date().isoformat()
        self.assertEqual({row['sample'] for row in self.rows(unit=self.t1.pk, **{'from': since})}, {str(low.pk)})
        rows = {row['sample']: row for row in self.rows(unit=self.t2.pk)}
        self.assertEqual((rows[str(other.pk)]['void_reason'], rows[str(other.pk)]['voided_by']), ('Typed wrong', 'ali'))
        self.assertEqual(rows[str(new.pk)]['replaces'], str(other.pk))

    def test_the_page_offers_both_files_of_what_it_shows(self):
        self.sample(ph='7')
        for look in ('classic', 'next'):
            page = self.client.get(self.url, {'unit': str(self.t1.pk), 'ui': look})
            for form in ('csv', 'excel'):
                address = page.context['files'][form]
                self.assertIn(escape(address), page.content.decode().replace('\\u0026', '&amp;'))
                self.assertIn('water-samples-', self.client.get(address).headers['Content-Disposition'])
        self.assertNotContains(self.client.get(self.url, {'unit': str(self.t2.pk)}), 'Download the samples')         # none to download

    def test_it_reads_as_much_for_many_samples_as_for_one_and_only_for_who_may_see_the_water(self):
        self.sample(ph='7')
        self.rows()
        with CaptureQueriesContext(connection) as one:
            self.rows()
        for hours in range(2, 8):
            self.sample(self.t2 if hours % 2 else self.ras, hours=hours, ph='7')
        with CaptureQueriesContext(connection) as many:
            self.assertEqual(len(self.rows()), 7)
        self.assertEqual(len(many), len(one))
        someone = get_user_model().objects.create_user('kari', password='x')
        someone.groups.add(role('No water', 'view_tank'))
        self.client.force_login(someone)
        self.assertEqual(self.client.get(self.url, {'view': 'history', 'format': 'csv'}).status_code, 403)
