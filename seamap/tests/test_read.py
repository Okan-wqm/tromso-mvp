"""What the map says of a place (seamap/read.py), over a sea the test describes: the cell itself, the nearest sea, the days
behind a satellite's, and why there is nothing. A value is never filled in."""
import random
from datetime import date, timedelta

from django.test import SimpleTestCase

from seamap import client, read
from seamap.catalogue import BY_KEY, DEPTHS, MODEL, OPEN_SEA, QUANTITIES

from .service import TODAY, Service, ServiceMixin

TROMS, BODRUM = (69.9, 16.6), (36.95, 27.1)
ARCTIC, SHELF = 'ARCTIC_ANALYSISFORECAST_BGC_002_004', 'NWSHELF_ANALYSISFORECAST_BGC_004_002'


def one(key, place, day=TODAY, depth=0):
    return read.everything_at([BY_KEY[key]], *place, day, depth, TODAY, 30)[key]


class PlaceTests(ServiceMixin, SimpleTestCase):
    def test_the_cell_of_the_place_with_what_it_is(self):
        self.serve(Service(lambda _p, _v, _lat, _lon, _day, depth: 250.0 + depth))
        found = one('oxygen', TROMS, depth=12)
        self.assertAlmostEqual(found.value, 260 * 31.998 / 1000, 6)              # the level nearest 12 m is 10 m
        self.assertEqual((found.layer.product, found.depth, found.day), (ARCTIC, 10, TODAY))
        self.assertLess(found.km, 1.5)

    def test_each_coast_is_read_from_its_own_products(self):
        self.serve(Service(lambda *_place: 20.0))
        self.assertEqual(one('oxygen', TROMS).layer.product, ARCTIC)
        self.assertEqual(one('oxygen', BODRUM).layer.product, 'MEDSEA_ANALYSISFORECAST_BGC_006_014')
        self.assertEqual(one('oxygen', (41.1, 39.7)).layer.product, 'BLKSEA_ANALYSISFORECAST_BGC_007_010')
        self.assertEqual(one('temperature', (40.75, 28.0)).layer.grid_km, .5)             # the Sea of Marmara's own model
        # a product whose waters are elsewhere is never asked
        self.assertFalse([url for url in self.service.asked if 'GLOBAL' in url])

    def test_on_land_for_the_model_the_nearest_sea_with_its_distance(self):
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 280.0 if longitude < 16.3 else None))
        found = one('oxygen', TROMS)
        self.assertTrue(10 < found.km < 25, found.km)                             # 16.3° E is 11.5 km to the west
        self.assertTrue(220 < found.bearing < 320, found.bearing)

    def test_the_nearest_cell_is_the_nearest(self):
        # islands of sea in 6.25 km cells: the one whose middle is nearest wins, wherever round the place it lies
        side, near = (.0625, .16), random.Random(2)
        for _time in range(12):
            wet = {(round((69.9 + near.uniform(-.2, .2)) / side[0]), round((16.6 + near.uniform(-.6, .6)) / side[1])) for _cell in range(4)}
            wet.discard((round(69.9 / side[0]), round(16.6 / side[1])))
            self.serve(Service(lambda _p, _v, lat, lon, *_rest: 280.0 if abs(lat - 69.9) > 1
                               or (round(lat / side[0]), round(lon / side[1])) in wet else None, cell=side))
            read.wmts.facts.clear()
            read.wmts.pictures.clear()
            km = min(read.distance_km(*TROMS, row * side[0], column * side[1]) for row, column in wet)
            found = one('oxygen', TROMS)
            with self.subTest(wet=wet):
                self.assertEqual((round(found.km, 3), found.beside), (round(km, 3), True))

    def test_no_sea_is_said_only_when_there_is_none_within_reach(self):
        # 1.5 km cells and sea 22 km to the west: a search that counted cells stopped at 13.5 km
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 8.0 if longitude < 5.6 else None))
        found = one('temperature', (60.0, 6.0))
        self.assertTrue(21 < found.km < 24, found.km)
        self.assertEqual(read.everything_at([BY_KEY['temperature']], 60.0, 6.0, TODAY, 0, TODAY, 20)['temperature'], read.Missing(read.NO_SEA))

    def test_marmara_and_its_straits_have_their_own_model_and_nothing_else_reads_it(self):
        self.serve(Service(lambda *_place: 20.0))
        for name, place, model in (('Marmara', (40.75, 28.0), .5), ('Izmit', (40.72, 29.6), .5), ('Dardanelles', (40.23, 26.52), .5),
                                   ('Bosphorus', (41.11, 29.066), .5), ('Saros', (40.5, 26.4), 4.2), ('Aegean', (39.95, 25.03), 4.2),
                                   ('Black Sea', (41.45, 29.0), 2.5), ('Sinop', (42.1, 35.2), 2.5)):
            with self.subTest(name):
                self.assertEqual(one('temperature', place).layer.grid_km, model)
                oxygen = one('oxygen', place)
                self.assertEqual(oxygen if model == .5 else oxygen.layer.grid_km, read.Missing(read.NO_PRODUCT) if model == .5 else model)
        self.assertEqual(one('ammonium', (42.1, 35.2)), read.Missing(read.NO_PRODUCT))

    def test_sea_too_far_away_is_other_water(self):
        self.serve(Service(lambda _p, _v, latitude, *_rest: 280.0 if latitude > 70.4 else None))        # 55 km to the north
        self.assertEqual(one('oxygen', TROMS), read.Missing(read.NO_SEA))

    def test_a_day_the_model_lacks_is_not_said_to_be_land(self):
        # as the Arctic oxygen of 22 to 27.10.2026, a day inside the product's own span with nothing in it anywhere
        hole = date(2026, 10, 30)
        self.serve(Service(lambda _p, _v, _lat, longitude, day, _depth: 280.0 if day != hole and longitude < 16.3 else None))
        self.assertEqual(one('oxygen', TROMS, day=hole), read.Missing(read.NO_DAY))
        self.assertLess(len(self.service.questions('GetFeatureInfo')), 4)               # no search for a sea round it
        # and nothing of that day is held against the others: the place, on land for the model, finds its sea
        self.assertTrue(10 < one('oxygen', TROMS).km < 25)

    def test_every_model_has_its_place_in_the_open_sea(self):
        layers = {(layer.product, layer.grid_km): layer for quantity in QUANTITIES for layer in quantity.layers
                  if layer.kind == MODEL}
        self.assertEqual(set(layers), set(OPEN_SEA))
        for key, place in OPEN_SEA.items():
            self.assertTrue(layers[key].reaches(*place), key)
        self.assertEqual(max(DEPTHS), 200)          # the places were read down to it: a deeper choice needs them read again

    def test_the_nearest_sea_is_looked_for_once_for_a_products_quantities(self):
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 8.0 if longitude < 16.3 else None))
        rows = read.everything_at([BY_KEY[key] for key in ('oxygen', 'ph', 'nitrate', 'phosphate')], *TROMS, TODAY, 0, TODAY, 30)
        self.assertEqual(len({(row.latitude, row.longitude) for row in rows.values()}), 1)
        alone = len(self.service.questions('GetFeatureInfo'))
        self.serve(Service(self.service.sea))
        read.wmts.facts.clear()
        one('oxygen', TROMS)
        self.assertLessEqual(alone, len(self.service.questions('GetFeatureInfo')) + 3 * 3)      # each its own cell, its open sea, its value

    def test_no_quantity_is_lost_from_the_answer(self):
        rows = read.everything_at(QUANTITIES, *TROMS, TODAY, 0, TODAY, 30)
        self.assertEqual(list(rows), [quantity.key for quantity in QUANTITIES])
        self.assertTrue(all(isinstance(row, read.Missing) for row in rows.values()))


class SatelliteTests(ServiceMixin, SimpleTestCase):
    def test_the_newest_view_carries_its_own_day(self):
        clear = date(2026, 12, 24)
        self.serve(Service(lambda _p, _v, _lat, _lon, day, _depth: .2 if day <= clear else None))
        found = one('chlorophyll', BODRUM)
        self.assertEqual((found.day, found.depth), (clear, None))

    def test_a_view_older_than_ten_days_is_none(self):
        old = TODAY - timedelta(days=read.LOOK_BACK + 1)
        self.serve(Service(lambda _p, _v, _lat, _lon, day, _depth: .2 if day <= old else None))
        self.assertEqual(one('chlorophyll', BODRUM), read.Missing(read.NO_VIEW))

    def test_a_day_long_past_is_read_from_the_archive_of_its_own_sea(self):
        archives = {f'OCEANCOLOUR_{name}': ('1997-09-16', '2026-12-17')
                    for name in ('ATL_BGC_L4_MY_009_118', 'BLK_BGC_L4_MY_009_154', 'MED_BGC_L4_MY_009_144', 'GLO_BGC_L4_MY_009_104')}
        self.serve(Service(lambda *_place: .2, spans=archives))
        for place, area in ((BODRUM, 'MED'), ((41.1, 39.7), 'BLK'), ((64.1, 8.6), 'ATL'), (TROMS, 'GLO')):    # Troms lies north of the Atlantic's
            found = one('chlorophyll', place, day=date(2025, 7, 15))
            self.assertEqual((found.day, found.layer.product[:19]), (date(2025, 7, 15), f'OCEANCOLOUR_{area}_BGC'), area)

    def test_a_product_that_stopped_says_its_last_day(self):
        self.serve(Service(lambda *_place: .2, spans={'SST_GLO_SST_L4_NRT_OBSERVATIONS_010_001': ('2024-01-17', '2026-11-30')}))
        self.assertEqual(one('surface_temperature', BODRUM), read.Missing(read.NO_DAY, date(2026, 11, 30)))

    def test_a_hole_is_not_filled_from_beside_it(self):
        self.serve(Service(lambda _p, _v, _lat, longitude, *_rest: 1.5 if longitude < 27.05 else None))        # 4 km to the west
        self.assertEqual(one('turbidity', BODRUM), read.Missing(read.NO_VIEW))


class FailureTests(ServiceMixin, SimpleTestCase):
    def test_a_product_that_fails_is_said_and_the_others_still_answer(self):
        self.serve(Service(lambda *_place: 1.0, down={ARCTIC}))
        rows = read.everything_at([BY_KEY['oxygen'], BY_KEY['salinity']], *TROMS, TODAY, 0, TODAY, 30)
        self.assertEqual(rows['oxygen'], read.Missing(read.DOWN))
        self.assertEqual(rows['salinity'].value, 1.0)

    def test_the_next_product_answers_where_the_first_fails(self):
        self.serve(Service(lambda *_place: 250.0, down={ARCTIC}))
        found = one('oxygen', (62, 4))
        self.assertEqual((found.layer.product, [layer.product for layer in found.passed]), (SHELF, [ARCTIC]))

    def test_a_day_before_the_product_says_when_it_begins(self):
        self.serve(Service(lambda *_place: 250.0))
        self.assertEqual(one('oxygen', BODRUM, day=date(2024, 1, 1)), read.Missing(read.NO_DAY, first=date(2024, 10, 26)))

    def test_a_changed_unit_is_said(self):
        self.serve(Service(lambda *_place: 8.0, units={'o2': 'mg l-1'}))
        with self.assertLogs('seamap.wmts', 'ERROR'):
            self.assertEqual(one('oxygen', TROMS), read.Missing(read.CHANGED))

    def test_no_place_free_is_busy(self):
        with client.slot('data'), client.slot('data'):
            with self.assertRaises(client.Unavailable) as caught:
                one('oxygen', TROMS)
        self.assertEqual(caught.exception.reason, 'busy')


class DaysTests(ServiceMixin, SimpleTestCase):
    def test_every_day_behind_and_the_forecast_ahead_from_one_cell(self):
        self.serve(Service(lambda _p, _v, _lat, _lon, day, _depth: 200.0 + day.day))
        found = read.day_by_day(BY_KEY['oxygen'], *BODRUM, TODAY, 0, TODAY, 30, 30)
        self.assertEqual((found.days[0], found.days[-1], len(found.days)), (date(2026, 11, 28), date(2027, 1, 5), 39))
        self.assertEqual([round(value / .031998) for value in found.values], [200 + day.day for day in found.days])
        self.assertEqual(found.failed, 0)

    def test_a_past_days_window_ends_with_it(self):
        self.serve(Service(lambda *_place: 200.0))
        found = read.day_by_day(BY_KEY['oxygen'], *BODRUM, date(2026, 11, 1), 0, TODAY, 30, 30)
        self.assertEqual((found.days[0], found.days[-1], len(found.days)), (date(2026, 10, 2), date(2026, 11, 1), 31))
        # a day ahead keeps the days before today, with the whole forecast
        found = read.day_by_day(BY_KEY['oxygen'], *BODRUM, date(2026, 12, 30), 0, TODAY, 30, 30)
        self.assertEqual((found.days[0], found.days[-1]), (date(2026, 11, 28), date(2027, 1, 5)))

    def test_two_datasets_are_never_joined(self):
        self.serve(Service(lambda *_place: 8.0, versions=('202611', '202703')))
        found = read.day_by_day(BY_KEY['temperature'], *TROMS, TODAY, 0, TODAY, 30, 30)
        asked = {url.split('thetao')[0].rsplit('_', 1)[-1] for url in self.service.questions('GetFeatureInfo')}
        self.assertEqual((found.found.published.version, len(asked)), ('202703', 1))

    def test_a_day_without_a_value_stays_empty_and_one_without_an_answer_is_counted(self):
        class Shaky(Service):
            def GetFeatureInfo(self, path, query):
                if query['time'].startswith('2026-12-20'):
                    raise client.Unavailable('timeout')
                return super().GetFeatureInfo(path, query)
        self.serve(Shaky(lambda _p, _v, _lat, _lon, day, _depth: None if day == date(2026, 12, 10) else 200.0))
        found = read.day_by_day(BY_KEY['oxygen'], *BODRUM, TODAY, 0, TODAY, 30, 30)
        empty = [day for day, value in zip(found.days, found.values) if value is None]
        self.assertEqual((empty, found.failed), ([date(2026, 12, 10), date(2026, 12, 20)], 1))

    def test_a_satellites_days_end_with_its_last(self):
        self.serve(Service(lambda *_place: .2))
        self.assertEqual(read.day_by_day(BY_KEY['chlorophyll'], *BODRUM, TODAY, 0, TODAY, 30, 30).days[-1], date(2026, 12, 27))


class DistanceTests(SimpleTestCase):
    def test_distance_direction_and_the_way_back(self):
        self.assertAlmostEqual(read.distance_km(60, 5, 61, 5), 111.19, 1)                 # a degree of latitude
        self.assertAlmostEqual(read.bearing(60, 5, 61, 5), 0, 6)
        self.assertAlmostEqual(read.bearing(0, 0, 0, 1), 90, 6)
        for degrees in (0, 45, 135, 200, 359):
            at = read.away(69.9, 16.6, 12, degrees)
            with self.subTest(degrees=degrees):
                self.assertAlmostEqual(read.distance_km(69.9, 16.6, *at), 12, 6)
                self.assertAlmostEqual(read.bearing(69.9, 16.6, *at), degrees, 6)
