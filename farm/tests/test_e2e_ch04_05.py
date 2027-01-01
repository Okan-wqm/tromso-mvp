"""The end-to-end story of chapters 4 and 5 (docs/behaviour/04-reference-data.md, 05-storage-inventory.md): the reference
data and the store, walked through the real pages after chapters 0 to 3 on a fresh database (farm.tests.story_ch04_05, on
farm.tests.story_ch02_03 and core.tests_e2e_story). Two walks only: the story, and the same story's reference lists read
in both looks and the three languages, and the store's issue dialog in the new look."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of
from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch04_05 import StoreStory

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


def _rows(response, column):
    """The new look's rows of a list, by the text of one of their columns."""
    return {row['cells'][column]['text']: row['cells'] for row in response.context['props']['table']['rows']}


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class StoreStoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapters_04_and_05(self):
        StoreStory(self).through(5)

    def test_both_looks_and_three_languages(self):
        """The reference lists of chapter 4 in the classic look and the new one, with the numbers as each language writes
        them, and the menu's words of chapters 4 and 5 in English, Norwegian and Turkish."""
        story = StoreStory(self).through(5)
        admin = story.facts['admin']
        species = reverse('farm:species_list')
        classic = admin.get(species, {'ui': 'classic'})
        self.assertEqual(sorted(each.code for each in classic.context['objects']), ['LUM', 'SAL', 'TLN'])
        new = _rows(admin.get(species, {'ui': 'next'}), 'code')
        self.assertEqual(sorted(new), ['LUM', 'SAL', 'TLN'])
        # a species without an official code says its reports cannot be filed; the size limit as it reads
        self.assertEqual((new['TLN']['official']['chip'], new['TLN']['official']['sub']),
                         ({'kind': 'warning', 'text': 'Missing'}, ['Reports for this species cannot be filed without it.']))
        self.assertEqual((new['SAL']['official']['text'], new['SAL']['size']['text'], new['LUM']['size']['text']),
                         ('SAL', '2×', 'No check'))
        feeds, medicines = reverse('farm:feed_list'), reverse('farm:medicine_list')
        # the feed's price and the medicine's margin as each language writes a decimal (18.50 / 18,50; 12.5 / 12,5), the
        # same in both looks; the fish and its life stage in the language's words (Atlantic salmon, Fry / Laks, Yngel)
        for language, price, fish, fry, withdrawal, margin in (
                ('en', '18.50 NOK', 'Atlantic salmon', 'Fry', 'Other species: 7 days; Atlantic salmon: 150 degree-days + 12.5 % safety '
                                           'margin = 169 degree-days', '12.5 % safety margin'),
                ('nb', '18,50 NOK', 'Laks', 'Yngel', 'Andre arter: 7 dager; Laks: 150 døgngrader + 12,5 % '
                                             'sikkerhetsmargin = 169 døgngrader', '12,5 % sikkerhetsmargin')):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': feeds})
                grower = admin.get(feeds, {'ui': 'next'}).context['props']['table']['rows'][0]['cells']
                self.assertEqual((grower['price']['text'], grower['suits']['text']),
                                 (price, f'{fish} · {fry}, 5–50 g; {fish} · Smolt, 50–150 g'))
                self.assertContains(admin.get(feeds, {'ui': 'classic'}), price)
                salmosan = admin.get(medicines, {'ui': 'next'}).context['props']['table']['rows'][0]['cells']
                self.assertEqual(salmosan['withdrawal']['text'], withdrawal)
                self.assertContains(admin.get(medicines, {'ui': 'classic'}), margin)
        # the menu's words in each language, on the species page in both looks, and the store's page in the classic look
        storage = reverse('inventory:storage')
        for language, words, store in (('en', ('Species', 'Feeds', 'Medicines', 'Suppliers'), 'Storage'),
                                       ('nb', ('Arter', 'Fôr', 'Legemidler', 'Leverandører'), 'Lager'),
                                       ('tr', ('Balık türleri', 'Yemler', 'İlaçlar', 'Tedarikçiler'), 'Depo')):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': species})
                for look in ('classic', 'next'):
                    page = admin.get(species, {'ui': look})
                    for word in words:
                        self.assertContains(page, word)
                self.assertContains(admin.get(storage, {'ui': 'classic'}), store)
        # the store's dialogs in the new look (inventory/dialogs.py, landed in main 2793ce7d): the issue dialog opened from
        # the feed store's row of L-2611 is the record-form island, its lot in a location chosen from the row; the walk
        # itself records through the classic dialogs (Count a location has no other)
        admin.post(reverse('core:set_language'), {'language': 'en', 'next': storage})
        store, l2611 = story.facts['store'], story.facts['l2611']
        page = admin.get(reverse('inventory:issue'), {'ui': 'next', 'location': store.pk, 'lot': l2611.pk})
        props = props_of(page.content.decode(), 'record-form')
        fields = {field['name']: field for tab in props['form']['tabs'] for fieldset in tab['fieldsets']
                  for field in fieldset['fields']}
        self.assertEqual((props['submit'], fields['source']['widget']['value']), ('Issue', [f'{store.pk}:{l2611.pk}']))
        admin.get(storage, {'ui': 'classic'})
