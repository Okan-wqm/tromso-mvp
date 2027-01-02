"""The end-to-end story of chapter 12b (docs/behaviour/12b-tasks-messages-knowledge.md): the farm's tasks, messages and
knowledge, walked through the real pages after chapters 0 to 12a on a fresh database (farm.tests.story_ch12b, on
farm.tests.story_ch11_12). Two walks: the story, and its pages read in both looks and the three languages."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import StartedClock
from core.tests_e2e_story import BASE, NOW

from .story_ch12b import TasksMessagesStory, nobody_else

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class TasksMessagesStoryTests(StartedClock, TestCase):
    NOW = NOW

    def walked(self):
        story = TasksMessagesStory(self).through(12)
        story.chapter_12b()
        return story

    def test_chapter_12b(self):
        self.walked()

    def test_both_looks_and_three_languages(self):
        """After chapter 12b, in the classic look and the new one, in English, Norwegian and Turkish: the Tasks page, the
        recurring tasks, Messages, the library and the knowledge entries drawn with what the walk left on them, each with
        its menu's words; none prints a person's e-mail address."""
        story = self.walked()
        admin, f = story.facts['admin'], story.facts
        production = [(reverse('tasks:task_list'), 'Test pump service'),
                      (f"{reverse('tasks:task_list')}?view=completed", 'Test oxygen check'),
                      (reverse('tasks:taskseries_list'), 'Test pump service'),
                      (reverse('messaging:conversation', args=[f['hall_channel'].pk]), 'Test hall')]
        company = [(reverse('knowledge:document_list'), 'Test notifiable diseases of salmonids'),
                   (reverse('knowledge:knowledgeentry_list'), 'bacterial kidney disease')]
        for language, menus in (('en', (('Tasks', 'Recurring tasks', 'Messages'), ('Document library', 'Knowledge entries'))),
                                ('nb', (('Oppgaver', 'Gjentakende oppgaver', 'Meldinger'),
                                        ('Dokumentbibliotek', 'Kunnskapsoppføringer'))),
                                ('tr', (('Görevler', 'Yinelenen görevler', 'Mesajlar'),
                                        ('Belge kütüphanesi', 'Bilgi kayıtları')))):
            with self.subTest(language=language):
                admin.post(reverse('core:set_language'), {'language': language, 'next': production[0][0]})
                for look in ('classic', 'next'):
                    for pages, words in ((production, menus[0]), (company, menus[1])):
                        for address, text in pages:
                            # the look joins the page's own query (a client's data would replace it)
                            page = admin.get(f"{address}{'&' if '?' in address else '?'}ui={look}")
                            # the new look's rows are the island's props (their words unescaped there), the menu is
                            # the page's
                            said = page.content.decode() + str((page.context or {}).get('props', ''))
                            for each in (text, *words):
                                self.assertIn(each, said, f'{language}, {look}, {address}: {each}')
                            # nobody's e-mail address but the viewer's own, once, in their account menu
                            with self.subTest(look=look, address=address):
                                nobody_else(self, said, f['owner'])
