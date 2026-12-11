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
        WaterHealthStory(self).through(9)

    def test_both_looks_and_three_languages(self):
        """The meal board after chapter 9 in the classic look and the new one, in English, Norwegian and Turkish: TT-01's
        ration read at a temperature two days old, said in each language, and the menu's word for the water."""
        story = WaterHealthStory(self).through(9)
        admin = story.facts['admin']
        board = reverse('farm:meal_board')
        for language, stale, words in (
                ('en', 'Based on the temperature from 09.12.2026 08:00 (2 days old)', ('Water chemistry',)),
                ('nb', 'Basert på temperaturen fra 09.12.2026 08:00 (2 dager gammel)', ('Vannkjemi',)),
                ('tr', '09.12.2026 08:00 tarihli sıcaklığa göre (2 günlük)', ('Su kimyası',))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': board})
                for look in ('classic', 'next'):
                    page = admin.get(board, {'ui': look})
                    # the new look's rows are the island's props (their words unescaped there), the menu is the page's
                    said = page.content.decode() + str((page.context or {}).get('props', ''))
                    for text in (stale, 'TT-01', *words):
                        self.assertIn(text, said, f'{language}, {look}: {text}')
