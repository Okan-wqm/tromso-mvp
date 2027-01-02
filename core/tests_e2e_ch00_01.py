"""The end-to-end story of chapters 0 and 1 (docs/behaviour/00-sign-in-and-members.md, 01-company-roles-people.md): sign-in
and members, then the company's settings, roles and rights, departments and people, walked through the real pages in the
farm's order on a fresh database (core.tests_e2e_story). Each test walks the chapters below the one it checks again, so it
stands on what they really leave behind."""
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .testing import StartedClock
from .tests_e2e_story import BASE, NOW, Story

MANIFEST = str(Path(__file__).resolve().parent / 'testdata' / 'islands-company-manifest.json')


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


@override_settings(PUBLIC_BASE_URL=BASE, COMPANY_NAME='Test Farm Company', ISLANDS_MANIFEST=MANIFEST)
class StoryTests(StartedClock, TestCase):
    NOW = NOW

    def test_chapter_00_sign_in_and_members(self):
        Story(self).through(0)

    def test_chapter_01_company_roles_and_people(self):
        Story(self).through(1)

    def test_both_looks_and_three_languages(self):
        """The pages of chapters 0 and 1 in the classic look and the new one (?ui=next), in English, Norwegian and
        Turkish: the words that matter, and the same rows in both looks."""
        story = Story(self).through(1)
        admin, lead_browser = story.facts['admin'], story.facts['lead_browser']
        departments = story.facts['departments']
        # the classic list and the new look's list read the same rows: Test Office, Test Accounts and Test Board
        classic = admin.get(departments, {'ui': 'classic'})
        self.assertEqual(sorted(row.code for row in classic.context['objects']), ['TAC', 'TBO', 'TOF'])
        self.assertTemplateUsed(classic, 'hr/department_list.html')
        new = admin.get(departments, {'ui': 'next'})
        self.assertTemplateUsed(new, 'crud/list_next.html')
        rows = new.context['props']['table']['rows']
        self.assertEqual(sorted(row['cells']['department']['text'] for row in rows),
                         ['Test Accounts', 'Test Board', 'Test Office'])
        # the head count today: Test Office the lead (1), Test Accounts the clerk (1), Test Board the member (1)
        self.assertEqual(sorted(row['cells']['people']['text'] for row in rows), ['1', '1', '1'])
        # the cookie keeps the new look until ?ui=classic
        self.assertTemplateUsed(admin.get(departments), 'crud/list_next.html')
        self.assertTemplateUsed(admin.get(departments, {'ui': 'classic'}), 'hr/department_list.html')
        # the words that matter, in each language: the menu's "Office departments", the page's sign-out and password lines
        for language, words in (('en', ('Office departments', 'Change password', 'Office people')),
                                 ('nb', ('Kontoravdelinger', 'Endre passord', 'Kontorfolk')),
                                 ('tr', ('Ofis departmanları', 'Parolayı değiştir', 'Ofis çalışanları'))):
            with self.subTest(language=language):
                # the language switch saves the choice on the account (core.views.set_language)
                admin.post(reverse('core:set_language'), {'language': language, 'next': departments})
                for look in ('classic', 'next'):
                    page = admin.get(departments, {'ui': look})
                    for word in words:
                        self.assertContains(page, word)
        # the lead's account says Norwegian: her pages are Norwegian whatever her browser's cookie says
        lead_browser.cookies['django_language'] = 'tr'
        self.assertContains(lead_browser.get(departments), 'Kontoravdelinger')
        # the activity log says its actions in the reader's language (stored in English): Turkish for the admin now
        log = admin.get(reverse('core:activity_log'), {'type': 'office department'})
        for word in ('Oluşturuldu', 'Değiştirildi', 'Silindi', 'Geri yüklendi'):
            self.assertContains(log, word)
