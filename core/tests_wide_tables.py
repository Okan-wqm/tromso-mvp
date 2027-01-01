"""The lists whose table has more to say than an office screen of 1280 px has room for (966 px beside the menu), kept as each
look draws them in English, Norwegian and Turkish for the browser test that measures them there (frontend/test/prodrest.pages.ts,
"an office screen"), each with the headers of the columns a person decides on: the dead, the water, the alarms, the withdrawal,
the last feeding, the status. The rest of such a row is said as small lines under its cells (core.listprops.named), in both looks.

On THE test world with its feeding, health and harvest, and a week of deaths; read six weeks later, so the widest words stand
on the pages too: a stale value with its age, "Weigh now", a plan that is overdue."""
import datetime
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from core.island_props import keep, props_of
from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, world
from core.testing import CLOCK, FrozenClock, LookPages

TESTDATA = Path(__file__).resolve().parent / 'testdata'
# the built islands' lists of the tests: the company overview's, and the others'
MANIFESTS = {'company': str(TESTDATA / 'islands-company-manifest.json'), 'list-page': str(TESTDATA / 'islands-prodrest-manifest.json')}
MAIN = re.compile(r'<main.*?</main>', re.S)
LATER = MOMENT + datetime.timedelta(days=42)

# {page: (route, its island (None: the server draws the new look's page too), the headers that must stand in sight (none: the page
# has no table, its rows are cards))}
PAGES = {
    'overview': ('home', 'company', ('Water', 'Open alarms', 'On site now', 'Days of cover')),
    'meal-board': ('farm:meal_board', 'list-page', ('Next meal', 'Ration', 'Batch', 'Water', 'Protocol')),
    'units': ('farm:production_units', 'list-page', ('Fish', 'Dead fish', 'Density · capacity', 'Temp. (°C)', 'O₂ (mg/L)', 'Last fed')),
    'feedings': ('farm:feeding_records', 'list-page', ('Feed', 'Feed given', 'Recorded by', 'Notes')),
    'harvested': ('farm:harvests', 'list-page', ('Difference', 'Unaccounted loss', 'Slaughter facility', 'Notes')),
    'harvest-plan': ('farm:handlingplanitem_list', 'list-page', ('Planned', 'Status', 'Before handling')),
    'targets': ('farm:productionplan_list', 'list-page', ('Target weight', 'Last fed', 'Medicine withdrawal')),
    'treatments': ('farm:treatments', 'list-page', ('Batches and withdrawal', 'Recorded by')),
    'tanks': ('farm:tank_list', 'list-page', ('System', 'Water type', 'Status')),
    'tasks': ('tasks:task_list', None, ('Status',)),
    'equipment': ('farm:equipment_list', 'list-page', ('Status',)),
    'systems': ('farm:system_list', 'list-page', ('Status',)),
    'questions': ('reports:openquestion_list', 'list-page', ('Status', 'Answer')),
    'users': ('core:user_list', 'list-page', ('Username', 'Roles', 'Status')),
    'severity': ('alarms:severitypolicy_list', 'list-page', ()),
}


class WideTableTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        from farm.models import Tank
        from farm.stock import read, services
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, Client())
        feeding_ops_world(cls.signed_in)
        health_ops_world(cls.signed_in)
        harvest_ops_world(cls.signed_in)
        tank = Tank.objects.get(code='TT-01')
        batch = read.stock_of([tank])[tank.pk].batches[0]
        with mock.patch(CLOCK, return_value=LATER):
            for ago, count in enumerate((12, 3, 25, 7, 31, 14, 40)):
                services.record_mortality(cls.signed_in, unit=tank, batch=batch, count=count, cause='disease',
                                          day=(LATER - datetime.timedelta(days=ago)).date())

    def test_each_is_kept_in_both_looks_with_the_columns_a_person_decides_on(self):
        with mock.patch(CLOCK, return_value=LATER):
            self.client.force_login(self.signed_in)
            for page, (route, island, sight) in PAGES.items():
                for language in ('en', 'nb', 'tr'):
                    with self.subTest(page=page, language=language):
                        with override_settings(ISLANDS_MANIFEST=MANIFESTS[island or 'list-page']):
                            old, new = self.look_pages(reverse(route), language=language)
                        with translation.override(language):
                            heads = [translation.gettext(each) for each in sight]
                            # without the compiled catalogs every page is the English one, and the widths say nothing
                            self.assertEqual(translation.gettext('Last fed') == 'Last fed', language == 'en', 'compile_catalogs')
                        drawn = {'island': island, 'props': props_of(new, island)} if island else {'html': MAIN.search(new).group(0)}
                        classic = {'look': 'classic', 'html': MAIN.search(old).group(0)}
                        keep(f'wide-{page}-next-{language}', {**drawn, 'sight': heads})
                        keep(f'wide-{page}-classic-{language}', {**classic, 'sight': heads})
                        for head in heads:
                            self.assertIn(head, str(drawn), head)
                            self.assertIn(head, classic['html'], head)

    def test_how_many_fish_stand_in_a_unit_is_a_figure_of_its_own(self):
        """The count is what a farmer reads first on Production units: the Fish cell's own figure, never a small line; the weight,
        the biomass and the survival stand under it."""
        from farm.models import Tank
        from farm.stock.read import stock_of
        from farm.templatetags.stock import fish
        with mock.patch(CLOCK, return_value=LATER), override_settings(ISLANDS_MANIFEST=MANIFESTS['list-page']):
            self.client.force_login(self.signed_in)
            old, new = self.look_pages(reverse('farm:production_units'), language='en')
            tank = Tank.objects.get(code='TT-01')
            count = fish(stock_of([tank])[tank.pk].count)
        [cells] = [row['cells'] for row in props_of(new, 'list-page')['table']['rows'] if row['cells']['unit']['text'] == 'TT-01']
        self.assertEqual(cells['fish']['text'], count)
        self.assertEqual([line.split(':')[0] for line in cells['fish']['sub'][:3]], ['Avg. weight', 'Biomass', 'Survival here'])
        self.assertNotIn(count, str(cells['batch']))
        self.assertRegex(old, rf'<td class="num">\s*{re.escape(count)}\s*<span class="ui-sub">Avg. weight')
