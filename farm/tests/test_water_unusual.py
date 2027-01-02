"""A water value far from the last one taken at its point (farm/water/unusual.py; the owner's suggestions, A2: 8.0 typed as 28.0): asked
about before it is saved, never refused, by the farm's own limit per parameter; the tick answers the very questions shown."""
import re
import uuid
from datetime import timedelta
from decimal import Decimal as D
from html import unescape

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import audit
from core.island_props import props_of
from core.models import AuditLog
from core.pagesays import strings
from farm.models import WaterFreshness, WaterMeasurement
from farm.water import due, freshness, parameters, services, unusual

from .helpers import ReadAnew
from .test_water import WaterTestCase

SLIP = 'Temp. (°C) 28.0 at T-01 › Middle: the last one, of'


def box(response):
    """The value of the box that says the values are right; '' when none is shown."""
    page = response.content.decode()
    if 'data-island="record-form"' in page:
        form = props_of(page, 'record-form')
        fields = [*(field for tab in form['form']['tabs'] for group in tab['fieldsets'] for field in group['fields']), *form.get('last', ())]
        return next((field['widget']['value'] for field in fields if field['name'] == 'unusual_ack'), '')
    found = re.search(r'name="unusual_ack"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*name="unusual_ack"', page)
    return found and (found[1] or found[2]) or ''


class FarValueTests(ReadAnew, WaterTestCase):
    url = reverse('farm:water_record')

    def setUp(self):
        super().setUp()
        self.sample(self.t1, hours=20, temperature_c=8, ph='7.1')

    def limit(self, **changes):
        for code, change in changes.items():
            WaterFreshness.objects.filter(parameter=code).update(ask_change=change)
        freshness.forget()

    def asked(self, point=None, hours=1, **values):
        return [say() for say in unusual.questions([(self.point(point or self.t1), {code: D(str(value)) for code, value in values.items()})],
                                                   self.ago(hours=hours))]

    def data(self, **values):
        local = timezone.localtime(self.ago(hours=1)).strftime('%Y-%m-%dT%H:%M')
        return {'token': str(uuid.uuid4()), 'point': str(self.mid1.pk), 'measured_at': local, 'source': 'manual', 'notes': '',
                **{code: '' for code in parameters.COLUMNS}, **values}

    def test_a_value_far_from_the_last_is_asked_and_an_ordinary_one_is_not(self):
        self.assertEqual([text[:len(SLIP)] for text in self.asked(temperature_c=28)], [SLIP])
        self.assertIn('was 8.0. A change of more than 5 is asked about', self.asked(temperature_c=28)[0])
        self.assertEqual(self.asked(temperature_c=13, ph=8), [])                    # at the limit is not past it
        self.assertEqual(len(self.asked(temperature_c='2.9', ph='5.9')), 2)
        self.assertEqual(self.asked(self.t2, temperature_c=28), [])                 # another point has no last value

    def test_the_limit_is_the_farms_per_parameter(self):
        self.limit(temperature_c=None, ph=D('0.2'))
        self.assertEqual([text[:2] for text in self.asked(temperature_c=28, ph='7.4')], ['pH'])

    def test_a_last_value_older_than_the_pages_read_back_is_not_used(self):
        self.assertEqual(self.asked(hours=-24 * 29, temperature_c=28)[0][:len(SLIP)], SLIP)
        self.assertEqual(self.asked(hours=-24 * 30, temperature_c=28), [])

    def test_one_statement_a_parameter_however_many_the_points(self):
        rows = [(self.mid1, {'temperature_c': D(9), 'ph': D(7)}), (self.mid2, {'temperature_c': D(9)}), (self.loop, {'ph': D(7)})]
        unusual.questions(rows[:1], self.now)
        with CaptureQueriesContext(connection) as log:
            unusual.questions(rows, self.now)
        self.assertEqual(len(log), 2)

    def test_the_dialog_asks_and_the_tick_saves_it_and_the_log_keeps_what_was_asked(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                before = WaterMeasurement.objects.count()
                data = self.data(temperature_c='28.0')
                response = self.client.post(f'{self.url}?ui={look}', data)
                self.assertEqual((response.status_code, WaterMeasurement.objects.count()), (422, before))
                page = response.content.decode()
                self.assertIn(SLIP, unescape(page) if look == 'classic' else ' '.join(strings(props_of(page, 'record-form'))))
                changed = self.client.post(self.url, {**data, 'temperature_c': '29.0', 'unusual_ack': box(response)})
                self.assertEqual(changed.status_code, 422)                              # the tick was for 28.0
                saved = self.client.post(self.url, {**data, 'unusual_ack': box(response)})
                self.assertEqual((saved.status_code, WaterMeasurement.objects.count()), (302, before + 1))
                sample = WaterMeasurement.objects.order_by('-created_at').first()
                entry = AuditLog.objects.get(entity_type='water sample', entity_id=str(sample.pk))
                self.assertEqual(entry.severity, 'critical')
                self.assertIn(SLIP, audit.said(entry.changes['Unusual figures confirmed'][1]))
                services.void(self.user, sample, 'the next look')

    def test_a_round_asks_of_all_its_rows_at_once_and_each_entry_keeps_its_own(self):
        self.sample(self.t2, hours=20, temperature_c=9)
        url = f"{reverse('farm:water_round')}?site={self.bergen.pk}&columns=temperature_c&columns=ph"
        form = self.client.get(url).context
        data = {'token': str(uuid.uuid4()), 'source': 'manual',
                'measured_at': timezone.localtime(self.ago(hours=1)).strftime('%Y-%m-%dT%H:%M'),
                **{field.html_name: '' for row in form['rows'] for field in row}}
        for point, value in ((self.mid1, '28.0'), (self.mid2, '19.5'), (self.loop, '8.0')):
            data[f'point-{point.pk}-temperature_c'] = value
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 422)
        page = unescape(response.content.decode())
        self.assertIn(SLIP, page)
        self.assertIn('Temp. (°C) 19.5 at T-02 › Middle', page)
        self.assertEqual(self.client.post(url, {**data, 'unusual_ack': box(response)}).status_code, 302)
        entries = {entry.entity_label.split(' · ')[1]: entry for entry in AuditLog.objects.filter(entity_type='water sample')[:3]}
        self.assertEqual({label: entry.severity for label, entry in entries.items()},
                         {'T-01 › Middle': 'critical', 'T-02 › Middle': 'critical', 'R1 › Loop': 'normal'})
        self.assertNotIn('T-02', audit.said(entries['T-01 › Middle'].changes['Unusual figures confirmed'][1]))

    def test_an_alkalinity_that_looks_typed_in_mmol_is_asked_with_its_unit(self):
        """The fish scientist's finding 14: a plain 2, mmol/L meant, was stored as 2 mg/L, a fiftieth of it, and nothing was asked."""
        said = ('Alkalinity (mg/L as CaCO₃) at T-01 › Middle: 2 is below 10, under which a value is asked about: check the value and its unit. '
                'Is it 2 mg/L as CaCO₃, or 2 mmol/L (meq/L), which is 100 mg/L?')
        self.assertEqual(self.asked(alkalinity_mg_l=2), [said])
        self.assertEqual(self.asked(alkalinity_mg_l=10), [])
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                data = self.data(alkalinity_mg_l='2')
                response = self.client.post(f'{self.url}?ui={look}', data)
                self.assertEqual(response.status_code, 422)
                self.assertIn(said, unescape(response.content.decode()))
                self.assertEqual(self.client.post(self.url, {**data, 'unusual_ack': box(response)}).status_code, 302)
                sample = WaterMeasurement.objects.order_by('-created_at').first()
                self.assertEqual(AuditLog.objects.get(entity_type='water sample', entity_id=str(sample.pk)).severity, 'critical')
                services.void(self.user, sample, 'the next look')

    def test_soft_water_is_asked_about_once_and_again_after_an_ordinary_one(self):
        self.sample(self.t1, hours=10, alkalinity_mg_l=4)
        self.assertEqual(self.asked(alkalinity_mg_l=5), [])
        self.sample(self.t1, hours=5, alkalinity_mg_l=60)
        self.assertEqual(len(self.asked(alkalinity_mg_l=5)), 1)
        WaterFreshness.objects.filter(parameter='alkalinity_mg_l').update(ask_below=None)
        freshness.forget()
        self.assertEqual(self.asked(alkalinity_mg_l=5), [])
        WaterFreshness.objects.filter(parameter='ph').update(ask_below=6)
        freshness.forget()
        self.assertEqual(self.asked(self.t2, ph='5.5'), ['pH (NBS scale) at T-02 › Middle: 5.50 is below 6, under which a value is asked about: check '
                                                         'the value and its unit.'])

    def test_nobody_is_asked_where_no_person_answers(self):
        self.assertTrue(services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual',
                                        values={'temperature_c': D(28)}).pk)
        with self.assertRaises(ValidationError):
            services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(minutes=30), source='manual',
                            values={'temperature_c': D(8)}, unusual_ack='')


class SettingTests(ReadAnew, WaterTestCase):
    def test_the_farm_sets_and_empties_it(self):
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))
        row = WaterFreshness.objects.get(parameter='turbidity_ntu')
        self.assertNotIn('turbidity_ntu', freshness.ask_change())
        for given, stored in (('50', D(50)), ('', None)):
            row.refresh_from_db()
            response = self.client.post(reverse('farm:waterfreshness_edit', args=[row.pk]), {
                'version': row.version, 'fresh_hours': row.fresh_hours, 'sample_days': '', 'ask_change': given})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(freshness.ask_change().get('turbidity_ntu'), stored)
        response = self.client.post(reverse('farm:waterfreshness_edit', args=[row.pk]), {
            'version': row.version + 1, 'fresh_hours': row.fresh_hours, 'sample_days': '', 'ask_change': '0'})
        self.assertEqual(response.status_code, 200)

    def test_the_value_it_asks_below_is_the_farms_too(self):
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))
        row = WaterFreshness.objects.get(parameter='alkalinity_mg_l')
        self.assertEqual(row.ask_below, D(10))
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:waterfreshness_list'), {'ui': look}), 'Ask about a value below')
        data = {'version': row.version, 'fresh_hours': row.fresh_hours, 'sample_days': '', 'ask_change': '100'}
        self.assertEqual(self.client.post(reverse('farm:waterfreshness_edit', args=[row.pk]), {**data, 'ask_below': '0'}).status_code, 200)
        self.assertEqual(self.client.post(reverse('farm:waterfreshness_edit', args=[row.pk]), {**data, 'ask_below': '5'}).status_code, 302)
        self.assertEqual(freshness.ask_below(), {'alkalinity_mg_l': D(5)})
        self.assertIn('Ask about a value below', AuditLog.objects.filter(entity_type='water freshness').first().changes)


class ReminderTests(ReadAnew, WaterTestCase):
    def test_the_latest_page_says_how_many_wait_and_leads_to_them(self):
        url = reverse('farm:water')
        for unit in (self.t1, self.t2):
            self.stock(unit)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(f'{url}?ui={look}').content.decode()
                self.assertIn(f'<a href="{url}?view=waiting">2 places wait for a water sample today</a>', page)
        self.sample(self.t1, hours=0, temperature_c=8, oxygen_mg_l=9)
        self.assertContains(self.client.get(url), '1 place waits for a water sample today')
        self.sample(self.t2, hours=0, temperature_c=8, oxygen_mg_l=9)
        self.assertNotContains(self.client.get(url), 'for a water sample today')
        self.assertEqual(due.waiting([self.bergen]).places, ())
