"""The Team list in the new look (core.crud.ListView behind ?ui=next, core/listprops.py, island `list-page`): the same view
reads the same rows, so the island's props say everything the classic page says (core.pagesays) in three languages and
under both mounts (Company › HR and Production › Team); the search and the filters are the address's, read by the server;
a row opens the record's own page, never a dialog; the pager keeps the search and the filters."""
import json
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from core import listprops
from core.pagesays import unsaid
from core.testing import one_moment

from ..resources.employee import EmployeeResource
from .helpers_people import PeopleTestCase, employee

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-company-manifest.json')


def props_of(html):
    found = re.search(r'<script id="island-list-page-1" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(found.group(1)) if found else None


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class TeamListNextTests(PeopleTestCase):
    def setUp(self):
        super().setUp()
        # Company › HR lists the office's people (Cy Charlie in Finance, and those placed nowhere); Production › Team the
        # production departments' (Ann Alfa, Bob Bravo): the realm (hr.scope)
        self.left = employee('E-9', 'Delta', 'Dag', left_on='2026-01-31')
        self.unplaced = employee('E-10', 'Echo', 'Eve')
        self.client.force_login(self.hr)

    def pages(self, url, **query):
        old = self.client.get(url, {**query, 'ui': 'classic'}).content.decode()
        new = self.client.get(url, {**query, 'ui': 'next'}).content.decode()
        return old, new, props_of(new)

    @one_moment()                     # the two looks rendered and compared on one moment (core.pagesays.clock_held)
    def test_the_new_list_says_everything_the_classic_list_says_in_three_languages_and_both_mounts(self):
        for name in ('hr:employee_list', 'hr:production_employee_list'):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old, new, props = self.pages(reverse(name))
                    self.assertIsNotNone(props)
                    self.assertNotIn('class="data-table"', new)
                    self.assertEqual(unsaid(old, props, new_html=new), [])

    def test_a_row_opens_the_records_own_page_under_its_mount(self):
        _old, _new, props = self.pages(reverse('hr:production_employee_list'))
        rows = {row['cells']['employee']['text']: row for row in props['table']['rows']}
        ann = rows['Ann Alfa']
        self.assertEqual(ann['cells']['employee']['href'], reverse('hr:production_employee_edit', args=[self.in_a.pk]))
        self.assertEqual([action['href'] for action in ann['actions']],
                         [reverse('hr:production_employee_detail', args=[self.in_a.pk]),
                          reverse('hr:production_employee_edit', args=[self.in_a.pk])])
        self.assertEqual(props['toolbar']['add']['href'], reverse('hr:production_employee_create'))
        _old, _new, props = self.pages(reverse('hr:employee_list'))
        rows = {row['cells']['employee']['text']: row for row in props['table']['rows']}
        self.assertEqual(rows['Cy Charlie']['cells']['employee']['href'], reverse('hr:employee_edit', args=[self.in_fin.pk]))
        self.assertEqual(rows['Dag Delta']['cells']['status']['chip']['kind'], 'neutral')
        self.assertEqual(rows['Dag Delta']['cells']['department']['chip']['kind'], 'warning')

    @one_moment()                     # the two looks rendered and compared on one moment (core.pagesays.clock_held)
    def test_the_search_and_the_filters_are_the_addresss_read_by_the_server(self):
        old, new, props = self.pages(reverse('hr:employee_list'), q='e', status='current', tab='x')
        self.assertEqual(sorted(row['cells']['employee']['text'] for row in props['table']['rows']), ['Cy Charlie', 'Eve Echo'])
        self.assertEqual(props['toolbar']['search']['value'], 'e')
        filters = {each['name']: each for each in props['toolbar']['filters']}
        self.assertEqual(filters['status']['value'], 'current')
        self.assertEqual(props['toolbar']['keep'], [{'name': 'tab', 'value': 'x'}])
        self.assertEqual(unsaid(old, props, new_html=new), [])
        old, new, props = self.pages(reverse('hr:employee_list'), q='nobody here')
        self.assertEqual(props['table']['rows'], [])
        self.assertEqual(props['empty']['title'], 'No employees match “nobody here”')
        self.assertEqual(props['empty']['link']['href'], reverse('hr:employee_list'))
        self.assertEqual(unsaid(old, props, new_html=new), [])

    @one_moment()                     # the two looks rendered and compared on one moment (core.pagesays.clock_held)
    def test_the_pager_keeps_the_search_and_the_filters(self):
        with mock.patch.object(EmployeeResource, 'page_size', 1):
            old, new, props = self.pages(reverse('hr:employee_list'), q='e', page='2')
        pager = props['pager']
        self.assertEqual(len(props['table']['rows']), 1)
        self.assertEqual(pager['previous']['href'], '?q=e&ui=next&page=1')
        self.assertEqual(pager['next']['href'], '?q=e&ui=next&page=3')
        self.assertEqual(unsaid(old.replace('ui=classic', 'ui=next'), props, new_html=new), [])

    def test_a_tab_without_its_new_list_keeps_the_classic_list(self):
        from django.contrib.auth import get_user_model

        # Platform settings, the one tab left without list_rows: its own list template (a one-record facts page, drawn
        # as plates in the new look by the template itself), never the list island
        from core.resources import PlatformSettingsResource
        self.assertIsNone(PlatformSettingsResource.list_rows)
        self.client.force_login(get_user_model().objects.create_superuser('lister', 'lister@example.com', 'x'))
        page = self.client.get(reverse('core:platformsettings_list'), {'ui': 'next'}).content.decode()
        self.assertIsNone(props_of(page))
        self.assertIn('Correction window (days)', page)


class ListPropsTests(PeopleTestCase):
    def test_an_icon_or_a_tone_the_island_cannot_draw_is_refused_on_the_server(self):
        with self.assertRaises(ValueError):
            listprops.link('/x/', 'Go', 'no-such-icon')
        with self.assertRaises(ValueError):
            listprops.chip('purple', 'Odd')
        with self.assertRaises(ValueError):
            listprops.notice('n', 'loud', 'Odd')
        self.assertEqual(listprops.cell('Ann', sub=['', None, 'E-1'])['sub'], ['E-1'])


# Every list drawn by the list-page island, as scripts/record_test_world.py records it: {name: (route, query)}.
LISTS = {
    'team': ('hr:employee_list', {}), 'team-production': ('hr:production_employee_list', {}),
    'departments': ('hr:officedepartment_list', {}), 'attendance': ('hr:attendancerecord_list', {}),
    'attendance-production': ('hr:production_attendancerecord_list', {}),
    'leave': ('hr:leaverequest_list', {}), 'leave-all': ('hr:leaverequest_list', {'tab': 'all'}),
    'leave-production': ('hr:production_leaverequest_list', {'tab': 'all'}),
    'shifts': ('hr:shift_list', {}), 'holidays': ('hr:holiday_list', {}), 'leave-types': ('hr:leavetype_list', {}),
}


@override_settings(ISLANDS_MANIFEST=MANIFEST, ALLOWED_HOSTS=['localhost', 'testserver'])
class EveryListOnTheTestWorldTests(TestCase):
    """The test world (core/test_world.py), its clock pinned: every HR list in the new look says all its classic page says,
    in three languages, and a row's links are the record's own pages (no dialog)."""

    def setUp(self):
        from core.test_world import MOMENT, world
        clock = mock.patch('django.utils.timezone.now', return_value=MOMENT)
        clock.start()
        self.addCleanup(clock.stop)
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(self.admin)
        self.client.force_login(self.admin)

    def test_every_list_says_everything_its_classic_page_says_in_three_languages(self):
        for name, (route, query) in LISTS.items():
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old = self.client.get(reverse(route), {**query, 'ui': 'classic'}).content.decode()
                    new = self.client.get(reverse(route), {**query, 'ui': 'next'}).content.decode()
                    props = props_of(new)
                    self.assertIsNotNone(props)
                    if name != 'leave':     # Company › HR's pending tab: the office has none pending (its empty state)
                        self.assertTrue(props['table']['rows'], 'the test world has rows on every list')
                    self.assertEqual(unsaid(old, props, new_html=new), [])
                    main = new[new.index('<main'):new.index('</main>')]
                    self.assertIsNone(re.search(r'\sdata-modal[\s>=]', main), 'nothing of the list opens the classic dialog')

    def test_the_leave_lists_tabs_count_and_the_cancel_posts_with_the_token(self):
        new = self.client.get(reverse('hr:leaverequest_list'), {'ui': 'next', 'tab': 'all'}).content.decode()
        props = props_of(new)
        tabs = {tab['href']: tab for tab in props['tabs']['tabs']}
        self.assertTrue(tabs['?tab=all']['current'])
        # Company › HR reads the office's people (the realm): the approved request; the pending one is Production's
        self.assertEqual((tabs['?tab=pending']['count'], tabs['?tab=approved']['count'], tabs['?tab=all']['count']),
                         ('0', '1', '1'))
        production = props_of(self.client.get(reverse('hr:production_leaverequest_list'), {'ui': 'next'}).content.decode())
        [pending] = production['table']['rows']
        self.assertEqual([action['kind'] for action in pending['actions']], ['link', 'link', 'post'])
        self.assertEqual(pending['actions'][2]['href'], reverse('hr:production_leaverequest_cancel', args=[pending['key']]))
        self.assertTrue(props['csrfToken'])


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class AttendanceActionsTests(PeopleTestCase):
    """A deliberate difference from the classic page (FIELD-MAP.md, Attendance): the new list offers Correct and Void on a
    row only to a person who may do them there (Resource.allowed: a lead does not correct or void their own attendance).
    The classic page draws them on one's own row too, and the server refuses them; the new page leaves them out."""

    def setUp(self):
        super().setUp()
        from datetime import timedelta

        from django.utils import timezone

        from ..models import AttendanceRecord, Employee
        from .helpers import user
        from .helpers_people import place
        self.lead = user('attlead', 'view_attendancerecord', 'change_attendancerecord', 'delete_attendancerecord',
                         group='Attendance lead role')
        self.dept_a.manager = self.lead
        self.dept_a.save()
        own = Employee.objects.create(employee_number='E-8', user=self.lead, joined_on=self.in_a.joined_on)
        place(own, self.dept_a, title='Lead')
        start = timezone.now() - timedelta(days=1)
        self.theirs = AttendanceRecord.objects.create(employee=self.in_a, clock_in=start,
                                                      clock_out=start + timedelta(hours=8), note='Entered by the lead')
        self.mine = AttendanceRecord.objects.create(employee=own, clock_in=start, clock_out=start + timedelta(hours=8),
                                                    note='Entered for the lead')
        self.client.force_login(self.lead)

    @one_moment()                     # the two looks rendered and compared on one moment (core.pagesays.clock_held)
    def test_correct_and_void_only_where_the_person_may_do_them(self):
        url = reverse('hr:production_attendancerecord_list')
        new = self.client.get(url, {'ui': 'next'}).content.decode()
        rows = {row['key']: row for row in props_of(new)['table']['rows']}
        theirs, mine = rows[str(self.theirs.pk)], rows[str(self.mine.pk)]
        edit = reverse('hr:production_attendancerecord_edit', args=[self.theirs.pk])
        void = reverse('hr:production_attendancerecord_delete', args=[self.theirs.pk])
        self.assertEqual([(action['label'], action['href']) for action in theirs['actions']], [('Correct', edit), ('Void', void)])
        self.assertEqual(theirs['cells']['employee']['href'], edit)
        self.assertEqual(mine['actions'], [])
        # one's own row opens its read page, never the form the server refuses
        self.assertEqual(mine['cells']['employee']['href'],
                         reverse('hr:production_attendancerecord_detail', args=[self.mine.pk]))
        # the server refuses them on one's own row: what the classic page offers there and the new page leaves out
        own_edit = reverse('hr:production_attendancerecord_edit', args=[self.mine.pk])
        own_void = reverse('hr:production_attendancerecord_delete', args=[self.mine.pk])
        self.assertEqual(self.client.get(own_edit).status_code, 403)
        self.assertEqual(self.client.get(own_void).status_code, 403)
        old = self.client.get(url, {'ui': 'classic'}).content.decode()
        self.assertEqual(sorted(unsaid(old, props_of(new), new_html=new)),
                         sorted([('href', own_edit), ('href', own_edit), ('href', own_void)]))
