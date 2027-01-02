"""The menu (config/navigation.py through core/navigation.py): names that say what a page is by themselves, parts that fold and
stay as the person left them, and a search that finds every line the person may open and no other."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape
from django.utils.translation import override

from config.menu_words import WORDS
from farm.tests.helpers import role

from . import navigation

LANGUAGES = ('en', 'nb', 'tr')


class NameTests(TestCase):
    """A name stands alone in the tab, the title and the search, so it must be enough without the group it stands in."""

    def test_no_two_lines_have_one_name(self):
        for language in LANGUAGES:
            with override(language):
                names = [str(entry.label) for entry in navigation.entries()]
                self.assertEqual(sorted({name for name in names if names.count(name) > 1}), [], language)

    def test_every_line_has_everyday_words_to_be_found_by(self):
        lines = {entry.url_name for entry in navigation.entries()}
        self.assertEqual(lines - set(WORDS), set(), 'give the new line its words in config/menu_words.py')
        self.assertEqual(set(WORDS) - lines, set(), 'words of a line that is no longer in the menu')
        self.assertEqual([name for name, words in WORDS.items() if not str(words).strip(' ,')], [])


class MenuTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        people = get_user_model().objects
        cls.admin = people.create_superuser('admin', 'a@example.com', 'x')
        cls.keeper = people.create_user('keeper', password='x')
        cls.keeper.groups.add(role('Keeper', 'view_stockoperation', 'view_watermeasurement'))

    def folds(self, url, **cookies):
        for name, value in cookies.items():
            self.client.cookies[name] = value
        response = self.client.get(url)
        return {part['key']: part for section in response.context['rail_sections'] for part in section['folds'] if part['key']}, response


class FoldTests(MenuTestCase):
    def test_what_is_seldom_changed_is_folded_the_first_time_and_the_daily_work_is_open(self):
        self.client.force_login(self.admin)
        parts, response = self.folds(reverse('farm:production_units'))
        self.assertEqual([key for key, part in parts.items() if not part['open']], ['production-reports', 'production-setup'])
        self.assertContains(response, '<details class="rail-collapse" data-collapse="production-feeding" open>')
        self.assertContains(response, '<details class="rail-collapse" data-collapse="production-setup">')

    def test_a_part_comes_as_the_person_left_it(self):
        self.client.force_login(self.admin)
        parts, _response = self.folds(reverse('farm:production_units'), menu='production-setup:o|production-feeding:c')
        self.assertTrue(parts['production-setup']['open'])
        self.assertFalse(parts['production-feeding']['open'])

    def test_the_part_of_the_page_is_open_whatever_was_left(self):
        self.client.force_login(self.admin)
        parts, response = self.folds(reverse('farm:species_list'), menu='production-setup:c')
        self.assertTrue(parts['production-setup']['open'])
        self.assertContains(response, 'data-collapse="production-setup" open data-current>')

    def test_a_cookie_somebody_else_wrote_changes_nothing(self):
        self.client.force_login(self.admin)
        parts, _response = self.folds(reverse('farm:production_units'), menu='<script>|production-setup:x|::o|production-feeding')
        self.assertFalse(parts['production-setup']['open'])
        self.assertTrue(parts['production-feeding']['open'])

    def test_a_short_menu_is_not_folded_and_one_line_has_no_heading(self):
        """A person with a handful of lines sees them all; a part of one line is the line: a heading over it says nothing more."""
        self.keeper.groups.add(role('Species reader', 'view_species', 'view_feed'))
        self.client.force_login(self.keeper)
        parts, response = self.folds(reverse('farm:production_units'))
        self.assertTrue(parts and all(part['open'] for part in parts.values()))
        plain = [entry['label'] for section in response.context['rail_sections'] for part in section['folds'] if not part['key']
                 for group in part['groups'] for entry in group['entries']]
        self.assertIn('Production overview', [str(label) for label in plain])

    def test_the_parts_hold_every_line_of_the_menu_once(self):
        self.client.force_login(self.admin)
        for page in ('home', 'production_home', 'sensors:home'):
            response = self.client.get(reverse(page))
            sections = response.context['rail_sections']
            lines = [entry['url'] for section in sections for group in section['groups'] for entry in group['entries']]
            drawn = [entry['url'] for section in sections for part in section['folds'] for group in part['groups'] for entry in group['entries']]
            self.assertEqual(drawn, lines)
            self.assertEqual(len(set(drawn)), len(drawn))

    def test_a_part_has_one_name_in_every_language(self):
        keys = []
        for language in LANGUAGES:
            with override(language):
                keys.append([navigation.fold_key(workspace, section.label or group.label)
                             for workspace in navigation.workspaces() for section in workspace.sections for group in section.groups])
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(keys[0], keys[2])


class SearchTests(MenuTestCase):
    def lines(self, language='en'):
        response = self.client.get(reverse('core:menu_lines'), headers={'accept-language': language})
        self.assertEqual(response.status_code, 200)
        return {line['label']: line for line in response.json()['lines']}

    def test_it_knows_the_lines_of_every_panel_with_their_place_and_words(self):
        self.client.force_login(self.admin)
        lines = self.lines()
        self.assertEqual(lines['Production units']['place'], 'Production › Operations')
        self.assertIn('dead fish', lines['Production units']['words'])
        self.assertEqual(lines['Sensor devices']['url'], reverse('sensors:device_list'))
        self.assertIn('Shifts', lines)                                          # no line of its own in the menu, a page all the same

    def test_it_offers_only_what_the_person_may_open(self):
        self.client.force_login(self.keeper)
        lines = self.lines()
        self.assertEqual({line['url'] for line in lines.values()}, {
            reverse(name) for name in ('home', 'production_home', 'farm:production_units', 'farm:water', 'monitoring:monitor')})
        for line in lines.values():
            self.assertEqual(self.client.get(line['url']).status_code, 200, line['url'])
        for name in ('Users', 'Roles', 'Shifts', 'Database'):
            self.assertNotIn(name, lines)

    def test_it_is_for_signed_in_people(self):
        self.assertEqual(self.client.get(reverse('core:menu_lines')).status_code, 302)

    def test_the_page_has_the_search_with_every_text_it_says(self):
        self.client.force_login(self.keeper)
        response = self.client.get(reverse('farm:water'))
        self.assertContains(response, f'data-menu-find="{reverse("core:menu_lines")}"')
        for text in ('Nothing in the menu is called that.', 'The server does not answer: only the lines of this panel are searched.'):
            self.assertContains(response, escape(text))


class BottomBarTests(MenuTestCase):
    def test_a_keeper_has_their_first_pages_within_the_thumbs_reach(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('farm:water'))
        self.assertEqual([str(each['label']) for each in response.context['bottom_bar']], ['Meals', 'Water', 'Units', 'Storage', 'Tasks'])
