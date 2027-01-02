"""The end-to-end story of chapters 6 to 8 (docs/behaviour/06-protocols-profiles-fasting.md, 07-batches-stock.md,
08-feeding.md): the feeding tables, the fish and their feeding, walked through the real pages after chapters 0 to 5 on a
fresh database (farm.tests.story_ch06_08, on farm.tests.story_ch04_05). Two walks: the story, and its meal board read in
both looks and the three languages."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch06_08 import FeedingStory

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class FeedingStoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapters_06_to_08(self):
        FeedingStory(self).through(8)

    def test_both_looks_and_three_languages(self):
        """The meal board of chapter 8 in the classic look and the new one, in English, Norwegian and Turkish: TT-02's
        fast that starts at 12:00 said in each language, and the menu's words of chapters 6 to 8."""
        story = FeedingStory(self).through(8)
        admin = story.facts['admin']
        board = reverse('farm:meal_board')
        for language, until, words in (
                ('en', 'Feed until 12:00', ('Meal board', 'Feeding protocols', 'Production units')),
                ('nb', 'Fôr til kl. 12:00', ('Måltidstavle', 'Fôringsprotokoller', 'Produksjonsenheter')),
                ('tr', 'Yemleme bitişi: 12:00', ('Öğün panosu', 'Yemleme protokolleri', 'Üretim birimleri'))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': board})
                for look in ('classic', 'next'):
                    page = admin.get(board, {'ui': look})
                    # the new look's rows are the island's props (their words unescaped there), the menu is the page's
                    said = page.content.decode() + str((page.context or {}).get('props', ''))
                    for text in (until, 'TT-02', *words):
                        self.assertIn(text, said, f'{language}, {look}: {text}')
