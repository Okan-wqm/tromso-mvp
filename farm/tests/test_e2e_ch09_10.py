"""The end-to-end story of chapters 9 and 10 (docs/behaviour/09-water-chemistry.md, 10-health.md): the water and the
fish's health, walked through the real pages after chapters 0 to 8 on a fresh database (farm.tests.story_ch09_10, on
farm.tests.story_ch06_08). Two walks: the story, and its pages read in both looks and the three languages."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch09_10 import WaterHealthStory

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class WaterHealthStoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapters_09_to_10(self):
        WaterHealthStory(self).through(10)

    def test_both_looks_and_three_languages(self):
        """After chapter 10, in the classic look and the new one, in English, Norwegian and Turkish: the meal board's
        ration read at TT-01's temperature of three days before, and the Treatments list's withdrawal of the bath, each
        said in its language, with the menu's words for the water and the treatments."""
        story = WaterHealthStory(self).through(10)
        admin = story.facts['admin']
        board, treatments = reverse('farm:meal_board'), reverse('farm:treatments')
        for language, stale, held, words in (
                ('en', 'Based on the temperature from 09.12.2026 08:00 (3 days old)',
                 'until about 28.12.2026 (harvest from about 29.12.2026)', ('Water chemistry', 'Treatments')),
                ('nb', 'Basert på temperaturen fra 09.12.2026 08:00 (3 dager gammel)',
                 'til og med omtrent 28.12.2026 (høsting fra omtrent 29.12.2026)', ('Vannkjemi', 'Behandlinger')),
                ('tr', '09.12.2026 08:00 tarihli sıcaklığa göre (3 günlük)',
                 'yaklaşık 28.12.2026 tarihine kadar (hasat yaklaşık 29.12.2026 tarihinden itibaren)',
                 ('Su kimyası', 'Tedaviler'))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': board})
                for look in ('classic', 'next'):
                    for address, text in ((board, stale), (treatments, held)):
                        page = admin.get(address, {'ui': look})
                        # the new look's rows are the island's props (their words unescaped there), the menu is the
                        # page's
                        said = page.content.decode() + str((page.context or {}).get('props', ''))
                        for each in (text, 'TT-01', *words):
                            self.assertIn(each, said, f'{language}, {look}, {address}: {each}')
