"""The kept history of a site's temperature and oxygen (seamap/history.py, `manage.py sea_history`, the page's plate): what is
asked of Copernicus and what is not, what a day kept says, and what the rations read of it."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from core.models import AuditLog
from farm.models import Site
from seamap import client, history
from seamap.management.commands import sea_history
from seamap.models import SeaDay, SeaPlace

from .service import TODAY, Service, ServiceMixin
from .test_views import SeaMapCase

PHYSICS, SHELF = 'ARCTIC_ANALYSISFORECAST_PHY_002_001', 'NWSHELF_ANALYSISFORECAST_PHY_004_013'


def degrees(_product, _variable, _latitude, _longitude, day, _depth):
    """A temperature (°C) or an oxygen (mmol/m³) that tells its day."""
    return 5 + day.day / 10


class Shaky(Service):
    """A temperature of 20.12.2026 never arrives."""

    def GetFeatureInfo(self, path, query):
        if query['time'].startswith('2026-12-20') and 'thetao' in query['LAYER']:
            raise client.Unavailable('timeout')
        return super().GetFeatureInfo(path, query)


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
        found = history.temperatures([self.site], TODAY - timedelta(days=30), TODAY)[self.site.pk]
        self.assertNotIn(hole, found.days)
        self.assertEqual((found.days[TODAY], found.depth_m, found.unread), ((Decimal('7.8'), TODAY), Decimal('5'), False))
        self.assertLess(found.km, 1)

    def test_a_day_that_does_not_arrive_is_left_to_read_not_empty(self):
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
        found = history.temperatures([self.site], TODAY, TODAY)[self.site.pk]
        self.assertEqual(found.days[TODAY + timedelta(days=1)], (Decimal('7.9'), TODAY))        # its forecast, with its day

    def test_a_moved_site_and_another_depth_are_read_anew_and_never_fed_by_the_old_place(self):
        self.fill()
        for change in ({'latitude': '70.4'}, {'sea_depth_m': 20}):
            Site.objects.filter(pk=self.site.pk).update(**change)
            self.site.refresh_from_db()
            found = history.temperatures([self.site], TODAY, TODAY)[self.site.pk]
            self.assertEqual((found.days, found.unread), ({}, True), change)
            self.assertEqual(history.kept(self.site, 'temperature', TODAY).days, {}, change)
            self.fill()
            self.assertIn(TODAY, history.temperatures([self.site], TODAY, TODAY)[self.site.pk].days, change)
        self.assertEqual(SeaPlace.objects.count(), 1)
        self.assertEqual(SeaPlace.objects.get().level, '-20')

    def fed(self, today):
        """How many days of the last hundred the rations have, and today's figure."""
        found = history.temperatures([self.site], today - timedelta(days=100), today)[self.site.pk].days
        return len([day for day in found if day <= today]), found[today][0]

    def test_a_new_version_of_the_product_is_read_beside_the_old_and_takes_over_whole(self):
        self.fill()
        old = SeaPlace.objects.get().dataset
        self.serve(Service(lambda *_place: 9.0, versions=('202611', '202703')))
        history.wmts.facts.clear()
        tomorrow, parts = TODAY + timedelta(days=1), 0
        while history.fill(self.site, 'temperature', tomorrow):
            parts += 1
            self.assertEqual(self.fed(tomorrow)[0], 101)                    # never fewer days than before
            self.assertEqual(SeaPlace.objects.get(coming=False).dataset, old)
        self.assertGreater(parts, 5)
        place = SeaPlace.objects.get()
        self.assertEqual((place.dataset, place.coming), (old.replace('202611', '202703'), False))
        self.assertEqual({row.value for row in history.kept(self.site, 'temperature', TODAY).days.values()}, {9.0})
        entry = AuditLog.objects.get(entity_id=str(self.site.pk))
        self.assertEqual(entry.user_name, 'system')
        before, after = entry.changes['Sea data read from']
        self.assertIn('202611', before)
        self.assertIn('202703', after)
        self.assertEqual(history.left(self.site, 'temperature', tomorrow), 0)

    def test_a_new_version_takes_over_at_once_when_the_old_one_no_longer_has_today(self):
        self.fill()
        self.serve(Service(lambda *_place: 9.0, versions=('202703',)))      # the old one is gone from Copernicus
        history.wmts.facts.clear()
        later = TODAY + timedelta(days=8)
        history.fill(self.site, 'temperature', later - timedelta(days=1))
        self.assertIn('202611', SeaPlace.objects.get(coming=False).dataset)  # its forecast of that day still feeds
        self.serve(Service(lambda *_place: 9.0, versions=('202703',), spans={PHYSICS: ('2024-10-26', '2027-01-20')}))
        history.wmts.facts.clear()
        history.fill(self.site, 'temperature', later + timedelta(days=1))
        self.assertIn('202703', SeaPlace.objects.get().dataset)
        self.assertEqual(self.fed(later + timedelta(days=1))[1], Decimal('9'))

    def west(self):
        """A site off western Norway, where two models reach: 9 °C in the finer (Shelf), 6 °C in the other (Arctic)."""
        self.site = site('W', latitude='61.0', longitude='4.0')
        self.water = lambda product, *_place: 9.0 if product == SHELF else 6.0

    def values(self):
        return set(SeaDay.objects.values_list('value', flat=True))

    def test_a_failing_product_never_moves_a_site_to_another_model(self):
        self.west()
        for name, broken in {'down': {'down': [SHELF]}, 'one lost question': {'loses': lambda number: number == 1},
                             'refused': {'refuses': True}}.items():
            with self.subTest(name):                    # looked for the first time
                self.serve(Service(self.water, **broken))
                history.wmts.facts.clear()
                with self.assertRaises(client.Unavailable):
                    history.fill(self.site, 'temperature', TODAY)
                self.assertFalse(SeaPlace.objects.exists())
        self.serve(Service(self.water))
        history.wmts.facts.clear()
        self.fill()
        self.assertEqual(self.values(), {9.0})
        tomorrow = TODAY + timedelta(days=1)
        for name, broken in {'down': {'down': [SHELF]}, 'lacks today': {'spans': {SHELF: ('2024-10-26', '2026-12-28')}},
                             'one lost question': {'loses': lambda number: number == 1}}.items():
            with self.subTest(name):                    # and the next day, with its history kept
                self.serve(Service(self.water, **broken))
                history.wmts.facts.clear()
                try:
                    history.fill(self.site, 'temperature', tomorrow)
                except client.Unavailable:
                    pass
                self.assertIn(SHELF, SeaPlace.objects.get().dataset)
                self.assertEqual(self.values(), {9.0})

    def test_a_product_that_lacks_today_is_waited_for_on_an_earlier_day(self):
        self.west()
        self.serve(Service(lambda product, _variable, _lat, _lon, day, _depth: None if product == SHELF and day > date(2026, 11, 20)
                           else 9.0 if product == SHELF else 6.0))
        self.fill()
        self.assertIn(SHELF, SeaPlace.objects.get().dataset)
        self.assertEqual(self.values(), {9.0, None})

    def test_a_refused_question_is_no_empty_day(self):
        self.serve(Service(degrees))
        history.fill(self.site, 'temperature', TODAY)
        self.serve(Service(degrees, refuses=True))
        history.wmts.facts.clear()
        with self.assertRaises(client.Unavailable):
            history.fill(self.site, 'temperature', TODAY)
        self.assertFalse(SeaDay.objects.filter(value=None).exists())
        self.serve(Service(degrees))
        history.wmts.facts.clear()
        self.fill()
        self.assertEqual(SeaDay.objects.exclude(value=None).count(), 739)

    def test_an_empty_answer_takes_no_figure_away(self):
        self.fill()
        self.serve(Service(lambda *place: None if place[4] >= date(2026, 12, 20) else degrees(*place)))
        history.wmts.facts.clear()
        tomorrow = TODAY + timedelta(days=1)
        self.fill(tomorrow)
        self.assertFalse(SeaDay.objects.filter(value=None).exists())
        found = SeaDay.objects.get(day=tomorrow)
        self.assertEqual((found.value, found.read_on), (7.9, TODAY))        # what it said, on the day it said it
        self.assertEqual(history.left(self.site, 'temperature', tomorrow), 0)

    def test_a_files_filler_is_no_temperature(self):
        self.serve(Service(lambda *place: -32767.0 if place[4] == TODAY else degrees(*place)))
        with self.assertLogs('seamap.wmts', 'ERROR'):
            self.fill()
        self.assertIsNone(SeaDay.objects.get(day=TODAY).value)

    def test_the_cell_found_is_the_cell_read(self):
        """A cell with land to the south and the north of it: read half a cell off, all of its days were empty (Ona, 62.91° N)."""
        side = (.0625, .16)
        row = round(69.9 / side[0])
        self.serve(Service(lambda _p, _v, latitude, *_rest: 8.5 if round(latitude / side[0]) == row else None, cell=side))
        self.fill()
        self.assertEqual(set(SeaDay.objects.values_list('value', flat=True)), {8.5})
        self.assertEqual(round(float(SeaPlace.objects.get().latitude) / side[0]), row)

    def test_the_farm_says_how_far_its_sea_may_be(self):
        self.serve(Service(lambda _product, _variable, _lat, longitude, _day, _depth: 8.0 if longitude < 16.3 else None))
        self.fill()
        place = SeaPlace.objects.get()
        self.assertGreater(history.km_away(self.site, place), 10)
        Site.objects.filter(pk=self.site.pk).update(sea_reach_km=5)
        self.site.refresh_from_db()
        self.fill()
        self.assertEqual(SeaPlace.objects.get().reason, 'no_sea')
        self.assertEqual(history.temperatures([self.site], TODAY, TODAY), {})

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
        clock = mock.Mock(monotonic=mock.Mock(side_effect=[0, 1, 99]))
        with mock.patch.object(sea_history, 'time', clock), mock.patch.object(history, 'monotonic', return_value=1):
            self.assertIn('the time is up', self.run_it(budget=10))
        self.assertEqual(SeaDay.objects.count(), history.BATCH)
        self.run_it()
        self.assertEqual(history.left(found, 'oxygen', TODAY), 0)
        SeaDay.objects.all().delete()
        SeaPlace.objects.update(complete_on=None)
        with mock.patch.object(history, 'monotonic', return_value=99):      # it ends inside a part too
            self.assertEqual(history.fill(found, 'temperature', TODAY, ends=10), 739)
        self.assertEqual(SeaDay.objects.count(), 0)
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
        self.serve(Service(down=[PHYSICS, 'ARCTIC_ANALYSISFORECAST_BGC_002_004']))
        history.wmts.facts.clear()
        self.assertEqual(self.fill().status_code, 503)
        self.assertEqual(self.ask('history', **self.place).status_code, 200)

    def test_a_day_that_never_arrives_does_not_hold_up_the_oxygen(self):
        self.serve(Service(degrees))
        for _part in range(9):
            self.fill()
        SeaDay.objects.filter(day=date(2026, 12, 20)).delete()
        SeaPlace.objects.update(complete_on=None)
        self.serve(Shaky(degrees))
        history.wmts.facts.clear()
        for _part in range(12):
            found = self.fill()
            self.assertEqual(found.status_code, 200)
            if found.json()['left'] == 1:
                break
        self.assertEqual(found.json()['left'], 1)
        self.assertEqual(self.fill().status_code, 503)                  # only the lost day is left, and it is said

    def test_a_history_is_kept_for_open_sea_cage_sites_only(self):
        for change in ({'type': Site.Type.LAND_BASED}, {'type': Site.Type.SEA_CAGE, 'status': Site.Status.CLOSED}):
            Site.objects.filter(pk=self.troms.pk).update(**change)
            self.assertEqual(self.fill().status_code, 400, change)
            self.assertEqual(self.ask('history', **self.place).status_code, 400, change)
        self.assertEqual(SeaPlace.objects.count(), 0)

    def test_reading_changes_nothing_and_filling_needs_a_post_and_the_right(self):
        self.assertEqual(self.client.get(reverse('seamap:history_fill'), self.place).status_code, 405)
        self.client.force_login(self.nobody)
        self.assertEqual(self.fill().status_code, 403)
        self.assertEqual(self.ask('history', **self.place).status_code, 403)
        self.assertEqual(self.ask('history_csv', **self.place).status_code, 403)
        self.assertEqual(SeaPlace.objects.count(), 0)
