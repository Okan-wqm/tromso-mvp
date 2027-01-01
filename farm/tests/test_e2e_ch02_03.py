"""The end-to-end story of chapters 2 and 3 (docs/behaviour/02-sites-systems-units.md, 03-equipment-maintenance.md): the
farm's structure and its equipment, walked through the real pages after chapters 0 and 1 on a fresh database
(farm.tests.story_ch02_03, on core.tests_e2e_story). Two walks only: the story, and the same story read in both looks and
the three languages."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch02_03 import FarmStory

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class FarmStoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapters_02_and_03(self):
        FarmStory(self).through(3)

    def test_both_looks_and_three_languages(self):
        """The lists of chapters 2 and 3 in the classic look and the new one, and the words that matter in English,
        Norwegian and Turkish: the same rows in both looks."""
        story = FarmStory(self).through(3)
        f = story.facts
        admin = f['admin']
        units = reverse('farm:tank_list')
        classic = admin.get(units, {'ui': 'classic'})
        self.assertEqual(sorted(unit.code for unit in classic.context['objects']), ['TC-01', 'TD-01', 'TP-01', 'TT-01'])
        new = admin.get(units, {'ui': 'next'})
        self.assertTemplateUsed(new, 'crud/list_next.html')
        rows = {row['cells']['unit']['sub'][0]: row['cells'] for row in new.context['props']['table']['rows']}
        self.assertEqual(sorted(rows), ['TC-01', 'TD-01', 'TP-01', 'TT-01'])
        # TT-01's computed values as the list writes them (floatformat -2g): 18.850 → 18.85, 15.080 → 15.08, 754.00 → 754
        tt = rows['TT-01']
        self.assertEqual((tt['volume']['text'], tt['volume']['sub'], tt['biomass']['text']),
                         ('18.85', ['Water volume (m³): 15.08'], '754'))
        equipment = admin.get(reverse('farm:equipment_list'), {'ui': 'next'})
        # a part is listed under its parent and says whose part it is
        subs = sorted(row['cells']['equipment']['sub'][0] for row in equipment.context['props']['table']['rows'])
        self.assertEqual(subs, ['TFD-1', 'TMP-1', 'TPM-1 · part of TMP-1'])
        admin.get(units, {'ui': 'classic'})
        # the menu's words in each language, on the units' page, in both looks
        for language, words in (('en', ('Equipment', 'Sampling points', 'Production departments')),
                                 ('nb', ('Utstyr', 'Prøvepunkter', 'Produksjonsavdelinger')),
                                 ('tr', ('Ekipman', 'Numune noktaları', 'Üretim departmanları'))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': units})
                for look in ('classic', 'next'):
                    page = admin.get(units, {'ui': look})
                    for word in words:
                        self.assertContains(page, word)
