"""The reader of the map service (seamap/wmts.py), on a document recorded from it on 28.12.2026 (data/capabilities.xml: two
versions of the Black Sea oxygen, its last six depths) and on the tests' own service."""
import math
import random
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase

from seamap import client, wmts
from seamap.catalogue import BY_KEY, QUANTITIES, UNITS

from .service import TODAY, Service, ServiceMixin

RECORDED = Path(__file__).parent / 'data' / 'capabilities.xml'
OXYGEN = BY_KEY['oxygen']
BLACK_SEA = next(layer for layer in OXYGEN.layers if layer.product.startswith('BLKSEA'))


class RecordedTests(SimpleTestCase):
    def test_a_real_document_gives_the_days_the_depths_the_extent_and_the_unit(self):
        old, new = wmts.parse(RECORDED.read_bytes())
        self.assertEqual((old.version, new.version), ('202511', '202611'))
        self.assertEqual(new.bounds, (27.25, 40.5, 42.0, 47.0))
        self.assertEqual(new.spans, ((date(2024, 11, 3), date(2027, 1, 6)),))
        self.assertEqual((new.unit, len(new.levels)), ('mmol m-3', 6))
        self.assertEqual(new.level(0), '-0.2546195089817047')
        self.assertEqual(new.level(3), '-3.122633695602417')
        self.assertTrue(new.has(date(2027, 1, 6)) and not new.has(date(2027, 1, 7)))
        self.assertTrue(new.covers(41.1, 39.7) and not new.covers(37, 27))

    def test_the_catalogue_reads_it(self):
        wmts.facts.put(('product', BLACK_SEA.product), wmts.parse(RECORDED.read_bytes()), 60)
        self.addCleanup(wmts.facts.clear)
        self.assertEqual([each.version for each in wmts.versions(BLACK_SEA)], ['202611', '202511'])
        self.assertEqual(wmts.for_day(BLACK_SEA, TODAY).version, '202611')
        # a day before the new version began is the old one's
        self.assertEqual(wmts.for_day(BLACK_SEA, date(2024, 10, 10)).version, '202511')
        self.assertIsNone(wmts.for_day(BLACK_SEA, date(2020, 1, 1)))


class CatalogueTests(SimpleTestCase):
    def test_every_layer_has_its_unit_and_an_extent_and_every_quantity_colours_for_each_region(self):
        for quantity in QUANTITIES:
            for ends in quantity.ranges.values():
                with self.subTest(quantity=quantity.key, ends=ends):
                    self.assertLess(*ends)
                    self.assertTrue(ends[0] > 0 or not quantity.log)
            self.assertEqual(set(quantity.ranges), {'north', 'mediterranean', 'black_sea'})
            for layer in quantity.layers:
                with self.subTest(layer=layer.product):
                    self.assertIn(layer.variable, UNITS)
                    self.assertLess(layer.area[0], layer.area[2])
                    self.assertLess(layer.area[1], layer.area[3])
                    self.assertRegex(layer.doi, r'^10\.48670/(moi|mds)-\d{5}$')


    def test_the_zoom_a_cell_is_a_pixel_in(self):
        zooms = {(layer.product.split('_')[0], layer.grid_km): wmts.cell_zoom(layer) for quantity in QUANTITIES for layer in quantity.layers}
        self.assertEqual((zooms['ARCTIC', 6.25], zooms['MEDSEA', 4.2], zooms['BLKSEA', 2.5]), (4, 5, 6))
        for quantity in QUANTITIES:
            for layer in quantity.layers:
                side = 40075 * math.cos(math.radians((max(layer.area[1], 35) + min(layer.area[3], 72)) / 2)) / 256 / 2 ** wmts.cell_zoom(layer)
                with self.subTest(layer=layer.product, grid=layer.grid_km):
                    self.assertTrue(.5 <= side / layer.grid_km <= 1, side)


class ServiceTests(ServiceMixin, SimpleTestCase):
    def test_the_colours_ends_go_out_in_the_unit_the_service_stores(self):
        # 7 to 11 mg/L of O2 (31.998 g/mol) are 218.764 to 343.771 mmol/m³
        self.assertEqual(wmts.style(OXYGEN, OXYGEN.layers[0], 7, 11), 'cmap:viridis,range:218.764/343.771')
        surface = BY_KEY['surface_temperature']
        self.assertEqual(wmts.style(surface, surface.layers[0], 0, 18), 'cmap:thermal,range:273.15/291.15')
        chlorophyll = BY_KEY['chlorophyll']
        self.assertEqual(wmts.style(chlorophyll, chlorophyll.layers[0], .1, 10), 'cmap:algae,range:0.1/10,logScale')

    def test_a_value_is_in_the_unit_shown(self):
        self.serve(Service(lambda _product, variable, *_place: {'o2': 277.0, 'analysed_sst': 281.35}[variable]))
        layer = OXYGEN.layers[0]
        value, _lat, _lon = wmts.value(layer, wmts.for_day(layer, TODAY), 69.9, 16.6, TODAY, '-5', TODAY)
        self.assertAlmostEqual(value, 8.863, 3)                     # 277 mmol/m³ x 31.998 g/mol
        layer = BY_KEY['surface_temperature'].layers[0]
        day = date(2026, 12, 27)
        self.assertAlmostEqual(wmts.value(layer, wmts.for_day(layer, day), 69.9, 16.6, day, None, TODAY)[0], 8.2, 6)

    def test_the_service_is_asked_for_a_pixel_and_once_for_all_places_in_it(self):
        layer = OXYGEN.layers[0]
        found = wmts.for_day(layer, TODAY)
        zoom, places = 8, ((69.9012, 16.6042), (69.9025, 16.6052))                               # 150 m apart
        self.assertEqual(wmts.degree_pixel(*places[0], zoom), wmts.degree_pixel(*places[1], zoom))
        for place in places:
            wmts.value(layer, found, *place, TODAY, '-5', TODAY)
        asked, = self.service.questions('GetFeatureInfo')
        self.assertIn(f'TILEMATRIX={zoom}&', asked)
        self.assertNotIn('69.9', asked)
        self.assertNotIn('16.6', asked)

    def test_a_place_gets_the_value_of_its_own_cell(self):
        # 6.25 km cells: with a pixel of a quarter of a cell every seventh place was read in the next one
        layer, side = OXYGEN.layers[0], (.0625, .16)
        self.serve(Service(lambda _p, _v, latitude, longitude, *_rest: 100 + latitude + longitude / 100, cell=side))
        found, near, other = wmts.for_day(layer, TODAY), random.Random(1), 0
        for _place in range(300):
            latitude, longitude = near.uniform(62, 71), near.uniform(3, 30)
            _value, lat, lon = wmts.value(layer, found, latitude, longitude, TODAY, '-5', TODAY)
            off = max(abs(lat - latitude) / side[0], abs(lon - longitude) / side[1])
            other += off > .5
            self.assertLess(off, .5 + 1 / 16 + .001)            # and then it lies on the border of the two
        self.assertLess(other, 300 * .06)

    def test_a_cell_that_is_filled_in_is_none(self):
        oxygen = next(layer for layer in OXYGEN.layers if layer.grid_km == 2.5)
        self.serve(Service(lambda *_place: 100.0, cell=(.025, .0375)))
        found = wmts.for_day(oxygen, TODAY)
        self.assertEqual(wmts.value(oxygen, found, 41.225, 29.101, TODAY, '-5', TODAY), wmts.NOTHING)
        self.assertIsNotNone(wmts.value(oxygen, found, 41.275, 29.101, TODAY, '-5', TODAY)[0])

    def test_where_the_sea_is_is_read_off_a_picture(self):
        layer = OXYGEN.layers[0]
        found = wmts.for_day(layer, TODAY)
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 9.0 if longitude < 16 else None))
        picture = wmts.sea(layer, found, 5, 17, 7, TODAY, '-5', TODAY)             # from 11.25° to 22.5° E
        self.assertEqual(len(picture), 256 * 256)
        self.assertEqual({picture[row * 256:row * 256 + 256] for row in range(256)}, {b'\xff' * 108 + b'\x00' * 148})
        for answer in (client.Answer(400, 'text/xml', b'<ExceptionReport/>'), client.Answer(200, 'image/png', b'<html>')):
            self.service.GetTile = lambda *_args, answer=answer: answer
            with self.assertRaises(client.Unavailable), self.assertLogs('seamap.wmts', 'WARNING'):
                wmts.sea(layer, found, 5, 18, 7, TODAY, '-5', TODAY)

    def test_a_unit_that_changed_is_not_shown(self):
        self.serve(Service(lambda *_place: 9.0, units={'o2': 'mg l-1'}))
        with self.assertLogs('seamap.wmts', 'ERROR') as logged, self.assertRaises(client.Unavailable) as caught:
            wmts.for_day(OXYGEN.layers[0], TODAY)
        self.assertEqual(caught.exception.reason, 'changed')
        self.assertIn('mg l-1', logged.output[0])

    def test_an_answer_that_is_not_one_is_a_failure_never_a_value(self):
        layer = OXYGEN.layers[0]
        found = wmts.for_day(layer, TODAY)
        for body in (b'<html>', b'[]', b'{"features": []}', b'{"features": [{"properties": null}]}'):
            wmts.facts.clear()
            self.service.GetFeatureInfo = lambda *_args, body=body: client.Answer(200, 'application/json', body)
            with self.subTest(body=body), self.assertRaises(client.Unavailable):
                wmts.value(layer, found, 69.9, 16.6, TODAY, '-5', TODAY)
        for value in ('"8"', 'NaN', 'null', 'true'):
            wmts.facts.clear()
            body = ('{"features": [{"properties": {"value": %s}}]}' % value).encode()
            self.service.GetFeatureInfo = lambda *_args, body=body: client.Answer(200, 'application/json', body)
            with self.subTest(value=value):
                self.assertEqual(wmts.value(layer, found, 69.9, 16.6, TODAY, '-5', TODAY), wmts.NOTHING)

    def test_a_tile_is_asked_once_and_one_the_service_refuses_is_none(self):
        layer = OXYGEN.layers[0]
        found = wmts.for_day(layer, TODAY)
        for _time in range(2):
            self.assertTrue(wmts.tile(OXYGEN, layer, found, 5, 17, 7, TODAY, 10, 7, 11, TODAY).startswith(b'\x89PNG'))
        asked, = self.service.questions('GetTile')
        self.assertIn('elevation=-10&', asked + '&')
        self.assertIn('TILEROW=7&TILECOL=17&', asked)
        self.service.GetTile = lambda *_args: client.Answer(400, 'text/xml', b'<ExceptionReport/>')
        self.assertIsNone(wmts.tile(OXYGEN, layer, found, 5, 18, 7, TODAY, 10, 7, 11, TODAY))
