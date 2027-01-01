"""The limits of a working day and week that were not checked, or stood in the code (HR D2, HR-C14, LAW-17, LAW-18): the
longest day, the weekly rest, the evening before a holiday, breaks, and working time groups. All of them warn; the figures
are Shift planning settings' and the groups'."""
from dataclasses import replace
from datetime import date, time, timedelta

from django.contrib.messages import get_messages
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase
from django.urls import reverse

from core.models import AuditLog
from core.testing import delete_confirmed

from .. import read, rules, services
from ..models import Holiday, SchedulingSettings, Shift, WorkingTimeGroup
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, PlanCase, d
from .test_clock_rules import EARLY, NIGHT, SETTINGS, planned
from .test_forgotten import GOOD
from .test_scheduling_settings import SettingsTestCase, shift_data

WEEK = date(2026, 3, 2)


def codes(plan, limits=SETTINGS, holidays=(), weeks=(WEEK,)):
    return [(item.code, item.day) for item in rules.findings(plan, set(), set(holidays), limits, weeks)]


def days(shift, *numbers):
    return [planned(WEEK + timedelta(days=n), shift) for n in numbers]


class WeeklyRestTests(SimpleTestCase):
    """35 hours free in one piece in each week that has work (Working Environment Act § 10-8), as Shift planning settings say."""

    NONE = [('weekly_rest', WEEK)]

    def rest(self, plan, weeks=(WEEK,), least=2100):
        limits = replace(SETTINGS, min_weekly_rest_minutes=least, week_limit_minutes=10080, max_consecutive_days=14)
        return [item for item in codes(plan, limits, weeks=weeks) if item[0] == 'weekly_rest']

    def test_six_days_and_a_free_sunday_have_it(self):
        # Saturday 14:00 to Monday 06:00: 40 hours, whether or not Monday is planned yet
        self.assertEqual(self.rest(days(EARLY, *range(6))), [])
        self.assertEqual(self.rest(days(EARLY, *range(6), 7)), [])

    def test_a_week_worked_every_day_has_none(self):
        self.assertEqual(self.rest(days(EARLY, *range(7))), self.NONE)
        self.assertEqual(self.rest(days(EARLY, *range(-7, 10))), self.NONE)

    def test_a_free_day_between_two_nights_that_is_too_short_is_marked(self):
        # nights Monday to Thursday and Saturday, Sunday: Friday 06:00 to Saturday 22:00 is 40 hours, one night less is not
        self.assertEqual(self.rest(days(NIGHT, 0, 1, 2, 3, 5, 6, 7)), [])
        late = type(NIGHT)(starts_at=time(14), ends_at=time(22), break_minutes=0)
        plan = days(late, 0, 1, 2, 3, 4) + days(EARLY, 6, 7, 8)            # Friday 22:00 to Sunday 06:00: 32 hours
        self.assertEqual(self.rest(plan), self.NONE)
        self.assertEqual(self.rest(plan, least=1920), [])                  # the setting's figure, not one in the code

    def test_the_rest_after_the_last_shift_of_the_week_before_counts_as_far_as_it_reaches_in(self):
        plan = days(EARLY, -1, 2, 3, 4, 5, 6)                              # free Sunday 14:00 to Wednesday 06:00
        self.assertEqual(self.rest(plan), [])
        plan = days(EARLY, -1, 1, 2, 3, 4, 5, 6, 7)                        # Monday free: 30 hours of it in this week
        self.assertEqual(self.rest(plan), self.NONE)

    def test_a_week_without_work_and_a_limit_of_zero_say_nothing(self):
        self.assertEqual(self.rest(days(EARLY, 0), weeks=(WEEK + timedelta(days=7),)), [])
        self.assertEqual(self.rest(days(EARLY, *range(7)), least=0), [])


class DayAndHolidayTests(PlanCase):
    """Read through the plan's own path: the wall clock of the site, the settings and the holidays."""

    def found(self, day, shift):
        return [item.code for item in services.evaluate(self.person, {day: shift})]

    def test_a_shift_longer_than_the_longest_day_is_marked_by_its_working_time(self):
        long = Shift.objects.create(name='Long', code='LONG', starts_at=time(6), ends_at=time(16), break_minutes=60)
        self.assertEqual(self.found(d(5), long), [])                       # 9 hours exactly
        self.settings(max_day_minutes=539)
        self.assertEqual(self.found(d(5), long), ['day_hours'])
        _plan, warnings = self.plan(d(5), long)                            # saved, and said
        self.assertIn('The working day is longer than the longest allowed.', [rules.text(item) for item in warnings])
        self.assertEqual(self.codes(MON), [(d(5), 'day_hours')])

    def test_a_night_that_ends_on_a_holiday_works_on_it(self):
        Holiday.objects.create(day=d(6), name='Holiday')
        self.assertEqual(self.found(d(5), self.night), ['holiday_work'])   # Thursday 22:00 to Friday 06:00
        self.assertEqual(self.found(d(4), self.night), [])
        to_midnight = Shift.objects.create(name='Evening', code='EVE', starts_at=time(16), ends_at=time(0))
        self.assertEqual(self.found(d(5), to_midnight), ['holiday_eve'])   # over at midnight: the evening alone

    def test_the_evening_before_a_holiday_counts_from_the_settings_hour(self):
        Holiday.objects.create(day=d(6), name='Holiday')
        self.assertEqual(self.found(d(5), self.late), ['holiday_eve'])     # 15:00 to 23:00
        self.assertEqual(self.found(d(5), self.early), [])
        self.settings(holiday_eve_from=time(12))
        self.assertEqual(self.found(d(5), self.early), ['holiday_eve'])
        self.settings(holiday_eve_from=None)
        self.assertEqual(self.found(d(5), self.late), [])

    def test_the_schedule_marks_the_sunday_before_a_monday_holiday(self):
        Holiday.objects.create(day=d(9), name='Holiday')
        self.raw(d(8), self.night)
        self.assertEqual(self.codes(MON), [(d(8), 'holiday_work')])

    def test_the_week_without_a_weekly_rest_is_marked_beside_its_total(self):
        self.settings(max_consecutive_days=14, standard_week_minutes=10000)
        for n in range(7):
            self.raw(MON + timedelta(days=n), self.early)
        row = self.week_row(MON)
        self.assertEqual(([item.code for item in row.week_findings], self.codes(MON)), (['weekly_rest'], []))
        self.client.force_login(self.lead)
        said = 'The week has no continuous rest as long as the shortest weekly rest.'
        for ui in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat(), 'ui': ui}), said)


class BreakTests(SettingsTestCase):
    """LAW-18: a shift that needs a break and has none, or too short a one, is saved with a warning."""

    def said(self, **values):
        code = values.setdefault('code', 'B1')
        page = self.client.post(reverse('hr:shift_create'), shift_data(**values), follow=True)
        self.assertTrue(Shift.objects.filter(code=code).exists())
        return self.warned(page)

    def warned(self, page):
        """The warnings of the page the save leads to: read there, so the next save's page has only its own."""
        return [str(message) for message in page.context['messages'] if message.level_tag == 'warning']

    def test_no_break_in_a_shift_over_five_and_a_half_hours(self):
        self.assertEqual(self.said(ends_at='12:00', break_minutes='0'),
                         ['A shift this long needs a break (Shift planning settings, Breaks): Morning has none.'])
        self.assertEqual(self.said(code='B2', ends_at='11:30', break_minutes='0'), [])
        self.assertEqual(self.said(code='B3', ends_at='12:00', break_minutes='10'), [])

    def test_half_an_hour_from_eight_hours_of_work(self):
        self.assertEqual(self.said(ends_at='14:30', break_minutes='20'),
                         ['A shift with this much work needs a break of at least 30 min (Shift planning settings, Breaks): Morning '
                          'has 20 min.'])
        self.assertEqual(self.said(code='B2', ends_at='14:30', break_minutes='30'), [])

    def test_an_edit_says_it_too_and_the_figures_are_the_settings(self):
        shift = Shift.objects.create(name='Morning', code='MORN', starts_at=time(6), ends_at=time(14), break_minutes=30)
        def edit(**values):
            shift.refresh_from_db()
            return self.warned(self.client.post(reverse('hr:shift_edit', args=[shift.pk]),
                                                {**shift_data(**values), 'version': shift.version}, follow=True))
        self.assertEqual(len(edit(break_minutes='0')), 1)
        SchedulingSettings.objects.update(break_after_minutes=480, long_day_minutes=600)
        self.assertEqual(edit(break_minutes='0', name='Dawn'), [])


class LooserSettingsTests(SettingsTestCase):
    """LAW-18: a limit set looser than the one it starts with, which follows the law, is saved, said and logged."""

    def post(self, **values):
        row = SchedulingSettings.objects.get()
        response = self.client.post(reverse('hr:schedulingsettings_edit', args=[row.pk]),
                                    {**GOOD, 'forgotten_after_hours': '16', 'version': str(row.version), **values})
        self.assertEqual(response.status_code, 302)
        return [str(message) for message in get_messages(response.wsgi_request) if message.level_tag == 'warning']

    def test_it_is_said_after_the_save_and_on_the_page_and_logged(self):
        self.assertEqual(self.post(max_consecutive_days='5'), [])
        said = self.post(min_rest_minutes='480')
        self.assertEqual(said, ['Looser than the starting values, which follow the Working Environment Act: Minimum rest between '
                                'shifts (minutes): 480 (660). This needs a written agreement that allows it.'])
        self.assertEqual(SchedulingSettings.get().min_rest_minutes, 480)
        self.assertEqual(AuditLog.objects.filter(entity_type='scheduling settings').first().changes[
            'Minimum rest between shifts (minutes)'], ['660', '480'])
        for ui in ('classic', 'next'):
            page = self.client.get(reverse('hr:schedulingsettings_list'), {'ui': ui})
            self.assertContains(page, 'Minimum rest between shifts (minutes): looser than the starting value (660)')
            self.assertNotContains(page, 'Standard week (minutes): looser')

    def test_stricter_is_not_looser_whichever_way_the_figure_points(self):
        self.assertEqual(self.post(standard_week_minutes='2250', min_rest_minutes='720', min_weekly_rest_minutes='2160',
                                   break_after_minutes='300', long_break_minutes='45', max_day_minutes='480'), [])
        self.assertIn('Standard week (minutes): 2460 (2400)', self.post(standard_week_minutes='2460')[0])


class WorkingTimeGroupTests(PlanCase):
    """LAW-17: a person's ordinary week and longest day are their group's; nobody's change until HR puts them in one."""

    def group(self, **values):
        return WorkingTimeGroup.objects.create(**{'name': 'Rota', 'code': 'ROTA', 'week_minutes': 1800, **values})

    def join(self, group):
        type(self.person).objects.filter(pk=self.person.pk).update(working_time_group=group)
        self.person.refresh_from_db()

    def test_three_groups_are_there_to_be_confirmed_and_nobody_is_in_one(self):
        self.assertEqual(list(WorkingTimeGroup.objects.order_by('code').values_list(
            'code', 'week_minutes', 'averaging_weeks', 'max_day_minutes', 'max_week_minutes', 'status')), [
            ('AVERAGED', 2400, 52, 600, 2880, 'inactive'), ('SHIFT36', 2160, 1, 540, 2880, 'active'),
            ('SHIFT38', 2280, 1, 540, 2880, 'active')])
        self.assertIsNone(self.person.working_time_group)

    def test_the_week_and_the_day_of_the_group_are_the_ones_warned_of(self):
        for n in range(4):
            self.raw(MON + timedelta(days=n), self.early)
        change = {MON + timedelta(days=4): self.early}                       # 5 x 7.5 h = 37.5 h
        self.assertEqual(services.evaluate(self.person, change), [])
        self.join(self.group(max_day_minutes=420))
        self.assertEqual([(item.code, item.detail) for item in services.evaluate(self.person, change)],
                         [('day_hours', 450), ('week_hours', 2250)])
        self.plan(MON + timedelta(days=4), self.early)
        self.assertEqual([item.code for item in self.week_row(MON).week_findings], ['week_hours'])
        row = next(row for row in read.overview(self.lead, MON).rows if row.employee == self.person)
        self.assertEqual((row.standard_minutes, row.over_minutes, row.average_minutes), (1800, 450, None))

    def test_averaged_hours_are_held_to_the_longest_week_and_compared_by_their_average(self):
        self.join(self.group(averaging_weeks=4, max_week_minutes=2700))
        for n in range(5):
            self.raw(MON + timedelta(days=n), self.early)                    # 37.5 h now
        for n in range(2):
            self.raw(MON + timedelta(days=n - 14), self.early)               # 15 h a fortnight ago; no plan last week
        self.raw(MON - timedelta(days=28), self.early)                       # before the period
        self.assertEqual(self.week_row(MON).week_findings, [])               # under the longest single week
        row = next(row for row in read.overview(self.lead, MON).rows if row.employee == self.person)
        self.assertEqual((row.average_minutes, row.averaged, row.averaging_weeks, row.over_minutes),
                         ((2250 + 900) // 2, 2, 4, (2250 + 900) // 2 - 1800))
        self.client.force_login(self.lead)
        for ui in ('classic', 'next'):
            page = self.client.get(reverse('hr:production_overview'), {'week': MON.isoformat(), 'ui': ui})
            self.assertContains(page, 'ordinary week 30 h')
            self.assertContains(page, 'average 26.3 h over 2 planned weeks of 4')
        self.settings(max_consecutive_days=14)
        self.raw(MON + timedelta(days=5), self.night)                        # 45.5 h: over the longest single week
        self.assertIn('week_hours', [item.code for item in self.week_row(MON).week_findings])

    def test_the_queries_of_the_overview_do_not_grow_with_the_averaged_people(self):
        group = self.group(averaging_weeks=4)
        def add(first, count):
            for n in range(first, first + count):
                person = employee(f'E-7{n:03}', f'Rota{n}')
                place(person, self.dept_a)
                type(person).objects.filter(pk=person.pk).update(working_time_group=group)
                self.raw(MON, self.early, person)
        add(0, 2)
        read.overview(self.lead, MON)
        with self.assertNumQueries(self._queries()):
            add_nothing = read.overview(self.lead, MON)
        add(10, 12)
        self.assertGreater(len(read.overview(self.lead, MON).rows), len(add_nothing.rows))
        self.assertEqual(self._queries(), self._first)

    def _queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as queries:
            read.overview(self.lead, MON)
        if not hasattr(self, '_first'):
            self._first = len(queries)
        return len(queries)

    def test_the_group_is_chosen_on_the_persons_form_shown_on_their_page_and_logged(self):
        group, gone = self.group(), self.group(name='Old', code='OLD', status='inactive')
        self.client.force_login(self.boss)
        url = reverse('hr:production_employee_edit', args=[self.person.pk])
        offered = list(self.client.get(url).context['form'].fields['working_time_group'].queryset)
        self.assertIn(group, offered)
        self.assertNotIn(gone, offered)
        self.client.post(url, {'employee_number': 'E-50', 'user': str(self.ola.pk), 'first_name': '', 'last_name': '',
                               'employment_type': 'staff', 'joined_on': self.person.joined_on.isoformat(), 'left_on': '',
                               'working_time_group': str(group.pk), 'department': '', 'title': '', 'from_day': '',
                               'version': str(self.person.version)})
        self.person.refresh_from_db()
        self.assertEqual(self.person.working_time_group, group)
        entry = AuditLog.objects.filter(entity_type='employee', entity_id=str(self.person.pk)).first()
        self.assertEqual(entry.changes, {'Working time group': [None, 'Rota (ROTA)']})
        self.assertContains(self.client.get(reverse('hr:production_employee_detail', args=[self.person.pk])), 'Rota')

    def test_the_rules_of_a_group(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.group(week_minutes=3000)                                    # over its longest single week
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.group(averaging_weeks=53)


class WorkingTimeGroupPageTests(SettingsTestCase):
    DATA = {'name': 'Rota', 'code': 'rota', 'week_minutes': '2280', 'averaging_weeks': '1', 'max_day_minutes': '540',
            'max_week_minutes': '2880', 'basis': 'Agreement of 01.02.2026', 'status': 'active'}

    def setUp(self):
        super().setUp()
        self.keeper = user('keeper', 'view_schedulingsettings', 'view_workingtimegroup', 'add_workingtimegroup',
                           'change_workingtimegroup', 'delete_workingtimegroup', group='Keeper role')
        self.client.force_login(self.keeper)

    def test_a_group_is_made_changed_and_deleted_on_its_pages(self):
        self.client.post(reverse('hr:workingtimegroup_create'), self.DATA)
        group = WorkingTimeGroup.objects.get(code='ROTA')
        self.assertEqual((group.week_minutes, group.basis, group.created_by), (2280, 'Agreement of 01.02.2026', self.keeper))
        self.client.post(reverse('hr:workingtimegroup_edit', args=[group.pk]), {**self.DATA, 'week_minutes': '2160', 'version': '1'})
        group.refresh_from_db()
        self.assertEqual((group.week_minutes, group.version), (2160, 2))
        self.assertContains(self.client.post(reverse('hr:workingtimegroup_create'), self.DATA),
                            'Another working time group already uses this code.')
        self.assertContains(self.client.post(reverse('hr:workingtimegroup_create'), {**self.DATA, 'code': 'X', 'week_minutes': '2900'}),
                            'The longest single week cannot be shorter than the week.')
        for ui in ('classic', 'next'):
            page = self.client.get(reverse('hr:workingtimegroup_list'), {'ui': ui})
            self.assertContains(page, 'Agreement of 01.02.2026')
        delete_confirmed(self.client, reverse('hr:workingtimegroup_delete', args=[group.pk]))
        self.assertFalse(WorkingTimeGroup.objects.filter(pk=group.pk).exists())

    def test_a_group_with_people_in_it_is_not_deleted(self):
        group = WorkingTimeGroup.objects.get(code='SHIFT38')
        person = employee('E-90', 'Rota')
        type(person).objects.filter(pk=person.pk).update(working_time_group=group)
        delete_confirmed(self.client, reverse('hr:workingtimegroup_delete', args=[group.pk]))
        self.assertTrue(WorkingTimeGroup.objects.filter(pk=group.pk).exists())
        self.assertEqual(self.client.get(reverse('hr:workingtimegroup_list')).context['objects'][0].people, 0)
        self.assertEqual({item.code: item.people for item in self.client.get(reverse('hr:workingtimegroup_list')).context['objects']},
                         {'AVERAGED': 0, 'SHIFT36': 0, 'SHIFT38': 1})

    def test_the_settings_page_lists_the_groups_and_leads_to_them(self):
        for ui in ('classic', 'next'):
            page = self.client.get(reverse('hr:schedulingsettings_list'), {'ui': ui})
            self.assertContains(page, 'Shift, night or weekend work (SHIFT38) · 38 h')
            self.assertContains(page, 'averaged over 52 weeks · Inactive')
            self.assertContains(page, reverse('hr:workingtimegroup_list'))
