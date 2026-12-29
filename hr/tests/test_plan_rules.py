"""What the rules of a plan say, and to whom: across the week's border, for the plan just made and not for an old one beside
it, without the days on leave, and when a shift's own times are changed."""
from datetime import time

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .. import read, services
from ..models import Shift, ShiftAssignment
from ..scope import PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, d


class AcrossTheWeeksBorderTests(PlanCase):
    """HR-4: the schedule shows what the save warned of, when the other day lies in the week before."""

    def setUp(self):
        super().setUp()
        for n in (7, 8):                                                 # Saturday and Sunday, 15 to 23
            self.raw(d(n), self.late)
        for n in range(9, 15):                                           # Monday to Saturday, 6 to 14: eight days in a row
            self.raw(d(n), self.early)

    def test_a_short_rest_and_a_long_run_over_sunday_night_are_shown_to_each_reader(self):
        for who, realm in ((self.lead, PRODUCTION), (self.boss, PRODUCTION), (self.boss, None)):
            with self.subTest(who=who.username, realm=realm):
                found = self.codes(d(9), who, realm)
                self.assertIn((d(9), 'rest_short'), found)
                self.assertIn((d(13), 'consecutive_days'), found)        # the 7th day in a row, the limit is 6

    def test_the_page_says_it_in_both_looks(self):
        self.client.force_login(self.lead)
        for ui in ('classic', 'next'):
            with self.subTest(ui=ui):
                page = self.client.get(reverse('hr:production_shiftassignment_list'), {'week': '2026-03-09', 'ui': ui})
                self.assertContains(page, 'The rest since the last shift is shorter than the minimum.')

    def test_a_day_of_another_leads_team_is_not_told_of(self):
        """The person was department B's until Sunday: lead A's Monday has no neighbour lead A may know of."""
        mover = employee('E-60', 'Mover')
        place(mover, self.dept_b, until=d(8))
        place(mover, self.dept_a, start=d(9))
        self.raw(d(8), self.late, mover)
        self.raw(d(9), self.early, mover)
        rows = {row.employee: row for row in read.week(self.lead, d(9), realm=PRODUCTION).rows}
        self.assertEqual([item.code for cell in rows[mover].cells for item in cell.findings], [])
        self.assertEqual(rows[mover].department, self.dept_a)

    def test_a_person_reached_only_in_a_neighbouring_week_is_no_row(self):
        mover = employee('E-61', 'Gone')
        place(mover, self.dept_a, until=d(8))
        place(mover, self.dept_b, start=d(9))
        self.assertNotIn(mover, [row.employee for row in read.week(self.lead, d(9), realm=PRODUCTION).rows])
        self.assertIn(mover, [row.employee for row in read.week(self.lead, MON, realm=PRODUCTION).rows])


class TheRunASaveJoinsTests(PlanCase):
    """HR-5: the day that joins two runs is told of the run it makes, in whichever week that run passes the limit."""

    def test_the_sunday_that_joins_two_runs(self):
        for n in (6, 7, 9, 10, 11, 12, 13, 14):
            self.raw(d(n), self.early)
        self.assertEqual([(w.code, w.detail) for w in self.plan(d(8), self.early)[1]], [('consecutive_days', 9)])

    def test_a_day_that_is_in_no_long_run_is_not_told_of_one(self):
        for n in range(2, 9):                                            # Monday to Sunday: seven days
            self.raw(d(n), self.early)
        self.assertEqual(self.plan(d(10), self.early)[1], [])


class OneConflictAtATimeTests(PlanCase):
    """HR-6: a day is taken off the plan whatever else is wrong in the week, and a good day beside an old conflict stands."""

    def two_short_rests(self):
        for day, shift in ((MON, self.night), (TUE, self.late), (d(5), self.night), (d(6), self.late)):
            self.raw(day, shift)

    def taken(self, *cells, shift):
        """The cells written by the batch, or the refusal's words."""
        with transaction.atomic():
            try:
                services.plan_shifts(self.lead, [(self.person, day) for day in cells], shift)
                return 'done'
            except ValidationError as error:
                return error.messages
            finally:
                transaction.set_rollback(True)

    def test_a_short_rest_is_cleared_with_the_rule_on_block(self):
        self.settings(rest_rule='block')
        self.two_short_rests()
        for name, shift in (('clear', services.CLEAR), ('off', None)):
            with self.subTest(name):
                self.assertEqual(self.taken(TUE, shift=shift), 'done')
        services.clear_day(self.lead, ShiftAssignment.objects.get(day=TUE), '1')       # the dialog's Delete
        self.assertFalse(ShiftAssignment.objects.filter(day=TUE).exists())

    def test_overlaps_a_shift_edit_left_are_cleared_one_by_one(self):
        self.two_short_rests()
        Shift.objects.filter(pk=self.late.pk).update(starts_at='05:00', ends_at='13:00')       # overlaps 22 to 06
        for cells in ((TUE,), (d(6),), (TUE, d(6))):
            for shift in (services.CLEAR, None):
                with self.subTest(cells=cells, shift=shift):
                    self.assertEqual(self.taken(*cells, shift=shift), 'done')

    def test_a_good_day_beside_an_old_conflict_is_planned(self):
        self.settings(rest_rule='block')
        self.two_short_rests()
        self.assertEqual(self.taken(d(8), shift=self.late), 'done')

    def test_the_conflict_a_save_makes_is_refused_from_either_side(self):
        self.settings(rest_rule='block')
        self.raw(TUE, self.night)
        self.assertEqual(self.taken(WED, shift=self.late), ['The rest since the last shift is shorter than the minimum.'])
        ShiftAssignment.objects.all().delete()
        self.raw(WED, self.late)
        self.assertEqual(self.taken(TUE, shift=self.night), ['The rest since the last shift is shorter than the minimum.'])

    def test_a_batch_that_makes_one_itself_is_refused(self):
        self.settings(min_rest_minutes=1000, rest_rule='block')          # 16 hours lie between two early shifts: 960 minutes
        self.assertNotEqual(self.taken(MON, TUE, shift=self.early), 'done')


class DaysOnLeaveTests(PlanCase):
    """HR-10: a shift on a day of approved leave is not worked by this person: no hours, no day in a row, no short rest."""

    def test_a_week_on_leave_is_no_planned_hours(self):
        for n in range(2, 7):
            self.plan(d(n), self.early)
        self.assertEqual(self.week_row(MON).planned_minutes, 5 * 450)
        self.leave(d(2), d(6))
        row = next(row for row in read.overview(self.lead, MON, realm=PRODUCTION).rows if row.employee == self.person)
        self.assertEqual((row.working, row.leave, row.planned_minutes), (0, 5, 0))

    def test_two_days_worked_beside_four_on_leave_warn_of_nothing(self):
        self.settings(max_consecutive_days=5)
        for n in range(2, 7):
            self.plan(d(n), self.early)
        self.leave(d(2), d(5))
        self.assertEqual(self.plan(d(7), self.early)[1], [])
        row = self.week_row(MON)
        self.assertEqual((row.week_findings, row.planned_minutes), ([], 2 * 450))

    def test_the_rest_after_a_night_someone_else_covers_is_not_short(self):
        self.plan(TUE, self.night)
        self.leave(TUE, TUE)
        self.assertEqual(self.plan(WED, self.late)[1], [])

    def test_an_overlap_with_it_is_still_refused(self):
        """The leave may be cancelled, and then both shifts stand."""
        small_hours = Shift.objects.create(name='Small hours', code='SMALL', starts_at=time(2), ends_at=time(10))
        self.plan(TUE, self.night)
        self.leave(TUE, TUE)
        with self.assertRaisesMessage(ValidationError, 'overlaps'):
            self.plan(WED, small_hours)


class AShiftsOwnTimesTests(PlanCase):
    """HR-8: a plan keeps no hours of its own, so a shift that was worked keeps its times; one that is only planned may
    change, and the save says which coming days break a rule by it."""

    def edit(self, shift, **changes):
        self.client.force_login(self.shift_editor)
        data = {'name': shift.name, 'code': shift.code, 'starts_at': shift.starts_at.strftime('%H:%M'),
                'ends_at': shift.ends_at.strftime('%H:%M'), 'break_minutes': str(shift.break_minutes),
                'grace_minutes': str(shift.grace_minutes), 'tone': str(shift.tone), 'status': 'active', 'version': '1', **changes}
        response = self.client.post(reverse('hr:shift_edit', args=[shift.pk]), data, follow=True)
        form = response.context.get('form')
        return [str(message) for message in response.context['messages']], dict(form.errors) if form is not None else {}

    def setUp(self):
        super().setUp()
        self.shift_editor = user('shiftadmin', 'view_shift', 'change_shift', group='Shift role')

    def test_a_worked_shift_keeps_its_times_and_the_refusal_says_the_way(self):
        for n in range(16, 21):
            self.raw(d(n, 2), self.early)
        for name, value in (('starts_at', '05:00'), ('ends_at', '18:00'), ('break_minutes', '0')):
            with self.subTest(field=name):
                _said, errors = self.edit(self.early, **{name: value})
                self.assertIn('with its own code', ' '.join(errors[name]))
        self.assertEqual(self.week_row(d(16, 2)).planned_minutes, 5 * 450)
        self.early.refresh_from_db()
        self.assertEqual((self.early.ends_at.hour, self.early.version), (14, 1))

    def test_its_name_grace_colour_and_status_stay_free(self):
        self.raw(d(16, 2), self.early)
        _said, errors = self.edit(self.early, name='Morning', grace_minutes='10', tone='3', status='inactive')
        self.assertEqual(errors, {})
        self.early.refresh_from_db()
        self.assertEqual((self.early.name, self.early.status), ('Morning', 'inactive'))

    def test_the_overlaps_a_change_makes_in_the_coming_plans_are_said(self):
        self.raw(d(9), self.night)
        self.raw(d(10), self.late)
        said, errors = self.edit(self.late, starts_at='05:00', ends_at='13:00')
        self.assertEqual(errors, {})
        self.assertIn('1 coming day planned on this shift now breaks a rule: This shift overlaps another shift of the '
                      'person. Look at it on the Shift schedule.', said)
        self.assertNotIn('Haugland', ' '.join(said))                     # who edits shifts need not be shown the people

    def test_a_change_that_breaks_nothing_new_says_nothing_new(self):
        self.raw(TUE, self.night)
        self.raw(WED, self.late)                                         # 9 hours of rest: short already
        said, errors = self.edit(self.late, starts_at='15:30', ends_at='23:30')
        self.assertEqual((errors, [text for text in said if 'rule' in text]), ({}, []))

    def test_the_check_costs_the_same_for_few_and_many_people(self):
        def cost(number, code):
            shift = Shift.objects.create(name=code, code=code, starts_at=time(7), ends_at=time(15))
            for n in range(number):
                person = employee(f'E-{code}{n}', f'{code}{n}')
                place(person, self.dept_a)
                self.raw(d(9), shift, person)
            before = Shift.objects.get(pk=shift.pk)
            shift.ends_at = before.ends_at.replace(hour=16)
            with CaptureQueriesContext(connection) as queries:
                services.shift_changed(before, shift)
            return len(queries)
        cost(1, 'ONE')                                  # what a first reading of the process looks up once
        self.assertEqual(cost(2, 'FEW'), cost(25, 'MANY'))
