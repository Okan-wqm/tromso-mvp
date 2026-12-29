"""The page and what it asks (seamap/views.py): the right to read the water, the questions refused, the words of a value."""
import json
import re
import threading
from unittest import mock
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from farm.models import Site
from farm.tests.helpers import role
from seamap import client, views, wmts

from .service import TODAY, Service, ServiceMixin

ENDS = {'low': '7', 'high': '11'}
DAY = {'day': '28.12.2026'}


class SeaMapCase(ServiceMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = get_user_model().objects.create_user('reader', password='x')
        cls.reader.groups.add(role('Water reader', 'view_watermeasurement'))
        cls.nobody = get_user_model().objects.create_user('nobody', password='x')
        cls.troms = Site.objects.create(code='TR', name='Troms', type=Site.Type.SEA_CAGE, latitude='69.9', longitude='16.6')
        cls.place = {'site': str(cls.troms.pk)}

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(views, 'company_today', return_value=TODAY)
        patch.start()
        self.addCleanup(patch.stop)
        self.client.force_login(self.reader)

    def ask(self, name, **query):
        return self.client.get(reverse(f'seamap:{name}'), query)


class PageTests(SeaMapCase):
    def props(self):
        html = self.client.get(reverse('seamap:map')).content.decode()
        return json.loads(re.search(r'<script id="island-sea-map-1" type="application/json">(.*?)</script>', html, re.S)[1]), html

    def test_the_sites_with_coordinates_a_sea_site_first_and_the_others_counted(self):
        Site.objects.create(code='A', name='A hatchery', latitude='60.1', longitude='5.2')
        Site.objects.create(code='S', name='Sea </script><b>farm', type=Site.Type.SEA_CAGE, latitude='69.9', longitude='16.6')
        Site.objects.create(code='T', name='Bodrum', type=Site.Type.SEA_CAGE, latitude='36.95', longitude='27.1')
        Site.objects.create(code='N', name='No place')
        props, html = self.props()
        self.assertEqual([(site['code'], site['region']) for site in props['sites']],
                         [('T', 'mediterranean'), ('S', 'north'), ('TR', 'north'), ('A', 'north')])
        self.assertEqual(props['unplaced'], 1)
        self.assertNotIn('<b>farm', html)
        self.assertEqual(props['sitesUrl'], '')                     # no right to the sites' page: no link to it

    def test_the_page_opens_without_a_site_and_asks_nobody(self):
        self.troms.delete()
        props, _html = self.props()
        self.assertEqual((props['sites'], props['today']), ([], '2026-12-28'))
        self.assertEqual(self.service.asked, [])

    def test_nothing_without_the_right_to_read_the_water(self):
        self.client.force_login(self.nobody)
        for url in ('map', 'layers', 'water', 'days', 'days_csv'):
            self.assertEqual(self.ask(url, quantity='oxygen', **self.place, **DAY, **ENDS, back=30).status_code, 403, url)
        self.assertEqual(self.client.get(reverse('seamap:tile', args=['oxygen', 0, 5, 17, 7])).status_code, 403)
        self.assertEqual(self.client.get(reverse('seamap:base', args=[5, 17, 7])).status_code, 403)
        self.assertEqual(self.service.asked, [])


class WaterTests(SeaMapCase):
    def rows(self, **query):
        response = self.ask('water', **{**self.place, **DAY, **query})
        self.assertEqual(response.status_code, 200, response.content)
        return {row['key']: row for row in response.json()['rows']}

    def test_a_value_says_its_source_day_depth_and_kind(self):
        self.serve(Service(lambda *_place: 277.0))
        row = self.rows()['oxygen']
        self.assertEqual((row['text'], row['unit'], row['dayText'], row['depth'], row['kindText'], row['source'], row['where']),
                         ('8.9', 'mg/L', '28.12.2026', 'surface', 'Model', 'Arctic Ocean model', ''))
        self.assertFalse(row['older'] or row['forecast'])

    def test_a_days_forecast_is_said(self):
        self.serve(Service(lambda *_place: 277.0))
        rows = self.rows(day='30.12.2026')
        self.assertTrue(rows['oxygen']['forecast'])
        self.assertTrue(rows['surface_temperature']['older'])
        self.assertFalse(rows['surface_temperature']['forecast'])
        self.assertEqual(rows['surface_temperature']['dayText'], '27.12.2026')

    def test_what_is_missing_has_its_reason_and_no_figure(self):
        self.serve(Service(lambda _p, _v, latitude, *_rest: 280.0 if latitude > 71 else None))
        rows = self.rows()
        self.assertEqual({row['value'] for row in rows.values()}, {None})
        self.assertIn('too little light', rows['chlorophyll']['reason'])
        self.assertIn('No sea at this depth', rows['oxygen']['reason'])
        self.assertIn('No product covers this place', rows['ammonium']['reason'])

    def test_a_small_amount_is_not_said_to_be_none(self):
        self.serve(Service(lambda *_place: .0001))
        self.assertEqual(self.rows()['nitrate']['text'], '<0.01')

    def test_the_nearest_sea_is_said_with_its_distance(self):
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 280.0 if longitude < 16.3 else None))
        self.assertRegex(self.rows()['oxygen']['where'], r'^1\d km to the (west|south-west|north-west)$')

    def test_the_next_cell_is_said_however_near(self):
        # the place's own cell is land; the next one's middle is 5.4 km to the west, less than a cell away: rounded, never cut
        side = (.0625, .16)
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 280.0 if longitude < 16.5 else None, cell=side))
        self.assertRegex(self.rows()['oxygen']['where'], r'^5\.4 km to the (west|south-west)$')
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 280.0 if longitude < 16.1 else None, cell=side))
        wmts.facts.clear()
        wmts.pictures.clear()
        row = self.rows()['oxygen']
        self.assertEqual(row['where'].split(' km')[0], str(round(row['km'])))

    def test_another_model_in_place_of_the_first_is_said(self):
        self.troms.latitude, self.troms.longitude = '62.0', '4.0'
        self.troms.save()
        self.serve(Service(lambda product, *_place: None if product.startswith('ARCTIC') else 277.0))   # it left the day out
        row = self.rows()['oxygen']
        self.assertEqual((row['source'], row['instead']),
                         ('North-West Shelf model', 'Nothing from the Arctic Ocean model for this day'))

    def test_in_norwegian_the_figure_has_its_comma(self):
        self.reader.language = 'nb'
        self.client.cookies['django_language'] = 'nb'
        self.serve(Service(lambda *_place: 277.0))
        response = self.client.get(reverse('seamap:water'), {**self.place, **DAY}, headers={'accept-language': 'nb'})
        self.assertEqual(response.json()['rows'][0]['text'], '8,9')


class QuestionTests(SeaMapCase):
    def test_a_question_that_is_none_is_refused_with_why(self):
        unplaced = Site.objects.create(code='N', name='No place')
        good = {'quantity': 'oxygen', **self.place, **DAY, **ENDS, 'back': 30}
        for name, bad in (('water', {'site': ''}), ('water', {'site': 'x'}), ('water', {'site': str(uuid4())}),
                          ('water', {'site': str(unplaced.pk)}), ('water', {'depth': 'nan'}), ('water', {'day': '28/12/2026'}), ('water', {'day': '28.12.2027'}), ('water', {'depth': '-1'}),
                          ('days', {'quantity': 'gold'}), ('days', {'back': '100000'}), ('layers', {'low': '11', 'high': '7'}),
                          ('layers', {'quantity': 'chlorophyll', 'low': '0'}), ('layers', {'low': ''})):
            with self.subTest(name=name, bad=bad):
                response = self.ask(name, **{**good, **bad})
                self.assertEqual(response.status_code, 400)
                self.assertTrue(response.json()['error'])
        self.assertEqual(self.service.asked, [])

    def test_no_free_place_and_a_service_that_is_down_are_a_503_with_words(self):
        with client.slot('data'), client.slot('data'):
            response = self.ask('water', **self.place, **DAY)
        self.assertEqual((response.status_code, response['Retry-After']), (503, '1'))
        self.serve(Service(down={layer.product for layer in views.BY_KEY['oxygen'].layers}))
        response = self.ask('layers', quantity='oxygen', **DAY, **ENDS)
        self.assertEqual((response.status_code, response.headers.get('Retry-After')), (503, None))
        self.assertIn('does not answer', response.json()['error'])

    def test_only_a_sites_own_place_is_asked_about(self):
        self.serve(Service(lambda _p, _v, latitude, *_rest: 200.0 + latitude))
        row = self.ask('water', **self.place, **DAY, lat='36.95', lon='27.1').json()['rows'][0]
        self.assertAlmostEqual(row['latitude'], 69.9, 1)
        self.troms.delete()
        self.assertEqual(self.ask('water', **self.place, **DAY).status_code, 400)

    def test_only_a_get(self):
        self.assertEqual(self.client.post(reverse('seamap:water')).status_code, 405)


class LayersTests(SeaMapCase):
    def test_a_satellites_newest_day_stands_in_and_is_said(self):
        found = self.ask('layers', quantity='chlorophyll', **DAY, low='0.1', high='10').json()
        self.assertEqual({row['day'] for row in found['layers']}, {'2026-12-27'})
        self.assertTrue(all(row['older'] and not row['forecast'] for row in found['layers']))
        self.assertEqual(found['colours'], ['#440154', '#21918c', '#fde725'])

    def test_an_older_picture_is_not_drawn_where_a_newer_one_reaches(self):
        newest, archive = 'OCEANCOLOUR_GLO_BGC_L4_NRT_009_102', 'OCEANCOLOUR_GLO_BGC_L4_MY_009_104'
        query = {'quantity': 'chlorophyll', **DAY, 'low': '0.1', 'high': '10'}
        self.serve(Service(spans={archive: ('1997-09-06', '2026-12-20')}))
        numbers = [layer.product for layer in views.BY_KEY['chlorophyll'].layers]
        self.assertNotIn(numbers.index(archive), [row['number'] for row in self.ask('layers', **query).json()['layers']])
        # with the newest one down it is drawn, with its own day
        client.rest_over()
        views.wmts.facts.clear()
        self.serve(Service(spans={archive: ('1997-09-06', '2026-12-20')}, down={newest}))
        row = {row['number']: row for row in self.ask('layers', **query).json()['layers']}[numbers.index(archive)]
        self.assertEqual((row['day'], row['older']), ('2026-12-20', True))

    def test_a_day_no_product_has_draws_nothing(self):
        self.assertEqual(self.ask('layers', quantity='oxygen', day='01.01.2015', **ENDS).json()['layers'], [])

    def test_one_product_down_is_counted_and_the_others_drawn(self):
        self.serve(Service(down={'ARCTIC_ANALYSISFORECAST_BGC_002_004'}))
        found = self.ask('layers', quantity='oxygen', **DAY, **ENDS).json()
        self.assertEqual((found['down'], [row['number'] for row in found['layers']]), (1, [1, 2, 3]))


class TileTests(SeaMapCase):
    def tile(self, *args, **query):
        return self.client.get(reverse('seamap:tile', args=args), {**DAY, **ENDS, **query})

    def test_a_tile_for_this_person_only_and_kept_longer_once_the_day_is_settled(self):
        response = self.tile('oxygen', 0, 5, 17, 7)
        self.assertEqual((response.status_code, response['Content-Type'], response['Cache-Control']),
                         (200, 'image/png', 'private, max-age=1800'))
        self.assertEqual(self.tile('oxygen', 0, 5, 17, 7, day='01.12.2026')['Cache-Control'], 'private, max-age=86400')

    def test_a_tile_holds_a_place_while_it_asks_what_a_product_has(self):
        """Else tiles of several products, each asking for its product's capabilities, would hold every thread."""
        def GetCapabilities(product, query):
            with self.assertRaises(client.Unavailable) as caught, client.slot('tile'):
                pass
            self.assertEqual(caught.exception.reason, 'busy')
            return Service.GetCapabilities(self.service, product, query)
        self.service.GetCapabilities = GetCapabilities
        with mock.patch.dict(client._slots, tile=threading.BoundedSemaphore(1)):
            self.assertEqual(self.tile('oxygen', 0, 5, 17, 7).status_code, 200)

    def test_no_such_tile(self):
        for args in (('gold', 0, 5, 17, 7), ('oxygen', 9, 5, 17, 7), ('oxygen', 0, 5, 32, 7), ('oxygen', 0, 15, 1, 1)):
            with self.subTest(args=args):
                self.assertEqual(self.tile(*args).status_code, 404)
        self.assertEqual(self.tile('oxygen', 0, 5, 17, 7, day='01.01.2015').status_code, 404)

    def test_the_base_map(self):
        self.assertEqual(self.client.get(reverse('seamap:base', args=[5, 17, 7]))['Content-Type'], 'image/png')


class DaysTests(SeaMapCase):
    def test_the_days_and_their_csv_say_the_same(self):
        self.serve(Service(lambda _p, _v, _lat, _lon, day, _depth: None if day.day == 10 else 200.0 + day.day))
        query = {'quantity': 'oxygen', **self.place, **DAY, 'back': 30}
        found = self.ask('days', **query).json()
        self.assertEqual((len(found['days']), found['days'][-1], found['of']['source']), (39, '2027-01-05', 'Arctic Ocean model'))
        head, *lines = self.ask('days_csv', **query).content.decode().splitlines()
        self.assertEqual(head.split(',')[:6], ['day', 'quantity', 'value', 'unit', 'kind', 'forecast'])
        self.assertEqual([line.split(',')[0] for line in lines], found['days'])
        for line, value in zip(lines, found['values']):
            self.assertEqual(line.split(',')[2], '' if value is None else repr(round(value, 5)))
        self.assertEqual([line.split(',')[5] for line in lines[-9:]], ['0'] + ['1'] * 8)

    def test_a_blank_day_is_counted_apart_from_one_that_did_not_arrive(self):
        self.serve(Service(lambda _p, _v, _lat, _lon, day, _depth: None if day.day in (10, 11) else 200.0))
        found = self.ask('days', quantity='oxygen', **self.place, **DAY, back=30).json()
        self.assertEqual((found['empty'], found['failed']), (2, 0))

    def test_no_day_says_why(self):
        self.serve(Service(lambda _p, _v, latitude, *_rest: 280.0 if latitude > 71 else None))
        found = self.ask('days', quantity='oxygen', **self.place, **DAY, back=30).json()
        self.assertEqual((found['days'], found['of']), ([], None))
        self.assertIn('No sea', found['reason'])
        self.assertEqual(self.ask('days_csv', quantity='oxygen', **self.place, **DAY, back=30).status_code, 400)
