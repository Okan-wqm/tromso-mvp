"""The end-to-end story of chapters 11 and 12a (docs/behaviour/11-harvest-plans.md, 12a-reports.md): the fish leaving
the farm, the reports that read the book and the plans ahead, walked through the real pages after chapters 0 to 10 on a
fresh database
(farm.tests.story_ch11_12, on farm.tests.story_ch09_10). Two walks: the story, and its pages read in both looks and the
three languages."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch11_12 import HarvestReportStory

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class HarvestReportStoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapters_11_to_12a(self):
        HarvestReportStory(self).through(12)

    def test_both_looks_and_three_languages(self):
        """After chapter 12a, in the classic look and the new one, in English, Norwegian and Turkish: Harvested, the
        harvest plan, the slaughter facilities, the regulatory reports, the planned-slaughter notice, the production plans,
        TT-01's growth plan and the feed plan drawn with what the walk left on them, and the menu's words for them."""
        story = HarvestReportStory(self).through(12)
        admin = story.facts['admin']
        pages = [(reverse('farm:harvests'), 'TT-01'), (reverse('farm:handlingplanitem_list'), 'TT-02'),
                 (reverse('farm:slaughterfacility_list'), 'M123'), (reverse('reports:report_list'), 'Test Slaughter AS'),
                 (reverse('reports:report_detail', args=[story.facts['slaughter_notice'].pk]), 'M123'),
                 (reverse('farm:productionplan_list'), 'TT-01'),
                 (reverse('farm:production_plan', args=[story.facts['tank'].pk, story.facts['batch'].pk]), 'TT-01'),
                 (reverse('inventory:feed_plan'), 'TG-3')]
        for language, words in (('en', ('Harvested', 'Harvest plan', 'Slaughter facilities', 'Regulatory reports',
                                        'Production plans', 'Feed plan')),
                                ('nb', ('Høstet', 'Høsteplan', 'Slakterier', 'Lovpålagte rapporter', 'Produksjonsplaner',
                                        'Fôrplan')),
                                ('tr', ('Hasat edilenler', 'Hasat planı', 'Kesimhaneler', 'Yasal raporlar',
                                        'Üretim planları', 'Yem planı'))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': pages[0][0]})
                for look in ('classic', 'next'):
                    for address, text in pages:
                        page = admin.get(address, {'ui': look})
                        # the new look's rows are the island's props (their words unescaped there), the menu is the
                        # page's
                        said = page.content.decode() + str((page.context or {}).get('props', ''))
                        for each in (text, *words):
                            self.assertIn(each, said, f'{language}, {look}, {address}: {each}')
