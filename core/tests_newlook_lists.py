"""The admin and knowledge lists in the new look (COVERAGE.md branch 3, C3) on THE test world (core/test_world.py, the clock at
its MOMENT): the tabs' lists drawn by the shared list page (island `list-page`, core/listprops.py: each tab's `list_rows`:
Roles, Users, Library, Knowledge entries, Alarm recipients, Alarm severity rules, Alarm deadbands), the pages that are not
tabs drawn by it from props of their own (Alarms with its safety lines first, Alarm snoozes: alarms/pages.py; Database:
core/dbview.py), and the two drawn as plates by the server (Activity log, a database table). Each is on the new shell, opens
no classic dialog and says everything its classic page says (core.pagesays) in English, Norwegian and Turkish; each is
kept for the browser test (frontend/test/prodrest.pages.ts, `admin-*`)."""
import html
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from core.test_world import MOMENT, world
from core.testing import FrozenClock, LookPages

LANGUAGES = ('en', 'nb', 'tr')

# {key: route} of the pages drawn by the list island
ISLANDS = {
    'roles': 'core:group_list',
    'users': 'core:user_list',
    'documents': 'knowledge:document_list',
    'entries': 'knowledge:knowledgeentry_list',
    'recipients': 'alarms:recipientrule_list',
    'severity': 'alarms:severitypolicy_list',
    'deadbands': 'alarms:parameterdeadband_list',
    'alarms': 'alarms:alarm_list',
    'snoozes': 'alarms:alarm_snoozes',
    'database': 'core:database',
}


def said_otherwise(language):
    """What a list's classic page says that the new one says another way: Alarm snoozes' table frame is named as a region
    that scrolls sideways (the list page's table frame scrolls by itself and its table is named by the page); the alarm
    settings lists' icons say a bare "Edit" and "Delete", the list page's actions say them with the record's name
    ("Edit Critical": review 1, R1-4)."""
    from django.utils import translation
    with translation.override(language):
        return (translation.gettext('Alarm snoozes, scrolls sideways'), translation.gettext('Edit'),
                translation.gettext('Delete'))


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class AdminListsNextTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        from alarms import services
        from alarms.models import Alarm, RecipientRule
        from django.contrib.auth.models import Group
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, Client())
        # a recipient rule (who is told) and a snooze of the test world's open alarm, so neither list is empty
        RecipientRule.objects.create(role=Group.objects.get(name='Test role'), created_by=cls.signed_in)
        services.shelve(Alarm.objects.order_by('pk').first(), cls.signed_in, 30, 'A test reason.', at=MOMENT)

    def setUp(self):
        self.client.force_login(self.signed_in)

    def test_every_list_says_everything_its_classic_page_says_in_three_languages(self):
        for key, route in ISLANDS.items():
            for language in LANGUAGES:
                with self.subTest(page=key, language=language):
                    props = self.assert_page_says_all(reverse(route), language=language, island='list-page',
                                                      keep=f'admin-{key}-{language}', ignore=said_otherwise(language))
                    self.assertTrue(props['table']['rows'], 'the test world has rows on every list')

    def test_the_activity_log_and_a_database_table_are_plates(self):
        from core.database import sections
        table = next(table for _label, tables in sections() for table in tables if table.name == 'tanks')
        for key, address in (('activity', reverse('core:activity_log')),
                             ('table', reverse('core:database_table', args=[table.name]))):
            for language in LANGUAGES:
                with self.subTest(page=key, language=language):
                    with translation.override(language):        # "Clear" stands there once there is something to clear
                        nothing_set = {address, translation.gettext('Clear')} if key == 'activity' else ()
                    self.assert_page_says_all(address, language=language, keep=f'admin-{key}-{language}', ignore=nothing_set)

    def test_the_activity_log_names_each_filter_visibly(self):
        """Review 1, R1-1: the two day boxes read alike (the same example in each), so From and To stand visibly above
        them, as every filter's name does on the classic page; never a name for a screen reader only."""
        for language in LANGUAGES:
            with self.subTest(language=language):
                _old, new = self.look_pages(reverse('core:activity_log'), language=language)
                with translation.override(language):
                    for name, word in (('from', 'From'), ('to', 'To'), ('user', 'Person'), ('type', 'Record type'),
                                       ('action', 'Action'), ('severity', 'Severity')):
                        said = re.escape(translation.gettext(word))
                        self.assertRegex(new, rf'<label(?: data-often)?><span>{said}</span>\s*<(?:select|input)[^>]*name="{name}"')
                start = new.index('class="ui-list-filters"')
                filters = new[start:new.index('</form>', start)]
                # the search's own frame names it for a screen reader (its example says what to type); no filter after it
                self.assertNotIn('<span class="sr-only">', filters.split('class="ui-search"', 1)[1].split('</div>', 1)[1])

    def test_alarm_settings_warnings_are_the_servers_and_stand_above_the_list(self):
        """Review 1, R1-2: an unusual severity rule or deadband is said by the server above the list, so it stays in
        sight when the island fails, in the classic page's words."""
        from unittest import mock

        from alarms.models import ParameterDeadband, SeverityPolicy
        for route, model in (('alarms:severitypolicy_list', SeverityPolicy),
                             ('alarms:parameterdeadband_list', ParameterDeadband)):
            with self.subTest(route=route), mock.patch.object(model, 'advice', return_value=['A test warning.']):
                self.assert_page_says_all(reverse(route), island='list-page', ignore=said_otherwise('en'))
                old, new = self.look_pages(reverse(route))
                main = new[new.index('<main'):new.index('</main>')]
                self.assertIn('A test warning.', old)
                self.assertRegex(main, r'(?s)class="ui-notice" data-notice="[\w-]+" data-tone="warning" role="status">.*?A test warning\.')
                self.assertLess(main.index('A test warning.'), main.index('data-island="list-page"'))

    def test_a_person_who_may_only_read_the_library_is_offered_neither_edit_nor_delete(self):
        """Review 1, R1-3: a viewer with Read only (not the platform admin) sees the same documents and entries as the
        classic lists and no Edit, no Delete, no Add; a title still opens the read page. (Users and Roles are the
        platform admin's alone: the access matrix gives no role their rights.)"""
        from farm.tests.helpers import role
        reader = get_user_model().objects.create_user('library.reader', 'reader@example.com', 'x')
        reader.groups.add(role('Library reader role', 'view_document', 'view_knowledgeentry'))
        self.signed_in = reader
        self.client.force_login(reader)
        for key in ('documents', 'entries'):
            for language in LANGUAGES:
                with self.subTest(page=key, language=language):
                    props = self.assert_page_says_all(reverse(ISLANDS[key]), language=language, island='list-page')
                    self.assertTrue(props['table']['rows'])
                    self.assertEqual([action for row in props['table']['rows'] for action in row['actions']], [])
                    self.assertIsNone(props['head']['main'])
                    first = next(iter(props['table']['rows'][0]['cells'].values()))
                    self.assertRegex(first['href'], r'/view/')

    def test_a_person_who_may_only_read_users_is_offered_neither_edit_nor_invitation(self):
        """Review 1, R1-3: a viewer with the users' Read right only (not the platform admin) sees the same people as the
        classic list and no Edit, no Send invitation, no Add. It was a server error in both looks (run 47282840959:
        "missing FROM-clause entry for table W1"): each person's last password set is read from the activity log in a
        subquery of the users' query, and the log's seal, for a reader from whom an experiment is hidden, put its own
        subqueries into it with their table names renamed wrongly (core.audit.Named)."""
        from farm.tests.helpers import role
        reader = get_user_model().objects.create_user('users.reader', 'reader@example.com', 'x')
        reader.groups.add(role('Users reader role', 'view_user'))
        invited = get_user_model().objects.create_user('not.invited', 'ni@example.com')
        invited.set_unusable_password()
        invited.save()
        self.signed_in = reader
        self.client.force_login(reader)
        for language in LANGUAGES:
            with self.subTest(language=language):
                props = self.assert_page_says_all(reverse('core:user_list'), language=language, island='list-page')
                self.assertTrue(props['table']['rows'])
                self.assertEqual([action for row in props['table']['rows'] for action in row['actions']], [])
                self.assertIsNone(props['head']['main'])
                # the name opens the person's read page, never the form
                self.assertTrue(all(row['cells']['username']['href'].endswith('/view/') for row in props['table']['rows']))

    def test_the_activity_log_filtered_to_nothing_says_so_in_the_empty_state(self):
        address = reverse('core:activity_log')
        main = self.assert_page_says_all(address, {'q': 'zz-no-such-record'}, ignore={address})
        self.assertIn('<a class="ui-in-force-clear" href="?">Clear</a>', main)         # the same page without them
        self.assertIn('class="ui-empty"', main)
        self.assertIn('No changes match these filters.', main)

    def test_alarms_say_their_safety_lines_first_and_an_open_alarm_carries_its_edge(self):
        """The safety lines (the worker, nothing sent, the units, a flood) stand above the list and are the server's, in
        the classic page's words; an open critical alarm's row carries the critical edge."""
        from alarms.models import Alarm
        old, new = self.look_pages(reverse('alarms:alarm_list'))
        main = new[new.index('<main'):new.index('</main>')]
        self.assertLess(main.index('Nothing is sent yet'), main.index('data-island="list-page"'))
        self.assertIn('Nothing is sent yet', old)
        from core.island_props import props_of
        props = props_of(new, 'list-page')
        alarm = Alarm.objects.order_by('pk').first()
        [row] = [row for row in props['table']['rows'] if row['key'] == str(alarm.pk)]
        self.assertEqual(row['status'], 'critical')
        self.assertEqual(row['cells']['what']['href'], reverse('alarms:alarm_detail', args=[alarm.pk]))
        # every alarm, cleared ones too: the filter is kept by the form and said in the pager's address
        props = self.assert_page_says_all(reverse('alarms:alarm_list'), {'state': 'all'}, island='list-page')
        self.assertEqual(props['toolbar']['filters'][0]['value'], 'all')

    def test_a_search_with_no_match_says_so_with_the_way_back(self):
        for key in ('roles', 'users', 'documents', 'entries'):
            with self.subTest(page=key):
                props = self.assert_page_says_all(reverse(ISLANDS[key]), {'q': 'zz-no-such-record'}, island='list-page')
                self.assertEqual(props['table']['rows'], [])
                self.assertEqual(props['empty']['link']['href'], reverse(ISLANDS[key]))

    def test_a_person_not_invited_is_offered_the_invitation_as_a_post(self):
        """Users: where a person stands with their invitation is one sentence for both looks (core/templatetags/accounts.py
        `said`), and Send invitation posts at once, as the classic row's button."""
        from core.templatetags.accounts import said
        from core import accountmail
        person = get_user_model().objects.create_user('ny.person', 'ny@example.com')
        person.set_unusable_password()
        person.save()
        props = self.assert_page_says_all(reverse('core:user_list'), island='list-page')
        [row] = [row for row in props['table']['rows'] if row['key'] == str(person.pk)]
        self.assertEqual(row['cells']['invitation']['text'], said(accountmail.standing(person))['text'])
        [invite] = [action for action in row['actions'] if action['kind'] == 'post']
        self.assertEqual((invite['href'], invite['label']), (reverse('core:user_invite', args=[person.pk]), 'Send invitation'))

    def test_a_snooze_in_force_is_said_so_and_its_alarm_is_said_snoozed(self):
        props = self.assert_page_says_all(reverse('alarms:alarm_snoozes'), island='list-page',
                                          ignore=said_otherwise('en'))
        self.assertEqual([row['cells']['state']['chip']['text'] for row in props['table']['rows']], ['In force'])
        props = self.assert_page_says_all(reverse('alarms:alarm_list'), island='list-page')
        # a line of its own in the row, never one that is folded away
        self.assertTrue(any(row['cells']['what'].get('alert', {}).get('text', '').startswith('Snoozed until ') for row in props['table']['rows']))

    def test_alarms_say_the_worker_a_flood_and_units_that_could_not_be_read_as_the_classic_page_does(self):
        """Every safety line of the classic Alarms page, each in both looks in the same words: the alarm worker's state, a
        flood of one kind, and the units that need a look when they cannot be read (critical, never an empty page)."""
        from unittest import mock

        from alarms.floods import OpenFlood
        from alarms.models import Alarm, AlarmWorkerStatus
        AlarmWorkerStatus.objects.create(name='alarms', state='running', host='alarms-1', started_at=MOMENT,
                                         heartbeat_at=MOMENT, last_pass_at=MOMENT, last_ok_pass_at=MOMENT,
                                         last_send_at=MOMENT, stale_after_seconds=90)
        alarm = Alarm.objects.order_by('pk').first()
        with mock.patch('alarms.views.floods.open_floods', return_value=[OpenFlood(3, alarm.opened_at, [alarm])]), \
                mock.patch('alarms.read.attention', side_effect=RuntimeError('the water cannot be read')):
            for language in LANGUAGES:
                with self.subTest(language=language):
                    self.assert_page_says_all(reverse('alarms:alarm_list'), language=language, island='list-page')
            _old, new = self.look_pages(reverse('alarms:alarm_list'))
        main = new[new.index('<main'):new.index('</main>')]
        self.assertRegex(main, r'class="ui-notice" data-notice="units-unread" data-tone="critical" role="alert">')
        self.assertIn('Alarm flood: 3 open', main)
        self.assertIn(f'<li>{html.escape(alarm.about)}</li>', main)                     # the first of the flood, by name
        self.assertIn('<details class="ui-explain">', main)
        self.assertLess(main.index('Alarm flood'), main.index('data-island="list-page"'))
