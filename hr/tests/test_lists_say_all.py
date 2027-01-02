"""What the lists of people, plans and leave leave out, or used to: they show the newest and page to the rest, keep the
search on every link, and say what is not on them (HR-12 to HR-19)."""
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.urls import reverse

from .. import read, services
from ..models import AttendanceRecord, Employee, Holiday, LeaveRequest, ShiftAssignment
from ..resources import LeaveRequestResource, SchedulingSettingsResource
from ..scope import OFFICE, PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d

LOOKS = ('classic', 'next')


class YesterdaysWorkTests(PlanCase):
    """HR-12: finished work belongs to the day it ended on."""

    def worked(self, day, first=6, last=14):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(day, first), clock_out=at(day, last), via='self')

    def test_a_shift_of_yesterday_is_not_on_todays_board(self):
        self.raw(MON, self.early)
        self.worked(MON)
        self.assertEqual(self.state(at(MON, 15)), 'done')
        self.assertIsNone(self.board_row(at(TUE, 8)))
        self.assertEqual(read.board(self.lead, at(TUE, 8), PRODUCTION).unplanned_done, 0)

    def test_unplanned_work_of_today_still_is(self):
        self.worked(WED, 7, 9)
        self.assertEqual(self.state(at(WED, 12)), 'done')
        self.assertEqual(read.board(self.lead, at(WED, 12), PRODUCTION).unplanned_done, 1)

    def test_a_night_that_ended_this_morning_is_of_today(self):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 22), clock_out=at(WED, 6), via='self')
        self.assertEqual(self.state(at(WED, 8)), 'done')


class NewestLeaveTests(PlanCase):
    """HR-13: the requests of a tab are paged; what is decided shows the newest first, what waits the first to start."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, LeaveRequestResource, 'page_size', LeaveRequestResource.page_size)
        LeaveRequestResource.page_size = 3
        for n in range(5):
            services.file_leave(self.lead, self.person, self.annual, d(9 + n), d(9 + n))       # Monday to Friday
        self.client.force_login(self.lead)

    def days(self, **params):
        page = self.client.get(reverse('hr:production_leaverequest_list'), params)
        return [row['request'].first_day.day for row in page.context['objects']]

    def test_pending_the_first_to_start_first(self):
        self.assertEqual([self.days(), self.days(page='2')], [[9, 10, 11], [12, 13]])

    def test_the_other_tabs_the_newest_first(self):
        for request in LeaveRequest.objects.all():
            services.decide_leave(self.lead, request, True)
        for tab in ('approved', 'all'):
            with self.subTest(tab=tab):
                self.assertEqual([self.days(tab=tab), self.days(tab=tab, page='2')], [[13, 12, 11], [10, 9]])

    def test_the_pages_are_offered_in_both_looks_and_keep_the_tab_and_the_search(self):
        for ui in LOOKS:
            page = self.client.get(reverse('hr:production_leaverequest_list'), {'tab': 'all', 'q': 'ola', 'ui': ui})
            self.assertEqual(page.context['page'].paginator.num_pages, 2)
            self.assertIn('tab=all', page.context['pager_query'])
            self.assertIn('q=ola', page.context['pager_query'])
            self.assertContains(page, 'page=2')


class NoneInThisPartTests(PlanCase):
    """A list that opens on a part of its records said "No leave requests yet" when that part was empty."""

    def said(self, route, **query):
        """What the empty list says in each look: (title, the address it leads to or None)."""
        url, found = reverse(f'hr:production_{route}_list'), set()
        for ui in LOOKS:
            page = self.client.get(url, {**query, 'ui': ui})
            context = page.context
            if ui == 'next':
                empty = context['props']['empty']
                found.add((empty['title'], empty['link'] and empty['link']['href']))
            else:
                title = re.search(r'<div class="empty">.*?<h2>(.*?)</h2>', page.content.decode(), re.S).group(1)
                back = context['way_back'] if context['filtered_out'] else None
                found.add((title, back and back['href']))
                if back:
                    self.assertContains(page, f'href="{back["href"]}"')
        self.assertEqual(len(found), 1, 'the two looks say the same')
        return found.pop()

    def test_leave_with_none_waiting(self):
        self.client.force_login(self.lead)
        self.assertEqual(self.said('leaverequest'), ('No leave requests yet', None))
        services.decide_leave(self.lead, services.file_leave(self.lead, self.person, self.annual, d(9), d(9)), True)
        self.assertEqual(self.said('leaverequest'),
                         ('No leave requests match these filters', f'{reverse("hr:production_leaverequest_list")}?tab=all'))

    def test_attendance_with_none_in_the_last_days(self):
        self.client.force_login(self.lead)
        self.assertEqual(self.said('attendancerecord'), ('No attendance records yet', None))
        long_ago = at(MON, 6) - timedelta(days=60)
        AttendanceRecord.objects.create(employee=self.person, clock_in=long_ago, clock_out=long_ago + timedelta(hours=8), via='self')
        self.assertEqual(self.said('attendancerecord'), ('No attendance records match these filters', None))
        self.assertEqual(self.said('attendancerecord', to='2020-01-01'),
                         ('No attendance records match these filters', reverse('hr:production_attendancerecord_list')))


class SearchKeptTests(PlanCase):
    """HR-16: the week and page links of the schedule and the overview keep the search and the department."""

    def test_every_link(self):
        from .. import units
        for n in range(60):
            place(employee(f'E-{600 + n}', f'Many{n:02}'), self.dept_a)
        self.client.force_login(self.lead)
        chosen = units.token(self.dept_a)
        for name in ('shiftassignment_list', 'overview'):
            for ui in LOOKS:
                with self.subTest(page=name, ui=ui):
                    response = self.client.get(reverse(f'hr:production_{name}'), {
                        'q': 'Many', 'department': chosen, 'week': MON.isoformat(), 'ui': ui})
                    if name == 'shiftassignment_list' and ui == 'next':
                        props = response.context['props']
                        links = [props['week']['previous']['href'], props['week']['next']['href'],
                                 *(link['href'] for link in props['line']['links'])]
                    else:
                        page, chips = re.subn(r'<ul class="ui-in-force">.*?</ul>', '', response.content.decode(), flags=re.S)
                        self.assertEqual(chips, 1 if ui == 'next' else 0)            # held for themselves below
                        links = [link.replace('&amp;', '&') for link in re.findall(r'href="(\?[^"]*week=[^"]*)"', page)]
                    self.assertEqual(len(links), 3)
                    asked = [parse_qs(urlparse(link).query) for link in links]
                    self.assertEqual({(tuple(one['q']), tuple(one['department'])) for one in asked}, {(('Many',), (chosen,))})
                    self.assertEqual(sorted((one['week'][0], one.get('page', ['1'])[0]) for one in asked),
                                     [('2026-02-23', '1'), ('2026-03-02', '2'), ('2026-03-09', '1')])

    def test_a_filter_taken_off_keeps_the_week_and_the_other(self):
        from .. import units
        self.client.force_login(self.lead)
        chosen = units.token(self.dept_a)
        page = self.client.get(reverse('hr:production_overview'), {
            'q': 'Ola', 'department': chosen, 'week': MON.isoformat(), 'ui': 'next'}).content.decode()
        chips = re.search(r'<ul class="ui-in-force">(.*?)</ul>', page, re.S)[1]
        asked = [parse_qs(urlparse(link.replace('&amp;', '&')).query) for link in re.findall(r'href="([^"]*)"', chips)]
        self.assertEqual({one['week'][0] for one in asked}, {MON.isoformat()})
        self.assertEqual([(one.get('q'), one.get('department')) for one in asked], [(None, [chosen]), (['Ola'], None), (None, None)])

    def test_the_overviews_two_forms_keep_each_others_choice(self):
        from .. import units
        self.client.force_login(self.lead)
        page = self.client.get(reverse('hr:production_overview'), {
            'q': 'Ola', 'department': units.token(self.dept_a), 'ui': 'classic'}).content.decode()
        self.assertIn(f'<input type="hidden" name="department" value="{units.token(self.dept_a)}">', page)
        self.assertIn('<input type="hidden" name="q" value="Ola">', page)


class EachDayTests(PlanCase):
    def test_the_figures_of_one_page_say_so(self):
        """HR-14."""
        self.client.force_login(self.lead)
        for ui in LOOKS:
            self.assertNotContains(self.client.get(reverse('hr:production_overview'), {'ui': ui}), 'the people on this page')
        for n in range(60):
            place(employee(f'E-{600 + n}', f'Many{n:02}'), self.dept_a)
        for ui in LOOKS:
            self.assertContains(self.client.get(reverse('hr:production_overview'), {'ui': ui}),
                                'Each day: the people on this page')


class ComingHolidaysTests(PlanCase):
    def test_the_settings_page_names_the_coming_ones_and_counts_the_rest(self):
        """HR-15."""
        self.boss.groups.add(self._settings_role())
        self.client.force_login(self.boss)
        url = reverse('hr:schedulingsettings_list')
        for ui in LOOKS:
            self.assertContains(self.client.get(url, {'ui': ui}), 'No holidays entered from today on.')
        Holiday.objects.create(day=d(1, 1), name='New Year past')
        for n in range(SchedulingSettingsResource.HOLIDAYS + 2):
            Holiday.objects.create(day=WED + timedelta(days=n), name=f'Coming {n:02}')
        for ui in LOOKS:
            page = self.client.get(url, {'ui': ui})
            self.assertNotContains(page, 'New Year past')
            self.assertContains(page, 'Coming 00')
            self.assertContains(page, 'Coming 09')
            self.assertNotContains(page, 'Coming 10')
            self.assertContains(page, 'and 2 more')

    def _settings_role(self):
        from farm.tests.helpers import role
        return role('Limits', 'view_schedulingsettings', 'view_holiday')


class ClearingTests(PlanCase):
    """HR-17: what a cleared selection did."""

    def clear(self, *days):
        self.client.force_login(self.lead)
        response = self.client.post(reverse('hr:production_roster_plan'), {
            'shift': 'clear', 'cells': [f'{self.person.pk}:{day.isoformat()}' for day in days]}, follow=True)
        return [str(message) for message in response.context['messages']]

    def test_it_says_how_many_plans_it_cleared(self):
        self.raw(MON, self.early)
        self.raw(TUE, None)
        self.assertEqual(self.clear(MON, WED, d(5), d(6)), ['The plan of 1 day was cleared.'])
        self.raw(MON, self.early)
        self.assertEqual(self.clear(MON, TUE), ['The plans of 2 days were cleared.'])
        self.assertEqual(self.clear(MON, TUE), ['The days you selected had no plan: nothing was cleared.'])
        self.assertFalse(ShiftAssignment.objects.exists())


class NotStartedYetTests(PlanCase):
    def test_a_person_who_starts_in_june_is_not_working_here_in_march(self):
        """HR-18."""
        coming = employee('E-JUN', 'June', on=d(1, 6))
        gone = employee('E-GON', 'Gone')
        Employee.objects.filter(pk=gone.pk).update(left_on=TUE)
        self.client.force_login(self.boss)
        url = reverse('hr:employee_list')
        for ui in LOOKS:
            with self.subTest(ui=ui):
                self.assertContains(self.client.get(url, {'q': 'June', 'ui': ui}), 'Starts 01.06.2026')
        found = {status: set(self.client.get(url, {'status': status}).context['objects']) for status in ('current', 'starts', 'left')}
        self.assertEqual((found['starts'], found['left']), ({coming}, {gone}))
        self.assertFalse(found['current'] & {coming, gone})


class NotOnTheChartTests(PlanCase):
    """HR-19: the chart draws departments, so it says who is in none, and where they are."""

    def setUp(self):
        super().setUp()
        self.boss.groups.add(self._chart_role())
        self.loose = [employee('E-L1', 'Loose1'), employee('E-L2', 'Loose2')]
        employee('E-JUN', 'June', on=d(1, 6))                      # not here yet
        Employee.objects.filter(pk=employee('E-GON', 'Gone').pk).update(left_on=TUE)

    def _chart_role(self):
        from farm.tests.helpers import role
        return role('Chart', 'view_officedepartment')

    def test_the_office_chart_counts_them_and_leads_to_them(self):
        self.assertEqual(set(read.unplaced(self.boss, OFFICE)), set(self.loose))
        self.client.force_login(self.boss)
        for ui in LOOKS:
            with self.subTest(ui=ui):
                page = self.client.get(reverse('hr:orgchart'), {'ui': ui})
                self.assertContains(page, '2 people are placed in no department, so are not on the chart.')
                url = page.context['unplaced_url']
                self.assertEqual(set(self.client.get(url).context['objects']), set(self.loose))

    def test_a_chart_with_everybody_on_it_says_nothing(self):
        for person in self.loose:
            place(person, self.dept_a)
        self.client.force_login(self.boss)
        for ui in LOOKS:
            self.assertNotContains(self.client.get(reverse('hr:orgchart'), {'ui': ui}), 'placed in no department')

    def test_who_may_not_read_people_is_told_no_number(self):
        reader = user('reader', 'view_officedepartment')
        self.client.force_login(reader)
        self.assertNotContains(self.client.get(reverse('hr:orgchart')), 'placed in no department')
