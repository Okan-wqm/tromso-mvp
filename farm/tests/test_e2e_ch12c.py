"""The end-to-end story of chapter 12c (docs/behaviour/12c-experiments-confidentiality.md): a confidential diet trial and
the seal walked with a sealed cell in the farm, through the real pages after chapters 0 to 12b on a fresh database
(farm.tests.story_ch12c, on farm.tests.story_ch12b). Two walks: the story, and its pages read in both looks and the three
languages by the trial's team and by an outsider."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch12b import nobody_else
from .story_ch12c import CODE, NAME, ExperimentsStory, canaries, sealed_from

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class ExperimentsStoryTests(StartedClock, TestCase):
    NOW = NOW

    def walked(self):
        story = ExperimentsStory(self).through(12)
        story.chapter_12b()
        story.chapter_12c()
        return story

    def test_chapter_12c(self):
        self.walked()

    def test_both_looks_and_three_languages(self):
        """After chapter 12c, in the classic look and the new one, in English, Norwegian and Turkish: the trial's list,
        read page and data tab and Production units drawn for its lead with the trial on them and the Research menu's
        words; Production units, the feeding records, the tasks and the feed plan's line of Test Grower 3 mm at North
        drawn for the lead and for the outsider, what the seal removes (TT-03, the task to weigh its fish) on the lead's and
        not on the outsider's, and no word of the trial on hers; none prints anyone else's e-mail address."""
        story = self.walked()
        f = story.facts
        lead_browser, reader_browser, trial = f['lead_browser'], f['operator_browser'], f['trial']
        read_page = reverse('experiments:experiment_detail', args=[trial.pk])
        team = [(reverse('experiments:experiment_list'), NAME), (read_page, NAME), (f'{read_page}?tab=data', 'TT-03'),
                (reverse('farm:production_units'), f'{CODE} · Control · R1')]
        line = reverse('inventory:feed_plan_line', args=[f['north'].pk, f['grower'].pk])
        outside = [(reverse('farm:production_units'), 'TT-03'), (reverse('farm:feeding_records'), 'TT-03'),
                   (reverse('tasks:task_list'), 'Test weigh twenty fish in TT-03'), (line, 'TT-03')]
        for language, menu in (('en', ('Research', 'Experiments')), ('nb', ('Forskning', 'Forsøk')),
                               ('tr', ('Araştırma', 'Deneyler'))):
            with self.subTest(language=language):
                for browser in (lead_browser, reader_browser):
                    browser.post(reverse('core:set_language'), {'language': language, 'next': '/'})
                for look in ('classic', 'next'):
                    for address, text in team:
                        # the look joins the page's own query (a client's data would replace it)
                        page = lead_browser.get(f"{address}{'&' if '?' in address else '?'}ui={look}")
                        # the new look's rows are the island's props (their words unescaped there), the menu is the page's
                        said = page.content.decode() + str((page.context or {}).get('props', ''))
                        for each in (text, *menu):
                            self.assertIn(each, said, f'{language}, {look}, {address}: {each}')
                        with self.subTest(look=look, address=address):
                            nobody_else(self, said, f['lead'])
                    for address, needle in outside:
                        page = reader_browser.get(address, {'ui': look})
                        self.assertEqual(page.status_code, 200, f'{language}, {look}, {address}')
                        with self.subTest(look=look, outsider=address):
                            sealed_from(self, lead_browser, reader_browser, address, needle,
                                        f'{language}, {look}, {address}', {'ui': look})
                            canaries(self, page, f'{language}, {look}, {address}')
                            nobody_else(self, page.content.decode() + str((page.context or {}).get('props', '')),
                                        f['reader'])
