"""A night shift belongs to the day it starts on, past midnight too: who is on duty for the board and for the alarms
(hr.read.person_now), the last night before a holiday, a night given to someone else, and the night of a last day."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from farm.models import Site

from .. import read, services
from ..models import AttendanceRecord
from ..scope import OFFICE, PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, clock, d


class TheLeaveOfTheNightTests(PlanCase):
    """HR-1: leave is asked of the day the shift starts on, as the plan's rules and the schedule ask it."""

    def test_the_last_night_before_a_leave_is_worked_to_its_end(self):
        self.leave(WED, d(13))
        self.assertEqual(self.plan(TUE, self.night)[1], [])                       # the plan finds nothing wrong with it
        for moment in (at(TUE, 23), at(WED, 0), at(WED, 2), at(WED, 5, 59)):
            with self.subTest(moment=moment):
                self.assertEqual(read.on_shift(moment), {self.ola.pk})
                self.assertEqual(self.state(moment), 'absent')                    # nobody clocked in: not "on leave"
        self.assertEqual((read.on_shift(at(WED, 6)), self.state(at(WED, 6))), (set(), None))
        self.assertEqual([cell.state for cell in self.week_row(MON).cells[1:3]], ['shift', 'leave'])

    def test_a_night_begun_on_a_day_of_leave_is_someone_elses_to_its_end(self):
        self.plan(TUE, self.night)
        self.leave(TUE, TUE)
        for moment in (at(TUE, 23), at(WED, 2), at(WED, 5, 59)):
            with self.subTest(moment=moment):
                self.assertEqual((read.on_shift(moment), self.state(moment)), (set(), 'on_leave'))

    def test_the_shift_of_the_day_itself_is_judged_by_that_day(self):
        self.plan(TUE, self.night)
        self.plan(WED, self.late)
        self.leave(TUE, TUE)
        self.assertEqual((read.on_shift(at(WED, 16)), self.state(at(WED, 16))), ({self.ola.pk}, 'absent'))

    def test_a_worker_who_clocked_in_is_present_on_both_sides_of_midnight(self):
        self.leave(WED, d(13))
        self.plan(TUE, self.night)
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 21, 55), via='self')
        for moment in (at(TUE, 23), at(WED, 2)):
            with self.subTest(moment=moment):
                row = self.board_row(moment)
                self.assertEqual((row.state, row.day, row.shift), ('present', TUE, self.night))


class TheNightOfALastDayTests(PlanCase):
    """HR-2: a person whose last day is Tuesday is on duty until their night of Tuesday ends on Wednesday."""

    def setUp(self):
        super().setUp()
        self.plan(TUE, self.night)
        services.leave_company(self.lead, self.person, TUE)

    def test_on_shift_until_the_night_ends(self):
        for moment, found in ((at(TUE, 23), {self.ola.pk}), (at(WED, 2), {self.ola.pk}), (at(WED, 6), set()),
                              (at(WED, 23), set())):
            with self.subTest(moment=moment):
                self.assertEqual(read.on_shift(moment), found)

    def test_the_board_lists_them_with_their_department_and_agrees_with_the_muster(self):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 21, 55), via='self')
        for viewer in (self.lead, self.boss):
            with self.subTest(viewer=viewer.username):
                board = read.board(viewer, at(WED, 2), PRODUCTION)
                row = next(row for row in board.rows if row.employee == self.person)
                self.assertEqual((board.on_site, row.state, row.department), (1, 'present', self.dept_a))

    def test_after_the_night_they_are_listed_only_while_still_in(self):
        record = AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 21, 55), via='self')
        self.assertEqual(self.state(at(WED, 6, 30)), 'present')                   # not clocked out yet: on site
        AttendanceRecord.objects.filter(pk=record.pk).update(clock_out=at(WED, 6, 5))
        self.assertIsNone(self.state(at(WED, 6, 30)))

    def test_nobody_else_learns_of_them_and_a_day_later_nobody_does(self):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 21, 55), clock_out=at(WED, 6), via='self')
        self.assertIsNone(self.state(at(WED, 2), self.lead_b))
        self.assertNotIn(self.person, [row.employee for row in read.board(self.boss, at(WED, 2), OFFICE).rows])
        self.assertIsNone(self.state(at(WED, 12)))
        self.assertIsNone(self.state(at(d(5), 2)))

    def test_a_person_who_moved_away_is_not_shown_to_the_old_lead(self):
        """The trap of widening the day: only a last day keeps a person on the board of yesterday's lead."""
        mover = employee('E-60', 'Mover')
        place(mover, self.dept_a, until=TUE)
        place(mover, self.dept_b, start=WED)
        AttendanceRecord.objects.create(employee=mover, clock_in=at(TUE, 22), via='self')
        self.assertNotIn(mover, [row.employee for row in read.board(self.lead, at(WED, 2), PRODUCTION).rows])
        self.assertIn(mover, [row.employee for row in read.board(self.lead_b, at(WED, 2), PRODUCTION).rows])

    def test_on_the_clock_of_the_site_they_left(self):
        """The placement ended with the last day, and with it the site's clock would be lost: the night of a site west of the
        company's clock ends at its own six o'clock."""
        Site.objects.filter(pk=self.site.pk).update(timezone='America/Halifax')   # UTC-4 in the first days of March
        self.assertEqual(read.on_shift(at(WED, 9, 59)), {self.ola.pk})
        self.assertEqual(read.on_shift(at(WED, 10)), set())


class TheReadsStayFewTests(PlanCase):
    def test_the_queries_do_not_grow_with_the_people(self):
        def cost(number):
            for n in range(number):
                person = employee(f'E-{7000 + 100 * number + n}', '', '', user=user(f'n{number}x{n}'))
                place(person, self.dept_a)
                self.raw(TUE, self.night, person)
                if n % 2:
                    services.leave_company(self.boss, person, TUE)
            with CaptureQueriesContext(connection) as shift:
                self.assertGreaterEqual(len(read.on_shift(at(WED, 2))), number)
            with CaptureQueriesContext(connection) as board:
                self.assertGreaterEqual(len(read.board(self.lead, at(WED, 2), PRODUCTION).rows), number)
            return len(shift), len(board)
        cost(1)                                         # what a first reading of the process looks up once
        self.assertEqual(cost(2), cost(20))

    def test_a_mover_between_clocks_works_the_night_on_the_clock_it_began_on(self):
        """The plan's rules read each day on the clock of the site of that day (planned_shifts); so does who is on duty."""
        far = Site.objects.create(name='Halifax', code='HF', timezone='America/Halifax')
        type(self.dept_b).objects.filter(pk=self.dept_b.pk).update(site=far)
        mover = employee('E-61', '', '', user=user('mover'))
        place(mover, self.dept_b, until=TUE)
        place(mover, self.dept_a, start=WED)
        self.raw(TUE, self.night, mover)                                          # 22:00 to 06:00 in Halifax: 02:00-10:00 UTC
        self.assertEqual(read.on_shift(at(WED, 1)) & {mover.user_id}, set())
        self.assertEqual(read.on_shift(at(WED, 9)) & {mover.user_id}, {mover.user_id})
        self.assertEqual(read.on_shift(at(WED, 9)) & {mover.user_id}, {mover.user_id})
        self.assertEqual(read.on_shift(at(WED, 10) + timedelta(minutes=1)) & {mover.user_id}, set())


class TheAttendanceOfALastNightTests(PlanCase):
    """HR-3: a stretch belongs to the day it starts, so the night of a last day can be entered, corrected and clocked in to
    late; a stretch that starts after it is refused as before."""

    def setUp(self):
        super().setUp()
        self.plan(TUE, self.night)
        services.leave_company(self.lead, self.person, TUE)

    def test_a_lead_and_hr_enter_the_night_with_its_real_end(self):
        for who in (self.lead, self.boss):
            with self.subTest(who=who.username), transaction.atomic():
                record = services.enter_presence(who, self.person, at(TUE, 22), at(WED, 6), 'The reader was broken')
                self.assertEqual((record.clock_in, record.clock_out), (at(TUE, 22), at(WED, 6)))
                transaction.set_rollback(True)

    def test_a_forgotten_clock_out_is_closed_with_the_real_time(self):
        for who in (self.lead, self.boss):
            with self.subTest(who=who.username), transaction.atomic():
                left_open = AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 22), via='self')
                closed = services.correct_presence(who, left_open, at(TUE, 22), at(WED, 6), 'Forgot to clock out')
                self.assertEqual(closed.clock_out, at(WED, 6))
                transaction.set_rollback(True)

    def test_late_for_the_last_night_the_person_clocks_in_after_midnight_and_out_at_six(self):
        with clock(at(WED, 0, 10)):
            services.clock_in(self.ola)
        with clock(at(WED, 6)):
            services.clock_out(self.ola)
        with connection.cursor() as cursor:                       # the database's own rule, asked at the commit
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
        self.assertIsNone(services.employment_conflicts(self.person, self.person.joined_on, TUE))

    def test_what_starts_after_the_night_is_refused(self):
        with clock(at(WED, 6)), self.assertRaisesMessage(ValidationError, 'left on'):
            services.clock_in(self.ola)
        with self.assertRaisesMessage(ValidationError, 'left on'):
            services.enter_presence(self.boss, self.person, at(WED, 7), at(WED, 11), 'Came back')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_without_a_plan_the_clock_gives_the_day(self):
        with clock(at(d(5), 0, 10)), self.assertRaisesMessage(ValidationError, 'left on'):
            services.clock_in(self.ola)


class TheDayOfAClockInTests(PlanCase):
    """hr.read.presence_days, the day of the employment rule: held to `governing` for a clock-in no night claims."""

    def test_all_at_once_is_each_asked_alone(self):
        self.raw(TUE, self.night)
        Site.objects.filter(pk=self.site.pk).update(timezone='Asia/Tokyo')
        moments = [at(TUE, hour) for hour in range(0, 24, 3)] + [at(WED, hour) for hour in range(0, 24, 3)]
        found = read.presence_days(self.person, moments)
        self.assertEqual(found, {moment: services.punch_day(self.person, moment) for moment in moments})
        for moment in moments:
            night = at(TUE, 13) <= moment < at(TUE, 21)                           # 22:00 to 06:00 in Tokyo
            with self.subTest(moment=moment):
                self.assertEqual(found[moment], TUE if night else read.governing(self.person, moment).day)

    def test_a_last_day_costs_the_same_however_long_the_person_worked(self):
        """HR-24: it read the placement once for every stretch the person ever worked."""
        def cost(number, stretches):
            person = employee(f'E-{number}', f'Long{number}', on=d(1, 1, 2025))
            place(person, self.dept_a, d(1, 1, 2025))
            AttendanceRecord.objects.bulk_create([AttendanceRecord(
                employee=person, via='self', clock_in=at(d(1, 1, 2025) + timedelta(days=n), 6),
                clock_out=at(d(1, 1, 2025) + timedelta(days=n), 14)) for n in range(stretches)])
            with CaptureQueriesContext(connection) as queries:
                services.leave_company(self.lead, person, WED)
            return len(queries)
        cost(499, 1)                                    # what a first save of the process looks up once
        self.assertEqual(cost(500, 5), cost(501, 200))

    def test_a_stretch_past_either_end_is_still_found(self):
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(WED, 0, 5), clock_out=at(WED, 4), via='self')
        self.assertIsNone(services.employment_conflicts(self.person, WED, WED))
        self.assertIsNotNone(services.employment_conflicts(self.person, d(5), None))
        self.assertIsNotNone(services.employment_conflicts(self.person, d(1, 1), TUE))
