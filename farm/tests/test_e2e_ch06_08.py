"""The end-to-end story of chapters 6 to 8 (docs/behaviour/06-protocols-profiles-fasting.md, 07-batches-stock.md,
08-feeding.md): the feeding tables, the fish and their feeding, walked through the real pages after chapters 0 to 5 on a
fresh database (farm.tests.story_ch06_08, on farm.tests.story_ch04_05)."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings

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
