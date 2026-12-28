"""The kept history of a site's temperature and oxygen (seamap/history.py, `manage.py sea_history`, the page's plate): what is
asked of Copernicus and what is not, what a day kept says, and what the rations read of it."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from farm.models import Site
from seamap import client, history
from seamap.management.commands import sea_history
from seamap.models import SeaDay, SeaPlace

from .service import TODAY, Service, ServiceMixin
from .test_views import SeaMapCase

PHYSICS = 'ARCTIC_ANALYSISFORECAST_PHY_002_001'


def degrees(_product, _variable, _latitude, _longitude, day, _depth):
    """A temperature (°C) or an oxygen (mmol/m³) that tells its day."""
    return 5 + day.day / 10


def site(code='S', **fields):
    return Site.objects.create(**{'code': code, 'name': f'Site {code}', 'type': Site.Type.SEA_CAGE, 'latitude': '69.9',
                                  'longitude': '16.6', **fields})


class FillTests(ServiceMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.site = site()
        self.serve(Service(degrees))

    def fill(self, today=TODAY, **more):
        """Reads all of the temperature; the questions of a value it took."""
        self.service.asked.clear()
        while history.fill(self.site, 'temperature', today, **more):
            pass
        return self.service.questions('GetFeatureInfo')

    def test_the_newest_days_come_first_and_a_part_says_what_is_left(self):
        # the product has the days to 05.01.2027: 730 back, today and 8 ahead are 739
        self.assertEqual(history.left(self.site, 'temperature', TODAY), 730)
        self.assertEqual(history.fill(self.site, 'temperature', TODAY, batch=20), 719)
        days = sorted(SeaDay.objects.values_list('day', flat=True))
        self.assertEqual((days[0], days[-1], len(days)), (date(2026, 12, 17), date(2027, 1, 5), 20))
        self.assertEqual(history.left(self.site, 'temperature', TODAY), 719)

    def test_what_was_read_today_is_not_asked_for_again(self):
        asked = self.fill()
        self.assertEqual(SeaDay.objects.count(), 739)
        self.assertGreater(len(asked), 700)
        self.assertEqual(history.left(self.site, 'temperature', TODAY), 0)
        self.assertEqual(self.fill(), [])
        self.assertEqual(self.service.asked, [])                      # not even what the product has

    def test_the_next_day_only_what_may_have_changed_is_read_again(self):
        self.fill()
        self.serve(Service(lambda *_place: 9.0))
        history.wmts.facts.clear()
        tomorrow = TODAY + timedelta(days=1)
        self.fill(tomorrow)
        again = SeaDay.objects.filter(read_on=tomorrow)
        # 29 settled days ago (30 days, read when 29 old) to the last day ahead
        self.assertEqual(min(again.values_list('day', flat=True)), TODAY - timedelta(days=29))
        self.assertEqual({row.value for row in again}, {9.0})
        self.assertEqual(SeaDay.objects.get(day=TODAY - timedelta(days=30)).read_on, TODAY)

    def test_a_day_copernicus_left_out_is_kept_as_empty_never_as_a_figure(self):
        hole = date(2026, 12, 20)
        self.serve(Service(lambda *place: None if place[4] == hole else degrees(*place)))
        self.fill()
        self.assertIsNone(SeaDay.objects.get(day=hole).value)
        found = history.temperatures([self.site], TODAY - timedelta(days=30))[self.site.pk]
        self.assertNotIn(hole, found)
        self.assertEqual(found[TODAY], (Decimal('7.8'), TODAY, Decimal('5')))

    def test_a_day_that_does_not_arrive_is_left_to_read_not_empty(self):
        class Shaky(Service):
            def GetFeatureInfo(self, path, query):
                if query['time'].startswith('2026-12-20'):
                    raise client.Unavailable('timeout')
                return super().GetFeatureInfo(path, query)
        self.serve(Shaky(degrees))
        self.assertEqual(history.fill(self.site, 'temperature', TODAY, batch=800), 1)
        self.assertFalse(SeaDay.objects.filter(day=date(2026, 12, 20)).exists())
        self.assertIsNone(SeaPlace.objects.get().complete_on)

    def test_copernicus_down_leaves_what_is_kept_to_be_read(self):
        self.fill()
        self.serve(Service(degrees, down=[PHYSICS]))
        history.wmts.facts.clear()
        with self.assertRaises(client.Unavailable):
            history.fill(self.site, 'temperature', TODAY + timedelta(days=1))
        found = history.temperatures([self.site], TODAY)[self.site.pk]
        self.assertEqual(found[TODAY + timedelta(days=1)][:2], (Decimal('7.9'), TODAY))         # its forecast, with its day

    def test_a_moved_site_and_another_depth_are_read_anew_and_never_fed_by_the_old_place(self):
        self.fill()
        for change in ({'latitude': '70.4'}, {'sea_depth_m': 20}):
            Site.objects.filter(pk=self.site.pk).update(**change)
            self.site.refresh_from_db()
            self.assertEqual(history.temperatures([self.site], TODAY), {}, change)
            self.assertEqual(history.kept(self.site, 'temperature', TODAY).days, {}, change)
            self.fill()
            self.assertIn(TODAY, history.temperatures([self.site], TODAY)[self.site.pk], change)
        self.assertEqual(SeaPlace.objects.count(), 1)
        self.assertEqual(SeaPlace.objects.get().level, '-20')

    def test_a_new_version_of_the_product_is_read_whole_never_joined_to_the_old(self):
        self.fill()
        old = SeaPlace.objects.get().dataset
        self.serve(Service(lambda *_place: 9.0, versions=('202611', '202703')))
        history.wmts.facts.clear()
        self.fill(TODAY + timedelta(days=1))
        place = SeaPlace.objects.get()
        self.assertNotEqual(place.dataset, old)
        self.assertEqual({row.value for row in history.kept(self.site, 'temperature', TODAY).days.values()}, {9.0})

    def test_a_place_without_sea_is_said_and_asked_about_once_a_day(self):
        self.serve(Service())
        self.assertEqual(history.fill(self.site, 'temperature', TODAY), 0)
        self.assertEqual(SeaPlace.objects.get().dataset, '')
        self.assertNotEqual(SeaPlace.objects.get().reason, '')
        self.service.asked.clear()
        self.assertEqual(history.fill(self.site, 'temperature', TODAY), 0)
        self.assertEqual(self.service.asked, [])

    def test_days_left_out_at_the_end_do_not_lose_the_place(self):
        self.fill()
        tomorrow = TODAY + timedelta(days=1)
        self.serve(Service(lambda *place: None if place[4] > date(2026, 12, 1) else degrees(*place)))
        history.wmts.facts.clear()
        self.fill(tomorrow)
        place = SeaPlace.objects.get()
        self.assertEqual((place.reason, place.looked_on, place.dataset != ''), ('', tomorrow, True))
        self.assertIn(date(2026, 11, 1), history.kept(self.site, 'temperature', tomorrow).days)


class CommandTests(ServiceMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.serve(Service(degrees))
        patch = mock.patch.object(sea_history, 'company_today', return_value=TODAY)
        patch.start()
        self.addCleanup(patch.stop)

    def run_it(self, **options):
        out = StringIO()
        call_command('sea_history', stdout=out, **options)
        return out.getvalue()

    def test_every_open_sea_cage_site_is_filled_and_then_nobody_is_asked(self):
        sea, _land = site('A'), site('B', type=Site.Type.LAND_BASED)
        site('C', status=Site.Status.CLOSED)
        self.run_it()
        self.assertEqual(set(SeaPlace.objects.values_list('site__code', 'quantity')), {('A', 'temperature'), ('A', 'oxygen')})
        self.assertEqual({history.left(sea, key, TODAY) for key in history.KEYS}, {0})
        self.service.asked.clear()
        self.assertEqual(self.run_it(), '')
        self.assertEqual(self.service.asked, [])

    def test_copernicus_down_is_said_and_no_failure(self):
        site('A')
        self.serve(Service(down=[layer.product for key in history.KEYS for layer in history.BY_KEY[key].layers]))
        said = self.run_it()
        self.assertIn('A temperature: Copernicus Marine gave no answer', said)
        self.assertIn('A oxygen: Copernicus Marine gave no answer', said)

    def test_its_time_ends_it_and_the_next_run_goes_on(self):
        found = site('A')
        with mock.patch.object(sea_history, 'time', mock.Mock(monotonic=mock.Mock(side_effect=[0, 1, 99]))):
            self.assertIn('the time is up', self.run_it(budget=10))
        self.assertEqual(SeaDay.objects.count(), history.BATCH)
        self.run_it()
        self.assertEqual(history.left(found, 'oxygen', TODAY), 0)
        with self.assertRaises(CommandError):
            self.run_it(budget=0)


class PlateTests(SeaMapCase):
    def setUp(self):
        super().setUp()
        self.serve(Service(degrees))

    def fill(self):
        return self.client.post(reverse('seamap:history_fill'), self.place)

    def test_the_page_reads_what_is_kept_and_asks_nobody(self):
        found = self.ask('history', **self.place).json()
        self.assertEqual((found['left'], [row['key'] for row in found['series']]), (1460, ['temperature', 'oxygen']))
        self.assertEqual({value for row in found['series'] for value in row['values']}, {None})
        self.assertEqual(self.service.asked, [])

    def test_the_parts_are_read_one_after_the_other_and_the_table_gives_the_feedings_days(self):
        left = 1460
        for _part in range(20):
            found = self.fill().json()
            self.assertLess(found['left'], left)
            left = found['left']
            if not left:
                break
        self.assertEqual(left, 0)
        warm = found['series'][0]
        self.assertEqual((found['days'][0], found['days'][-1], len(warm['values'])), ('2024-12-28', '2027-01-05', 739))
        # 21.–27.12: 7.1 to 7.7; today 7.8; tomorrow 7.9; 29.12–04.01: 7.9 8.0 8.1 5.1 5.2 5.3 5.4, mean 6.43
        self.assertEqual([row['text'] for row in warm['spans'][:4]], ['7.4', '7.8', '7.9', '6.4'])
        self.assertEqual(warm['spans'][0]['sub'], '7.1 to 7.7')
        self.assertEqual(warm['reason'], '')
        self.assertIn('Arctic Ocean model', warm['source'])

    def test_days_missing_from_a_mean_are_counted(self):
        self.serve(Service(lambda *place: None if place[4] in (date(2026, 12, 21), date(2026, 12, 22)) else 8.0))
        found = self.fill().json()['series'][0]
        self.assertEqual(found['spans'][0]['sub'], '8.0 to 8.0 · 5 of 7 days')

    def test_an_old_reading_says_its_day(self):
        self.fill()
        SeaDay.objects.update(read_on=TODAY - timedelta(days=3))
        notes = self.ask('history', **self.place).json()['series'][0]['notes']
        self.assertIn('Last read on 25.12.2026: Copernicus Marine has not answered since.', notes)

    def test_the_file_gives_each_day_with_its_source(self):
        self.fill()
        head, *lines = self.ask('history_csv', **self.place).content.decode().splitlines()
        self.assertEqual(head, 'day,quantity,value,unit,forecast,depth_m,cell_latitude,cell_longitude,product,doi,read_on')
        self.assertEqual(len(lines), history.BATCH)
        self.assertTrue(lines[-1].startswith('2027-01-05,temperature,5.5,°C,1,5.0,'), lines[-1])
        self.assertIn(PHYSICS, lines[-1])

    def test_copernicus_down_is_a_503_and_what_is_kept_is_still_read(self):
        self.fill()
        self.serve(Service(down=[PHYSICS]))
        history.wmts.facts.clear()
        self.assertEqual(self.fill().status_code, 503)
        self.assertEqual(self.ask('history', **self.place).status_code, 200)

    def test_reading_changes_nothing_and_filling_needs_a_post_and_the_right(self):
        self.assertEqual(self.client.get(reverse('seamap:history_fill'), self.place).status_code, 405)
        self.client.force_login(self.nobody)
        self.assertEqual(self.fill().status_code, 403)
        self.assertEqual(self.ask('history', **self.place).status_code, 403)
        self.assertEqual(self.ask('history_csv', **self.place).status_code, 403)
        self.assertEqual(SeaPlace.objects.count(), 0)
