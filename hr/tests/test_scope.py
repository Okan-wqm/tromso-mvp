"""The team scope: who reaches whom, by function and by URL. Out of scope is a 404 on every verb, by address and by query,
and nothing is written or logged."""
from datetime import date, datetime, timedelta, timezone

from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import AuditLog
from farm.models import ProductionDepartment

from .. import read, scope
from ..models import (AttendanceRecord, Employee, LeaveAllowance, LeaveType, OfficeDepartment, Posting, ShiftAssignment,
                      WorkingTimeGroup)
from ..units import token
from .helpers import user
from .helpers_people import PeopleTestCase, TOP, employee, place
from core.testing import delete_confirmed

DAY = date(2026, 3, 2)


class TeamFunctionTests(PeopleTestCase):
    def names(self, person, day=None):
        return sorted(e.last_name for e in scope.team(person, day))

    def test_a_manager_reaches_the_people_placed_in_their_department_that_day(self):
        self.assertEqual(self.names(self.lead_a, DAY), ['Alfa'])
        self.assertEqual(self.names(self.lead_b, DAY), ['Bravo'])
        self.assertEqual(self.names(self.client_user(), DAY), [])

    def client_user(self):
        return user('nobody')

    def test_a_person_always_reaches_themselves(self):
        account = get_user_model().objects.create_user('ann', 'ann@example.com', 'x')
        Employee.objects.filter(pk=self.in_a.pk).update(user=account, first_name='', last_name='')
        self.assertEqual([e.pk for e in scope.team(account, DAY)], [self.in_a.pk])

    def test_a_manager_of_an_office_department_reaches_it_and_every_department_below(self):
        boss = user('boss')
        OfficeDepartment.objects.filter(pk=self.admin_dept.pk).update(manager=boss)
        self.assertEqual(self.names(boss, DAY), ['Charlie'])               # Finance is below Administration
        OfficeDepartment.objects.filter(pk=self.admin_dept.pk).update(manager=None)
        OfficeDepartment.objects.filter(pk=self.finance.pk).update(manager=boss)
        self.assertEqual(self.names(boss, DAY), ['Charlie'])
        sibling = OfficeDepartment.objects.create(name='Legal', code='LEG', parent=self.admin_dept, site=self.site)
        place(employee('E-7', 'Golf'), sibling)
        self.assertEqual(self.names(boss, DAY), ['Charlie'])               # not the sibling department

    def test_everyone_reaches_every_employee(self):
        self.assertEqual(self.names(self.hr, DAY), ['Alfa', 'Bravo', 'Charlie'])

    def test_a_deleted_department_or_placement_gives_no_team(self):
        placing = Posting.objects.get(employee=self.in_a)
        placing.soft_delete(self.hr)
        self.assertEqual(self.names(self.lead_a, DAY), [])
        placing.is_deleted = False
        placing.save()
        self.assertEqual(self.names(self.lead_a, DAY), ['Alfa'])
        self.dept_a.soft_delete(self.hr)
        self.assertEqual(self.names(self.lead_a, DAY), [])

    def test_a_deleted_employee_is_nobodys(self):
        self.in_a.soft_delete(self.hr)
        self.assertEqual(self.names(self.lead_a, DAY), [])

    def test_a_person_who_moved_belongs_to_the_old_manager_before_the_move_and_the_new_one_from_it(self):
        mover = employee('E-8', 'Hotel')
        place(mover, self.dept_a, TOP, date(2026, 3, 31))
        place(mover, self.dept_b, date(2026, 4, 1))
        self.assertEqual(self.names(self.lead_a, date(2026, 3, 31)), ['Alfa', 'Hotel'])
        self.assertEqual(self.names(self.lead_a, date(2026, 4, 1)), ['Alfa'])
        self.assertEqual(self.names(self.lead_b, date(2026, 3, 31)), ['Bravo'])
        self.assertEqual(self.names(self.lead_b, date(2026, 4, 1)), ['Bravo', 'Hotel'])
        days = scope.visible_days(self.lead_a, date(2026, 3, 30), date(2026, 4, 2))
        self.assertEqual(sorted(days[mover.pk]), [date(2026, 3, 30), date(2026, 3, 31)])
        self.assertIsNone(scope.visible_days(self.hr, date(2026, 3, 30), date(2026, 4, 2)))

    def test_the_manager_field_is_what_makes_a_team(self):
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=self.lead_b)
        self.assertEqual(self.names(self.lead_a, DAY), [])
        self.assertEqual(self.names(self.lead_b, DAY), ['Alfa', 'Bravo'])

    def test_a_manager_without_the_role_still_has_a_team_but_no_page(self):
        manager = user('plain')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=manager)
        self.assertEqual(self.names(manager, DAY), ['Alfa'])
        self.client.force_login(manager)
        self.assertEqual(self.client.get(reverse('hr:production_employee_list')).status_code, 403)


class EmployeeUrlMatrixTests(PeopleTestCase):
    """Every actor against every employee route: the verb (403) and the row (404)."""

    def status(self, actor, method, name, *args, data=None):
        self.client.logout()
        if actor is not None:
            self.client.force_login(actor)
        request = getattr(self.client, method)
        return request(reverse(name, args=args), data or {}).status_code

    def test_the_read_routes(self):
        auditor = user('auditor', 'view_employee', 'all_employee', group='Auditor role')
        root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        stranger = user('stranger')
        expect = {          # actor -> (list, detail of A's person, detail of B's person)
            'anonymous': (None, 302, 302, 302),
            'stranger': (stranger, 403, 403, 403),
            'lead_a': (self.lead_a, 200, 200, 404),
            'lead_b': (self.lead_b, 200, 404, 200),
            'hr': (self.hr, 200, 200, 200),
            'auditor': (auditor, 200, 200, 200),
            'root': (root, 200, 200, 200),
        }
        for label, (actor, listed, mine, other) in expect.items():
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_list'), listed, label)
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_detail', self.in_a.pk), mine, label)
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_detail', self.in_b.pk), other, label)
        # a production person is no Company HR row, whoever asks; an office one no Production row
        for actor in (self.hr, auditor, root):
            self.assertEqual(self.status(actor, 'get', 'hr:employee_detail', self.in_a.pk), 404)
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_detail', self.in_fin.pk), 404)
            self.assertEqual(self.status(actor, 'get', 'hr:employee_detail', self.in_fin.pk), 200)

    def test_the_write_routes_by_verb_and_row(self):
        edit_lead = user('editor', 'view_employee', 'change_employee', group='Edit role')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=edit_lead)
        expect = {          # actor -> (create GET, edit own team GET, edit other team GET)
            'lead_a (read only)': (self.lead_a, 403, 403, 403),
            'editor': (edit_lead, 403, 200, 404),
            'hr': (self.hr, 200, 200, 200),
        }
        for label, (actor, create, mine, other) in expect.items():
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_create'), create, label)
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_edit', self.in_a.pk), mine, label)
            self.assertEqual(self.status(actor, 'get', 'hr:production_employee_edit', self.in_b.pk), other, label)

    def test_there_is_no_delete_route_for_anyone(self):
        for person in (self.in_a, self.in_b):
            for actor in (self.hr, self.lead_a):
                self.client.force_login(actor)
                self.assertEqual(delete_confirmed(self.client, f'/hr/team/{person.pk}/delete/').status_code, 404)
                self.assertEqual(self.client.get(f'/hr/team/{person.pk}/delete/').status_code, 404)

    def test_the_read_pages_show_nobody_outside_the_readers_people(self):
        """An attendance record's and a shift's read page (core.crud.DetailView) follow the rows their lists show: a
        lead's own department's people, by its address too."""
        start = datetime(2026, 3, 2, 6, tzinfo=timezone.utc)
        rows = {}
        for person in (self.in_a, self.in_b):
            rows[person.pk] = (
                AttendanceRecord.objects.create(employee=person, clock_in=start, clock_out=start + timedelta(hours=8),
                                                note='Entered by the lead'),
                ShiftAssignment.objects.create(employee=person, day=DAY, shift=None))
        lead = user('reader', 'view_attendancerecord', 'view_shiftassignment', group='Lead who reads')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=lead)
        stranger = user('stranger')
        for n, name in enumerate(('attendancerecord', 'shiftassignment')):
            with self.subTest(name=name):
                route = f'hr:production_{name}_detail'
                self.assertEqual(self.status(lead, 'get', route, rows[self.in_a.pk][n].pk), 200)
                self.assertEqual(self.status(lead, 'get', route, rows[self.in_b.pk][n].pk), 404)
                self.assertEqual(self.status(stranger, 'get', route, rows[self.in_a.pk][n].pk), 403)
                self.assertEqual(self.status(None, 'get', route, rows[self.in_a.pk][n].pk), 302)

    def test_the_routes_of_the_working_time_groups(self):
        group = WorkingTimeGroup.objects.create(name='Night crew', code='NC', week_minutes=2280, averaging_weeks=1,
                                                max_day_minutes=540, max_week_minutes=2880)
        reader = user('groupreader', 'view_workingtimegroup')
        keeper = user('groupkeeper', 'view_workingtimegroup', 'add_workingtimegroup', 'change_workingtimegroup',
                      'delete_workingtimegroup')
        expect = {          # actor -> (list, create, edit, delete)
            'anonymous': (None, 302, 302, 302, 302),
            'lead_a (no right to them)': (self.lead_a, 403, 403, 403, 403),
            'reader': (reader, 200, 403, 403, 403),
            'keeper': (keeper, 200, 200, 200, 200),
        }
        for label, (actor, listed, create, edit, delete) in expect.items():
            self.assertEqual(self.status(actor, 'get', 'hr:workingtimegroup_list'), listed, label)
            self.assertEqual(self.status(actor, 'get', 'hr:workingtimegroup_create'), create, label)
            self.assertEqual(self.status(actor, 'get', 'hr:workingtimegroup_detail', group.pk), listed, label)
            self.assertEqual(self.status(actor, 'get', 'hr:workingtimegroup_edit', group.pk), edit, label)
            self.assertEqual(self.status(actor, 'get', 'hr:workingtimegroup_delete', group.pk), delete, label)

    def test_the_routes_of_extra_leave_are_for_the_holders_of_everyone(self):
        kind = LeaveType.objects.create(name='Holiday', code='HOL', annual_days=25)
        extra = LeaveAllowance.objects.create(employee=self.in_a, leave_type=kind, year=2026, days=3, note='Carried over')
        verbs = ('view_leaveallowance', 'add_leaveallowance', 'change_leaveallowance', 'delete_leaveallowance')
        lead = user('extralead', *verbs, group='Extra lead role')              # the verbs and a team, not Everyone
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=lead)
        reader = user('extrareader', 'view_leaveallowance', 'all_employee', group='Extra reader role')
        keeper = user('extrakeeper', *verbs, 'all_employee', group='Extra keeper role')
        expect = {          # actor -> (list, create, edit, delete)
            'anonymous': (None, 302, 302, 302, 302),
            'lead_a (no right to them)': (self.lead_a, 403, 403, 403, 403),
            'a lead without Everyone': (lead, 200, 403, 404, 404),
            'reader': (reader, 200, 403, 403, 403),
            'keeper': (keeper, 200, 200, 200, 200),
        }
        for label, (actor, listed, create, edit, delete) in expect.items():
            self.assertEqual(self.status(actor, 'get', 'hr:leaveallowance_list'), listed, label)
            self.assertEqual(self.status(actor, 'get', 'hr:leaveallowance_create'), create, label)
            self.assertEqual(self.status(actor, 'get', 'hr:leaveallowance_detail', extra.pk),
                             404 if actor == lead else listed, label)     # its row is another's: as the edit
            self.assertEqual(self.status(actor, 'get', 'hr:leaveallowance_edit', extra.pk), edit, label)
            self.assertEqual(self.status(actor, 'get', 'hr:leaveallowance_delete', extra.pk), delete, label)
        self.client.force_login(lead)
        self.assertNotContains(self.client.get(reverse('hr:leaveallowance_list')), 'Carried over')

    def test_the_routes_of_hours_worked(self):
        stranger, reader = user('hoursstranger'), user('hoursreader', 'view_attendancerecord')
        for name in ('hr:hours', 'hr:production_hours'):
            for data in ({}, {'format': 'csv'}, {'format': 'excel'}):
                self.assertEqual(self.status(None, 'get', name, data=data), 302, (name, data))
                self.assertEqual(self.status(stranger, 'get', name, data=data), 403, (name, data))
                self.assertEqual(self.status(reader, 'get', name, data=data), 200, (name, data))

    def test_the_route_of_norways_public_holidays(self):
        reader, keeper = user('holidayreader', 'view_holiday'), user('holidaykeeper', 'view_holiday', 'add_holiday')
        for label, (actor, expected) in {'anonymous': (None, 302), 'lead_a (no right to them)': (self.lead_a, 403),
                                         'reader': (reader, 403), 'keeper': (keeper, 200)}.items():
            self.assertEqual(self.status(actor, 'get', 'hr:holiday_norway'), expected, label)

    def test_the_routes_of_copying_a_week(self):
        stranger, reader = user('copystranger'), user('copyreader', 'view_shiftassignment', 'change_shiftassignment')
        planner = user('copyplanner', 'view_shiftassignment', 'add_shiftassignment')
        for name in ('hr:roster_copy', 'hr:production_roster_copy'):
            for label, (actor, expected) in {'anonymous': (None, 302), 'stranger': (stranger, 403), 'reader': (reader, 403),
                                             'planner': (planner, 200)}.items():
                self.assertEqual(self.status(actor, 'get', name), expected, (name, label))

    def test_the_routes_of_the_people_on_site(self):
        stranger, attendance, plans = (user('sitestranger'), user('siteattendance', 'view_attendancerecord'),
                                       user('siteplans', 'view_shiftassignment'))
        for name in ('hr:on_site', 'hr:production_on_site'):
            for label, (actor, expected) in {'anonymous': (None, 302), 'stranger': (stranger, 403),
                                             'reads attendance': (attendance, 200), 'reads the schedule': (plans, 200)}.items():
                self.assertEqual(self.status(actor, 'get', name), expected, (name, label))

    def test_the_routes_of_a_forgotten_clock_outs_time(self):
        """Who may use them on which stretch: hr/tests/test_clock_out_given.py."""
        stranger, reader = user('leftstranger'), user('leftreader', 'view_attendancerecord')
        stretch = AttendanceRecord.objects.create(employee=self.in_a, clock_in=datetime.now(timezone.utc) - timedelta(days=2), via='self')
        for prefix in ('hr:', 'hr:production_'):
            for label, (actor, give, confirm) in {'anonymous': (None, 302, 302), 'stranger': (stranger, 403, 403),
                                                  'no person of their own': (reader, 403, 403)}.items():
                self.assertEqual(self.status(actor, 'get', f'{prefix}clock_out_give'), give, (prefix, label))
                self.assertEqual(self.status(actor, 'get', f'{prefix}clock_out_confirm', stretch.pk), confirm, (prefix, label))

    def test_every_route_of_the_hr_resources_has_an_expectation(self):
        from django.urls import get_resolver
        names = sorted(name for name in get_resolver().namespace_dict['hr'][1].reverse_dict if isinstance(name, str))
        known = {'employee_list', 'employee_create', 'employee_edit', 'employee_detail',
                 'officedepartment_list', 'officedepartment_create', 'officedepartment_edit',
                 'officedepartment_delete', 'shift_list', 'shift_create', 'shift_edit', 'shift_delete', 'holiday_list',
                 'holiday_create', 'holiday_edit', 'holiday_delete', 'holiday_norway', 'schedulingsettings_list',
                 'schedulingsettings_edit', 'shiftassignment_list', 'shiftassignment_create', 'shiftassignment_edit',
                 'shiftassignment_delete', 'roster_plan', 'roster_copy', 'leaverequest_list', 'leaverequest_create', 'leaverequest_edit',
                 'leaverequest_detail', 'leaverequest_approve', 'leaverequest_reject', 'leaverequest_cancel', 'leaverequest_shorten',
                 'leavetype_list', 'leavetype_create', 'leavetype_edit', 'leavetype_delete', 'attendancerecord_list',
                 'attendancerecord_create', 'attendancerecord_edit', 'attendancerecord_delete', 'today', 'today_board', 'on_site', 'clock_out_give', 'clock_out_confirm', 'punch', 'orgchart', 'overview', 'hours',
                 'workingtimegroup_list', 'workingtimegroup_create', 'workingtimegroup_edit', 'workingtimegroup_delete',
                 'leaveallowance_list', 'leaveallowance_create', 'leaveallowance_edit', 'leaveallowance_delete',
                 # the read pages (test_the_read_pages_show_nobody_outside_the_readers_people; the company's own lists have no
                 # person on them)
                 'attendancerecord_detail', 'shiftassignment_detail', 'officedepartment_detail', 'shift_detail',
                 'holiday_detail', 'schedulingsettings_detail', 'leavetype_detail',
                 'workingtimegroup_detail', 'leaveallowance_detail'}
        # Production › Team serves the people pages again (core.crud.Mount): the same routes named with its key
        mounted = {'employee_list', 'employee_create', 'employee_edit', 'employee_detail', 'shiftassignment_list',
                   'shiftassignment_create', 'shiftassignment_edit', 'shiftassignment_delete', 'roster_plan', 'roster_copy', 'leaverequest_list',
                   'leaverequest_create', 'leaverequest_edit', 'leaverequest_detail', 'leaverequest_approve',
                   'leaverequest_reject', 'leaverequest_cancel', 'leaverequest_shorten', 'attendancerecord_list', 'attendancerecord_create',
                   'attendancerecord_edit', 'attendancerecord_delete', 'attendancerecord_detail', 'shiftassignment_detail',
                   'today', 'today_board', 'on_site', 'clock_out_give', 'clock_out_confirm', 'punch', 'orgchart', 'overview', 'hours'}
        known |= {f'production_{name}' for name in mounted}
        self.assertEqual(set(names) - known, set(), 'give every new HR route a row in the URL matrix')


class OutOfScopeWritesTests(PeopleTestCase):
    def setUp(self):
        super().setUp()
        self.editor = user('editor', 'view_employee', 'change_employee', 'view_auditlog', group='Edit role')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=self.editor)

    def snapshot(self):
        return (list(Employee.all_objects.order_by('pk').values_list('pk', 'last_name', 'version', 'is_deleted')),
                list(Posting.all_objects.order_by('pk').values_list('pk', 'valid_until', 'title', 'is_deleted')),
                AuditLog.objects.count())

    def test_an_edit_or_a_move_of_someone_in_another_team_is_a_404_and_changes_nothing(self):
        self.client.force_login(self.editor)
        before = self.snapshot()
        response = self.client.post(reverse('hr:production_employee_edit', args=[self.in_b.pk]), {
            'employee_number': 'E-2', 'last_name': 'Taken', 'first_name': 'Over', 'employment_type': 'staff',
            'joined_on': '2026-01-01', 'department': token(self.dept_a), 'title': 'Mine', 'from_day': '2026-03-01',
            'version': '1'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.snapshot(), before)

    def test_the_list_never_shows_another_team_by_search_or_by_a_widening_filter(self):
        self.client.force_login(self.editor)
        for query in ({'q': 'Bravo'}, {'department': token(self.dept_b)}, {'q': 'E-2'}, {'type': 'staff'},
                      {'status': 'current', 'department': token(self.finance)}):
            listed = {e.last_name for e in self.client.get(reverse('hr:production_employee_list'), query).context['objects']}
            self.assertNotIn('Bravo', listed, query)
            self.assertNotIn('Charlie', listed, query)

    def test_a_lead_cannot_place_their_own_person_into_a_department_that_does_not_exist_or_is_stale(self):
        self.client.force_login(self.editor)
        before = self.snapshot()
        response = self.client.post(reverse('hr:production_employee_edit', args=[self.in_a.pk]), {
            'employee_number': 'E-1', 'last_name': 'Alfa', 'first_name': 'Ann', 'employment_type': 'staff',
            'joined_on': '2026-01-01', 'department': 'production:00000000-0000-0000-0000-000000000000',
            'title': 'X', 'from_day': '2026-03-01', 'version': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('department', response.context['form'].errors)
        self.assertEqual(self.snapshot(), before)

    def test_a_lead_creating_a_person_has_no_team_to_put_them_in(self):
        creator = user('creator', 'view_employee', 'add_employee', group='Create role')
        ProductionDepartment.objects.filter(pk=self.dept_b.pk).update(manager=creator)
        self.client.force_login(creator)
        before = self.snapshot()
        response = self.client.post(reverse('hr:production_employee_create'), {
            'employee_number': 'E-50', 'last_name': 'New', 'first_name': 'Nina', 'employment_type': 'staff',
            'joined_on': '2026-02-01', 'department': token(self.dept_b), 'title': '', 'from_day': ''})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.snapshot(), before)         # the person was not created either: one transaction


class ActivityLogTests(PeopleTestCase):
    def test_the_people_are_in_the_log_for_the_holders_of_everyone_only(self):
        self.client.force_login(self.hr)
        from ..units import token as department_token
        self.client.post(reverse('hr:employee_create'), {
            'employee_number': 'E-60', 'last_name': 'Logged', 'first_name': 'Lena', 'employment_type': 'staff',
            'joined_on': '2026-02-01', 'department': department_token(self.finance), 'title': 'Clerk', 'from_day': ''})
        reader = user('reader', 'view_auditlog', group='Log role')
        auditor = user('auditor', 'view_auditlog', 'all_employee', group='Auditor role')
        self.client.force_login(reader)
        page = self.client.get(reverse('core:activity_log')).context['page']
        self.assertEqual([e.entity_type for e in page.object_list if e.entity_type in ('employee', 'placement')], [])
        self.client.force_login(auditor)
        types = {e.entity_type for e in self.client.get(reverse('core:activity_log')).context['page'].object_list}
        self.assertEqual({'employee', 'placement'} & types, {'employee', 'placement'})
        # asking for the type by the address finds nothing for the reader
        self.client.force_login(reader)
        found = self.client.get(reverse('core:activity_log'), {'type': 'employee'}).context['page'].object_list
        self.assertEqual(list(found), [])


class DepartmentHeadCountTests(PeopleTestCase):
    def counts(self, actor):
        self.client.force_login(actor)
        rows = self.client.get(reverse('hr:officedepartment_list')).context['objects']
        return {row.name: row.head_count for row in rows}

    def test_a_head_count_is_the_people_in_it_today_that_the_viewer_may_reach(self):
        everyone = self.counts(self.hr)
        self.assertEqual(everyone, {'Administration': 0, 'Finance': 1})                   # the office departments only
        self.hr_dept_viewer = user('viewer', 'view_officedepartment')
        self.assertEqual(set(self.counts(self.hr_dept_viewer).values()), {0})            # no team, no count
        lead = user('lead', 'view_officedepartment', 'view_employee', group='Lead role')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=lead)
        counts = self.counts(lead)
        self.assertEqual(counts, {'Administration': 0, 'Finance': 0})                     # their people are in Production
        production = {node.label: node.direct for site in read.org_tree(lead, read.PRODUCTION).children
                      for node in site.children}
        self.assertEqual(production, {'Hatchery A': 1, 'Nursery B': 0})

    def test_head_counts_follow_the_placements_not_a_stored_number(self):
        before = self.counts(self.hr)['Finance']
        place(employee('E-9', 'India'), self.finance, date(2026, 1, 1))
        self.assertEqual(self.counts(self.hr)['Finance'], before + 1)
        Posting.objects.filter(employee__employee_number='E-9').update(valid_until=date(2026, 1, 31))
        self.assertEqual(self.counts(self.hr)['Finance'], before)
