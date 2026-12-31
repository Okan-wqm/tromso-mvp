"""Every figure of Production › Overview opens the rows it counted (the owner's suggestions, D1): the list behind a tile
holds exactly as many rows as the tile said, and a tile that is a sum opens the list that adds up to it. The water tiles
opened the whole Water page, both task tiles Tasks › Today, and every status of the systems the whole list of systems.
Walked in both looks over all the tiles there are: a new tile without a reader here is red."""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of
from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, stale_water_world, world
from core.testing import FrozenClock
from farm.models import Equipment, ProductionDepartment, Site, System, Tank
from farm.templatetags.stock import fish, tonnes
from farm.water import services as water

from .helpers import point_of
from .test_production_overview_next import MANIFEST


def rows_shown(page):
    """The rows of the list a page shows: the new look's list page, else the table drawn by the server."""
    html = page.content.decode()
    if 'data-island="list-page"' in html:
        props = props_of(html, 'list-page')
        assert not props['pager'], 'the list goes on, on another page'
        return len(props['table']['rows'])
    body = re.search(r'<tbody>(.*?)</tbody>', html, re.S)
    return len(re.findall(r'<tr[ >]', body.group(1))) if body else 0


def stock_of(page):
    return [row['stock'] for row in page.context['rows'] if row['stock']]


# What the opened page shows, as the tile's figure says it. The reports' tile counts the due list and the duties outside
# this system, two lists of its page.
SHOWN = {
    'stock-fish': lambda page: fish(sum(stock.count for stock in stock_of(page))),
    'stock-biomass': lambda page: tonnes(page.context['biomass']),
    'feed-today': lambda page: tonnes(page.context['kilos']),
    'feed-week': lambda page: tonnes(page.context['kilos']),
    'reports-due': lambda page: str(len(page.context['due']) + len(page.context['duty_lines'])),
}


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class OverviewTilesTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        stale_water_world(cls.admin)
        feeding_ops_world(cls.admin)
        health_ops_world(cls.admin)
        harvest_ops_world(cls.admin)
        north, hall = Site.objects.get(code='TSN'), ProductionDepartment.objects.get(code='THA')
        for code, status in (('TL8', 'maintenance'), ('TL9', 'offline')):
            System.objects.create(name=f'Test Loop {code}', code=code, site=north, production_department=hall, status=status)
        water.record(cls.admin, point=point_of(Tank.objects.get(code='TT-02')), measured_at=MOMENT - timedelta(hours=1),
                     source='manual', values={'oxygen_mg_l': Decimal('6.5')}, notes='')              # a warning
        Site.objects.update(reports_from=MOMENT.date() - timedelta(days=60))                        # so that they owe reports

    def setUp(self):
        self.client.force_login(self.admin)

    def tiles(self, look):
        """{key: (figure, address)} of every figure of the overview that is a link."""
        html = self.client.get(reverse('production_home'), {'ui': look}).content.decode()
        if look == 'next':
            props = props_of(html, 'production')
            groups = [props['today'], props['farm'], *props['farm']['groups']]
            return {tile['key']: (tile['figure'], tile['href']) for group in groups for tile in group['tiles']}
        cards = re.findall(r'<a [^>]*href="([^"]*)"[^>]*data-metric="([^"]*)"[^>]*>(.*?)</a>', html, re.S)
        return {key: (re.search(r'data-figure[^>]*>([^<]*)<', card).group(1).strip(), href.replace('&amp;', '&'))
                for href, key, card in cards}

    def test_every_tile_opens_the_rows_it_counted_in_both_looks(self):
        self.assertTrue(Equipment.objects.exists())
        self.assertTrue(Tank.objects.exists())
        for look in ('classic', 'next'):
            tiles = self.tiles(look)
            # what the world must hold for the walk to say anything: some of each, and more in the list than one status
            for key in ('stock-stocked', 'water-critical', 'water-warning', 'tasks-due_today', 'tasks-overdue', 'reports-due',
                        'system-operational', 'system-maintenance', 'system-offline', 'farm-equipment'):
                with self.subTest(look=look, tile=key, asked='some'):
                    self.assertNotEqual(tiles[key][0], '0')
            for key, (figure, href) in tiles.items():
                with self.subTest(look=look, tile=key, href=href):
                    page = self.client.get(href + ('&' if '?' in href else '?') + f'ui={look}')
                    self.assertEqual(page.status_code, 200)
                    shown = SHOWN[key](page) if key in SHOWN else str(rows_shown(page))
                    self.assertEqual(shown, figure)

    def test_an_empty_answer_says_that_the_filter_is_why(self):
        for look in ('classic', 'next'):
            for url, said in ((reverse('farm:system_list') + '?status=construction', 'No systems match these filters'),
                              (reverse('tasks:task_list') + '?due=overdue&category=feeding', 'No task matches these filters.')):
                with self.subTest(look=look, url=url):
                    self.assertContains(self.client.get(f'{url}&ui={look}'), said)
