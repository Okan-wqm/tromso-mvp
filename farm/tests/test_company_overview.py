"""Company › Overview's figures (config.company.overview): each block read by its area's own function, split per site from
the same rows, so the split adds up to the area's own totals; a block only for a person who may read its area."""
import json
import re
from decimal import Decimal as D
from html import unescape
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from alarms.models import Alarm, Source
from alarms.read import attention, attention_all
from config.company import overview
from config.company_props import _sites_said, overview_props
from core.ui import alarms_item, attention_said
from core.pagesays import unsaid
from core.testing import one_moment
from farm.stock.views import overview_tiles
from farm.water.views import overview as water_overview
from sensors.models.alarm import Severity

from ..models import ProductionDepartment, Site
from .helpers import role
from .test_stock import make_unit
from .test_water import WaterTestCase


def code_of(row):
    """A row of the Sites plate says its site's code first under the name."""
    return row['sub'].split(' · ')[0]


class CompanyFixture(WaterTestCase):
    """Bergen (two stocked units, a critical and a warning oxygen), Tromsø (one stocked cage), Alta (inactive, empty)."""

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.tromso = Site.objects.create(name='Tromsø', code='TR', altitude=D(0), timezone='UTC')
        self.cages = ProductionDepartment.objects.create(site=self.tromso, name='Cages', code='CG')
        self.m1 = make_unit('M-01', self.cages)
        self.empty = Site.objects.create(name='Alta', code='AL', altitude=D(0), timezone='UTC',
                                         status=Site.Status.INACTIVE)
        self.stock()
        self.stock(self.t2)
        self.stock(self.m1)
        self.limit('oxygen_mg_l', critical_low=6, warning_low=7)
        self.sample(self.mid1, oxygen_mg_l='5', temperature_c='10')
        self.sample(self.mid2, oxygen_mg_l='6.5', temperature_c='10')

    def rows(self, found):
        return {row['site'].code: row for row in found['sites']['rows']}


class CompanyOverviewTests(CompanyFixture):
    def test_the_split_per_site_adds_up_to_the_areas_own_totals(self):
        found = overview(self.admin)
        rows = self.rows(found)
        self.assertEqual((rows['BG']['units_stocked'], rows['TR']['units_stocked'], rows['AL']['units_stocked']), (2, 1, 0))
        tiles = {tile['key']: tile for tile in overview_tiles(self.admin)}
        self.assertEqual(sum(row['units_stocked'] for row in rows.values()), tiles['stocked']['count'])
        self.assertEqual(rows['AL']['biomass_kg'], 0)
        self.assertGreater(rows['BG']['biomass_kg'], rows['TR']['biomass_kg'])
        water = water_overview(self.admin)
        self.assertEqual(sum(row['water']['critical'] for row in rows.values()), water['critical'])
        self.assertEqual(sum(row['water']['warning'] for row in rows.values()), water['warning'])
        self.assertEqual((rows['BG']['water']['critical'], rows['BG']['water']['warning']), (1, 1))
        # M-01 has fish, no point of its own and no oxygen: critical (owner decision of 2026-11-23), counted on its site,
        # never as a point
        self.assertEqual((rows['TR']['water']['critical'], rows['TR']['water']['points'], rows['TR']['water']['silent']),
                         (1, 0, 1))
        self.assertEqual(rows['AL']['water'], {'critical': 0, 'warning': 0, 'points': 0, 'measured': 0, 'worst': None,
                                              'stale_since': None, 'silent': 0})

    def test_the_sites_are_counted_by_status_with_the_statuses_they_have(self):
        found = overview(self.admin)['sites']
        self.assertEqual(found['count'], 3)
        self.assertEqual(found['by_status'], [('active', 2), ('inactive', 1)])
        with translation.override('en'):
            sub = {tile['key']: tile for tile in overview_props(self.admin)['today']['tiles']}['sites']['sub']
        self.assertEqual(sub, '2 active · 1 inactive')
        for status in Site.Status.values:                        # every status has its counted sentence, each in its two numbers
            for language, count, said in (('nb', 1, 'aktiv'), ('nb', 2, 'aktive'), ('tr', 2, 'aktif')):
                with self.subTest(status=status, language=language), translation.override(language):
                    self.assertTrue(_sites_said(status, count).startswith(f'{count} '))
                    if status == 'active':
                        self.assertEqual(_sites_said(status, count), f'{count} {said}')

    def test_an_open_alarm_is_counted_on_its_site_and_by_severity(self):
        Alarm.objects.create(source=Source.WATER_LIMIT, point=self.mid1, parameter='oxygen_mg_l',
                             severity=Severity.CRITICAL, site=self.bergen, opened_at=timezone.now(),
                             summary='Dissolved oxygen 5 mg/L, below 6')
        moment = timezone.now()
        found = overview(self.admin, moment)
        # the tile and each site are the one reader's (alarms.read.attention), never a count of the overview's own
        farm, by_site = attention_all(moment)
        self.assertEqual(found['alarms']['attention'], farm)
        self.assertEqual(farm, attention(moment))
        self.assertEqual((found['alarms']['attention'].alarms, found['alarms']['attention'].alarms_critical), (1, 1))
        for row in found['sites']['rows']:
            self.assertEqual(row['attention'], by_site.get(row['site'].pk) or attention(moment, site=row['site']),
                             row['site'].code)
            self.assertEqual(row['attention'], attention(moment, site=row['site']), row['site'].code)
        self.assertEqual([row['attention'].alarms for row in found['sites']['rows']], [0, 1, 0])   # Alta, Bergen, Tromsø
        # Bergen's critical oxygen is a critical unit before its alarm is raised: the plate says so, in units
        self.assertGreaterEqual(found['alarms']['attention'].critical, 1)
        props = overview_props(self.admin, moment)
        tile = next(tile for tile in props['today']['tiles'] if tile['key'] == 'alarms')
        self.assertEqual((tile['figure'], tile['status'], tile['sub']), ('1', 'critical', '1 critical'))
        # one wording of an Attention (core.ui.attention_said): the strip says the alarms and the units' line, the plate Open alarms
        # the same units' line; the tile keeps to its one line, the alarms by severity
        farm = found['alarms']['attention']
        self.assertEqual(alarms_item(farm)['text'], ' · '.join(attention_said(farm)))
        units = props['alarms']['units']
        self.assertEqual((units['tone'], units['text']), ('critical', ' · '.join(attention_said(farm, alarms=False))))
        self.assertEqual(alarms_item(farm)['text'], f"1 open alarm · {units['text']}")
        self.assertIn('unit', units['text'])

    def test_a_critical_unit_with_no_alarm_raised_is_never_said_as_no_alarm_open(self):
        """Review F2: Bergen's oxygen is critical before its alarm is raised: the Open alarms plate says the units' line,
        never "No alarm is open." (Attention.quiet, the strip's rule)."""
        moment = timezone.now()
        props = overview_props(self.admin, moment)
        plate, farm = props['alarms'], overview(self.admin, moment)['alarms']['attention']
        self.assertEqual(farm.alarms, 0)
        self.assertFalse(farm.quiet)
        self.assertIsNone(plate['empty'])
        self.assertEqual(plate['units'], {'tone': 'critical', 'text': ' · '.join(attention_said(farm, alarms=False))})
        self.assertNotIn(str(_('No alarm is open.')), json.dumps(props, ensure_ascii=False))

    def test_an_alarm_opened_while_the_reading_is_cached_as_quiet_is_listed_never_hidden(self):
        """Review N1: the strip's reading is cached for a few seconds; an alarm opened in that time is in the live list the
        plate shows: the plate lists it and never says "No alarm is open." over it."""
        from unittest import mock

        from alarms.read import Attention
        Alarm.objects.create(source=Source.WATER_LIMIT, point=self.mid1, parameter='oxygen_mg_l',
                             severity=Severity.CRITICAL, site=self.bergen, opened_at=timezone.now(),
                             summary='Dissolved oxygen 5 mg/L, below 6')
        quiet = (Attention(), {})
        with mock.patch('alarms.read.attention_all', return_value=quiet),                 mock.patch('alarms.read.attention', return_value=Attention()):
            plate = overview_props(self.admin)['alarms']
        self.assertEqual(len(plate['rows']), 1)
        self.assertIsNone(plate['empty'])

    def test_a_sites_open_alarms_cell_says_its_units_line_whatever_its_water_chip(self):
        """Review N2: a row's edge is critical or warning for its units: the row says why, in its Open alarms cell, also
        when the water chip says a point's value or "Not measured"."""
        moment = timezone.now()
        found = {row['site'].code: row['attention'] for row in overview(self.admin, moment)['sites']['rows']}
        rows = {code_of(row): row for row in overview_props(self.admin, moment)['sites']['rows']}
        for code, row in rows.items():
            said = attention_said(found[code], alarms=False)
            if said:
                self.assertIn(' · '.join(said), row['alarms']['sub'] or '', code)
        self.assertTrue(any(attention_said(each, alarms=False) for each in found.values()), 'the fixture flags a unit')

    def test_a_site_row_says_one_judgement_of_its_water(self):
        """Review F5: the points' chip would say OK while the site's stocked units are flagged: the row says the units' line
        in the worst status instead, never "OK" beside a critical unit."""
        from alarms.read import Attention
        from config.company_props import _site_water
        fine = {'critical': 0, 'warning': 0, 'points': 1, 'measured': 1, 'worst': None, 'stale_since': None}
        moment = timezone.now()
        self.assertEqual(_site_water({'water': fine, 'attention': Attention()}, moment), {'kind': 'ok', 'text': 'OK'})
        flagged = Attention(critical=1, blind=1)
        self.assertEqual(_site_water({'water': fine, 'attention': flagged}, moment),
                         {'kind': 'critical', 'text': ' · '.join(attention_said(flagged, alarms=False))})
        self.assertEqual(_site_water({'water': fine, 'attention': Attention(blind=2)}, moment)['kind'], 'warning')

    def test_the_not_sent_line_is_the_classic_pages_test_without_a_place_that_is_not_here(self):
        from unittest import mock
        with mock.patch('alarms.read.connected', return_value={'push': False}):
            safety = overview_props(self.admin)['alarms']['safety']
        self.assertIn('Nothing is sent yet', safety)
        self.assertNotIn('below', safety)
        with mock.patch('alarms.read.connected', return_value={'push': True}):
            self.assertIsNone(overview_props(self.admin)['alarms']['safety'])

    def test_the_open_alarms_by_severity_hold_while_there_are_two_severities(self):
        """_alarm_counts says warnings as "alarms - critical": true only while an alarm is critical or a warning."""
        self.assertEqual({value for value, _label in Severity.choices}, {'critical', 'warning'})

    def test_a_farm_wide_alarm_counts_on_every_site_and_each_says_so(self):
        Alarm.objects.create(source=Source.SYSTEM, parameter='sensors_failed', severity=Severity.CRITICAL, site=None,
                             opened_at=timezone.now(), summary='The live water values (the sensors) cannot be read.')
        moment = timezone.now()
        rows = {code_of(row): row for row in overview_props(self.admin, moment)['sites']['rows']}
        for code in ('AL', 'BG', 'TR'):
            self.assertEqual(rows[code]['alarms']['figure'], '1', code)
            self.assertIn('1 of them for the whole farm', rows[code]['alarms']['sub'], code)

    def test_a_person_gets_only_the_blocks_of_the_areas_they_may_read(self):
        person = get_user_model().objects.create_user('sites-only', 'so@example.com')
        person.groups.add(role('Sites only', 'view_site'))
        found = overview(person)
        for name in ('alarms', 'people', 'reports', 'messages', 'feed', 'activity', 'knowledge'):
            self.assertIsNone(found[name], name)
        for row in found['sites']['rows']:
            self.assertEqual((row['units_stocked'], row['biomass_kg'], row['water'], row['attention']),
                             (None, None, None, None))
        nobody = get_user_model().objects.create_user('nobody', 'nb@example.com')
        self.assertIsNone(overview(nobody)['sites'])


MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-company-manifest.json')


def props_of(html, name):
    """The props block of the page's island `name` (json_script), as data."""
    found = re.search(r'<script id="island-' + name + r'-1" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(found.group(1)) if found else None


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class CompanyOverviewPageTests(CompanyFixture):
    """The page: the same board in both looks, drawn by the server in the classic one and by an island in the new one
    (?ui=next), which says all the classic page says (core.pagesays)."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_the_classic_page_is_the_classic_template_and_the_new_look_the_island(self):
        classic = self.client.get(reverse('home'), {'ui': 'classic'}).content.decode()
        self.assertNotIn('data-island="company"', classic)
        self.assertIn('data-block="today"', classic)
        page = self.client.get(reverse('home'), {'ui': 'next'}).content.decode()
        self.assertIn('data-island="company"', page)
        self.assertIsNotNone(props_of(page, 'company'))

    @one_moment()                     # the two looks rendered and compared on one moment (core.pagesays.clock_held)
    def test_the_new_look_says_everything_the_classic_page_says(self):
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                self.client.cookies['django_language'] = language
                old = self.client.get(reverse('home'), {'ui': 'classic'}).content.decode()
                new = self.client.get(reverse('home'), {'ui': 'next'}).content.decode()
                props = props_of(new, 'company')
                # a tile of the server repeats its figure as its title, and says its status with a colon before the label
                self.assertEqual(unsaid(old, props, new_html=new, once=set(re.findall(r'data-figure title="([^"]*)"', old)), said_as={
                    f'{tile["statusLabel"]}:': tile['statusLabel'] for tile in props['today']['tiles'] if tile.get('statusLabel')}), [])

    @one_moment()
    def test_the_classic_page_shows_every_figure_of_the_new_one(self):
        """FPG-8: the default look said "The company's figures will appear here", to everyone."""
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                self.client.cookies['django_language'] = language
                classic = self.client.get(reverse('home'), {'ui': 'classic'})
                board = props_of(self.client.get(reverse('home'), {'ui': 'next'}).content.decode(), 'company')
                words = re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', classic.content.decode())))
                self.assertEqual(re.findall(r'data-block="(\w+)"', classic.content.decode()),
                                 ['today', 'sites', 'alarms', 'people', 'upcoming', 'feed', 'messages', 'activity', 'knowledge'])
                said = [tile.get(key) for block in ('today', 'people') for tile in board[block]['tiles'] for key in ('label', 'figure', 'sub')]
                said += [row[key] for row in board['sites']['rows'] for key in ('name', 'sub', 'units', 'biomass', 'onSite')]
                said += [row['water']['text'] for row in board['sites']['rows'] if row['water']]
                said += [row['alarms'][key] for row in board['sites']['rows'] for key in ('figure', 'sub')]
                said += [item['text'] for item in board['upcoming']['items']] + [board['upcoming']['notSetUp']]
                said += [row[key] for row in board['feed']['rows'] for key in ('item', 'site', 'onHand', 'cover', 'note')]
                said += [entry['record'] for entry in board['activity']['entries']] + [board['alarms']['safety']]
                self.assertGreater(len(said), 40)
                self.assertEqual([each for each in said if each and re.sub(r'\s+', ' ', each) not in words], [])

    def test_who_may_read_none_of_it_is_told_so_in_both_looks(self):
        """FPG-8: the new look drew a heading and a time; the classic one promised figures."""
        person = get_user_model().objects.create_user('nobody', 'nobody@example.com')
        self.client.force_login(person)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('home'), {'ui': look}).content.decode()
                said = unescape(page) if look == 'classic' else props_of(page, 'company')['empty']['title']
                self.assertIn('Your role opens none of the company’s figures yet.', said)
        person.groups.add(role('Sites only, both looks', 'view_site'))
        for look in ('classic', 'next'):
            with self.subTest(look=look, role='sites'):
                self.assertNotContains(self.client.get(reverse('home'), {'ui': look}), 'opens none of the company')
        self.assertContains(self.client.get(reverse('home'), {'ui': 'classic'}), 'data-metric="sites"')

    def test_every_block_is_there_for_who_may_read_it(self):
        props = props_of(self.client.get(reverse('home'), {'ui': 'next'}).content.decode(), 'company')
        for name in ('sites', 'alarms', 'people', 'upcoming', 'feed', 'messages', 'activity', 'knowledge'):
            self.assertIsNotNone(props[name], name)
        rows = {code_of(row): row for row in props['sites']['rows']}
        self.assertEqual((rows['BG']['units'], rows['BG']['water']['kind'], rows['AL']['units']), ('2', 'critical', '0'))
        person = get_user_model().objects.create_user('sites-only-page', 'sop@example.com')
        person.groups.add(role('Sites only page', 'view_site'))
        self.client.force_login(person)
        props = props_of(self.client.get(reverse('home'), {'ui': 'next'}).content.decode(), 'company')
        for name in ('alarms', 'people', 'upcoming', 'feed', 'messages', 'activity', 'knowledge'):
            self.assertIsNone(props[name], name)
        self.assertEqual([tile['key'] for tile in props['today']['tiles']], ['sites'])


class WaterChipTests(CompanyFixture):
    """The site's water chip says the worst value as the Water page judges it (PointWater.worst_alert), not a count."""

    def test_the_worst_value_is_said_critical_before_warning(self):
        from config.company_props import overview_props
        from farm.water import parameters
        props = overview_props(self.admin)
        chips = {code_of(row): row['water'] for row in props['sites']['rows']}
        short = str(parameters.get('oxygen_mg_l').short)
        self.assertEqual(chips['BG']['kind'], 'critical')
        self.assertTrue(chips['BG']['text'].startswith(short), chips['BG'])
        self.assertIn('5', chips['BG']['text'])
        self.assertEqual(chips['AL'], {'kind': 'nodata', 'text': 'Not measured'})

    def chips_for(self, person):
        return {code_of(row): row['water'] for row in overview_props(person)['sites']['rows']}

    def reader_without_alarms(self):
        """A person who may read the sites, the stock and the water, but not the alarms (no backstop from the cards'
        ladder: the site's row has no `attention`)."""
        person = get_user_model().objects.create_user('water.reader', 'water.reader@example.com', 'x')
        person.groups.add(role('Water reader', 'view_site', 'view_stockoperation', 'view_watermeasurement'))
        return get_user_model().objects.get(pk=person.pk)

    def test_a_site_whose_unit_holds_fish_without_fresh_oxygen_is_critical_for_every_viewer(self):
        """Review 6, B2: M-01 holds fish, has no point of its own and no oxygen: its site's Water cell is critical, saying
        the oxygen has no recent data (owner decision of 2026-11-23), never "Not measured", with or without the Alarms
        right."""
        silent = {'kind': 'critical', 'text': 'O₂ (mg/L): no recent data'}
        self.assertEqual(self.chips_for(self.admin)['TR'], silent)
        self.assertEqual(self.chips_for(self.reader_without_alarms())['TR'], silent)

    def test_a_site_whose_oxygen_probe_stopped_beside_fresh_values_is_never_ok(self):
        """Review 6, B2: M-01's temperature is fresh, its oxygen a fine value grown old: no value is past a limit and none
        is merely stale as the point counts it (its status is the silence's critical), so the cell said "OK"."""
        self.sample(self.m1, hours=30, oxygen_mg_l='9')
        self.sample(self.m1, hours=1, temperature_c='10')
        silent = {'kind': 'critical', 'text': 'O₂ (mg/L): no recent data'}
        self.assertEqual(self.chips_for(self.admin)['TR'], silent)
        self.assertEqual(self.chips_for(self.reader_without_alarms())['TR'], silent)
        self.assertEqual(self.chips_for(self.admin)['BG']['kind'], 'critical')      # a value past its limit says itself

    def test_a_point_without_an_alert_says_nothing_worse_than_its_judgement(self):
        from farm.water.evaluate import Status
        from farm.water.read import latest
        water = latest([self.mid2])[self.mid2.pk]
        reading, judged, old = water.worst_alert
        self.assertEqual((reading.code, judged, old), ('oxygen_mg_l', Status.WARNING, False))
        self.assertIsNone(latest([self.loop])[self.loop.pk].worst_alert)


class UpcomingDutiesTests(SimpleTestCase):
    """The new look's home page lists an annual duty outside the system by its code (reports.duties.Duty has no pk): it
    raised a server error for every company with a duty due or overdue (found by the new look's coverage walk)."""

    def test_a_duty_line_is_keyed_by_its_code(self):
        from datetime import date
        from types import SimpleNamespace

        from config.company_props import upcoming_props
        from reports import duties
        duty = next(each for each in duties.DUTIES if each.recordable)
        line = duties.DutyLine(duty, SimpleNamespace(pk='s1', name='Test Site North'), 2026, date(2026, 12, 31),
                               duties.OVERDUE)
        props = upcoming_props({'duties': [line], 'rows': [], 'duties_url': '/reports/duties/', 'url': '/reports/',
                                'more': 0, 'overdue': 1, 'not_set_up': []})
        self.assertEqual(props['items'][0]['key'], f'duty-{duty.code}-s1-2026')
        self.assertEqual(props['items'][0]['status'], 'critical')
