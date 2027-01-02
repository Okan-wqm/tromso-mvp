"""Operations › Harvest in the new look (?ui=next): Harvested on the shared list page (farm/harvest/pages.py), with the
design's Per batch and Per site views, and the Harvest plan and Production plans tabs' lists (farm/harvest/lists.py),
each under the server's strip of the group's pages. On THE test world (core/test_world.py: world(), health_ops_world()
and harvest_ops_world(), clock at MOMENT) each page says everything its classic page says in three languages
(core.pagesays); Harvested's totals per batch and per site, under the classic table, are its two other views, so the
classic page is held to the three views together. The column titles of the classic header (Round weight, Book) are lines
above the table. A medicine withdrawal on a plan's day is said in the server's words and marks its row critical. The
props are kept for the browser test (frontend/test/prodrest.pages.ts)."""
import html
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from django.utils import translation
from django.utils.translation import gettext

from core.island_props import keep, props_of
from core.pagesays import unsaid
from core.test_world import MOMENT, harvest_ops_world, health_ops_world, world
from core.testing import FrozenClock

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')
ABBR = re.compile(r'<abbr title="([^"]*)">')


def twice(language):
    """The classic row's Edit or cancel and Delete say their words twice, as the link's title and its hidden text (a
    layout repeat: the new action says it once, as its name; Turkish "Sil" is short enough to be counted)."""
    with translation.override(language):
        return {gettext('Edit or cancel'), gettext('Delete')}


def shorter(old, language):
    """{what the classic plan lists say in a sentence: the same in the new row's few words}: a fast (its day stands in the plan's own
    row) and the end of a withdrawal (of the row's own batch, beside the chip "Withdrawal")."""
    said = {}
    lines = {' '.join(html.unescape(each).split()) for each in re.findall(r'>([^<>]+)<', old)}
    with translation.override(language):
        brief = gettext('Fast from %(start)s (%(asks)s)')
        fasts = [gettext('Fasting before the harvest of %(date)s: from %(start)s (%(asks)s).'),
                 gettext('Fasting before the transport of %(date)s: from %(start)s (%(asks)s).')]
        ends = [gettext('%(batch)s: medicine withdrawal, %(end)s'), '%(batch)s: %(end)s']
    for template, short in [*((fast, brief) for fast in fasts), *((end, '%(end)s') for end in ends)]:
        shape = re.compile(re.sub(r'%\\\((\w+)\\\)s', r'(?P<\1>.+?)', re.escape(template)))
        for line in lines:
            found = shape.fullmatch(line)
            if found and (short == brief or re.fullmatch(r'B-\d{4}-\d{3}', found['batch'])):
                said.setdefault(line, short % found.groupdict())
    return said


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class HarvestPagesNextTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        health_ops_world(cls.admin)
        harvest_ops_world(cls.admin)

    def setUp(self):
        self.client.force_login(self.admin)

    def pages(self, name, language='en', **query):
        from core.language import save_account_language
        save_account_language(self.admin, language)
        self.client.cookies['django_language'] = language
        url = reverse(name)
        old = self.client.get(url, {**query, 'ui': 'classic'}).content.decode()
        old = old.replace('ui%3Dclassic', 'ui%3Dnext').replace('ui=classic', 'ui=next')
        new = self.client.get(url, {**query, 'ui': 'next'}).content.decode()
        return old, new

    def test_harvested_says_everything_the_classic_page_says_in_its_three_views(self):
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                old, new = self.pages('farm:harvests', language)
                views = [props_of(new, 'list-page')] + [props_of(self.pages('farm:harvests', language, view=view)[1],
                                                                 'list-page') for view in ('batch', 'site')]
                self.assertTrue(views[0]['table']['rows'])
                # the abbreviations' titles are the columns' own explanations ("Round weight": "The live weight …"), the book's in
                # its words of today (core.pagesays.ANEW)
                self.assertEqual(unsaid(old, views, new_html=new), [])
                keep(f'harvest-harvested-{language}', {'island': 'list-page', 'props': views[0]})
                if language == 'en':
                    keep('harvest-harvested-batch-en', {'island': 'list-page', 'props': views[1]})
                titles = {html.unescape(each) for each in ABBR.findall(old)}
                self.assertEqual(len(titles), 2)
                explained = {part['text'].rstrip('.') for part in views[0]['how']['parts']}
                self.assertEqual((len(explained), len(titles & explained)), (2, 1))

    def test_the_plan_tabs_say_everything_their_classic_lists_say_in_three_languages(self):
        for key, name in (('plan', 'farm:handlingplanitem_list'), ('targets', 'farm:productionplan_list')):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=key, language=language):
                    old, new = self.pages(name, language)
                    props = props_of(new, 'list-page')
                    self.assertTrue(props['table']['rows'])
                    with translation.override(language):
                        # the batch is a line of the plan's unit; what came of a plan is said once there is something to say
                        by_design = {gettext('Batch'), gettext('Actual') + ': –'} if key == 'plan' else set()
                    self.assertEqual(unsaid(old, props, new_html=new, once=twice(language), ignore=by_design,
                                            said_as=shorter(old, language)), [])
                    self.assertIn('aria-label="Harvest pages"' if language == 'en' else 'class="ui-tabs"', new)
                    if language == 'en':
                        keep(f'harvest-{key}-en', {'island': 'list-page', 'props': props})

    def test_a_batchs_growth_plan_says_the_same_in_both_looks_in_three_languages(self):
        from farm.models import ProductionPlan, Tank
        plan, tank = ProductionPlan.objects.get(), Tank.objects.get(code='TT-01')
        url = reverse('farm:production_plan', args=[tank.pk, plan.batch.pk])
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                from core.language import save_account_language
                save_account_language(self.admin, language)
                self.client.cookies['django_language'] = language
                old = self.client.get(url, {'ui': 'classic'}).content.decode()
                old = old.replace('ui%3Dclassic', 'ui%3Dnext').replace('ui=classic', 'ui=next')
                new = self.client.get(url, {'ui': 'next'}).content.decode()
                props = props_of(new, 'list-page')
                self.assertTrue(props['sections'][0]['rows'])          # the stocking, a measured point
                self.assertEqual(unsaid(old, props, new_html=new), [])
                if language == 'en':
                    keep('harvest-growth-plan-en', {'island': 'list-page', 'props': props})

    def test_no_feeding_table_of_the_test_world_moves_with_the_interpolation(self):
        # Owner decision 9 (production plan, 2026-11-26): the test world's protocols are made smooth between their bands
        # (a new protocol's rule). How far do its estimates, rations and reach days move against the step they had?
        # Not at all: every table of the test world has one FCR and one SFR row in all its bands, and one value read
        # between its anchors is that value at every weight.
        from farm.feeding.growth import anchor
        from farm.feeding.ration import sfr_at
        from farm.feeding.read import tables
        from farm.models import FeedingProtocol
        found = tables(list(FeedingProtocol.all_objects.values_list('pk', flat=True)))
        self.assertGreaterEqual(len(found), 2)
        for table in found.values():
            self.assertEqual(len({table.fcr_of(band) for band in table.bands}), 1, table.protocol)
            for band in table.bands:
                for weight in (band.min_weight_g, anchor(band.min_weight_g, band.max_weight_g),
                               band.min_weight_g + 1):
                    self.assertEqual(table.fcr_at(weight), table.fcr_of(band))
                    self.assertEqual(table.uneaten_at(weight), 0)
                    for temperature in table.columns():
                        self.assertEqual(table.sfr_at(weight, temperature).value,
                                         sfr_at(band.cells, temperature).value)

    def test_a_withdrawal_on_a_plans_day_is_said_and_marks_the_row_critical(self):
        _old, new = self.pages('farm:handlingplanitem_list')
        rows = props_of(new, 'list-page')['table']['rows']
        harvest = next(row for row in rows if row['cells']['unit']['text'] == 'TM-01')
        self.assertEqual(harvest['status'], 'critical')
        self.assertIn({'kind': 'hold', 'text': 'Withdrawal'}, harvest['cells']['before']['chips'])
        # the cage has no temperature, so the medicine's degree-days give no end: the server says "end unknown", beside the chip
        before = harvest['cells']['before']
        self.assertEqual(before['sub'][:before.get('keep')], ['end unknown'])
        transport = next(row for row in rows if row['cells']['unit']['text'] == 'TT-01')
        self.assertEqual(transport['cells']['date']['chips'], [{'kind': 'warning', 'text': 'Overdue'}])
        _old, new = self.pages('farm:productionplan_list')
        rows = props_of(new, 'list-page')['table']['rows']
        cage = next(row for row in rows if row['cells']['unit']['text'] == 'TM-01')
        self.assertEqual(cage['status'], 'critical')
        # beside the batch, and with its earliest day in the row's fold-out
        batch = cage['cells']['batch']
        self.assertIn({'kind': 'hold', 'text': 'Withdrawal'}, batch['chips'])
        self.assertRegex(batch['sub'][0], r'^(harvest from |end unknown)')
        self.assertGreaterEqual(batch['keep'], 1)
        self.assertEqual(cage['cells']['withdrawal']['text'], batch['sub'][0])
        tank = next(row for row in rows if row['cells']['unit']['text'] == 'TT-01')
        self.assertEqual(tank['cells']['target']['text'], '250 g')
