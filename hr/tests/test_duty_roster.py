"""The one reader of who is on shift, now or at a coming moment, and where (hr.read.DutyRoster): what the plan and the
clock-ins say of each person, the stretches nobody is on shift, nights over midnight and over the clocks' change. Who an
alarm reaches (hr.read.on_shift) is the same reader asked for one moment: hr.tests.test_on_shift, alarms.tests."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import connection
from django.test.utils import CaptureQueriesContext

from farm.models import Site

from .. import read, services
from ..models import AttendanceRecord
from ..read import DutyRoster, Gap
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, UTC, WED, PlanCase, at, clock, d

THU, FRI = d(5), d(6)
OSLO = ZoneInfo('Europe/Oslo')


class RosterCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.kari = user('kari')
        self.other = employee('E-51', '', '', user=self.kari)
        place(self.other, self.dept_b)

    def of(self, moment, person=None, **where):
        """What the reader says of one person at a moment."""
        return next((row for row in DutyRoster(moment).at(**where) if row.employee == (person or self.person)), None)

    def clocked(self, start, end=None, person=None):
        return AttendanceRecord.objects.create(employee=person or self.person, clock_in=start, clock_out=end, via='self')


class WhatThePlanSaysTests(RosterCase):
    def test_each_reason_a_person_is_or_is_not_on_shift_is_told_apart(self):
        self.raw(MON, self.early)
        self.raw(TUE, None)                                            # a day off is planned
        self.raw(THU, self.early)
        self.leave(THU, THU)
        for moment, says in ((at(MON, 10), 'on'), (at(MON, 5, 59), 'other_hours'), (at(MON, 14), 'other_hours'),
                             (at(TUE, 10), 'off'), (at(WED, 10), 'no_plan'), (at(THU, 10), 'on_leave')):
            with self.subTest(moment=moment):
                row = self.of(moment)
                self.assertEqual((row.plan, row.on_shift), (says, says == 'on'))
                self.assertEqual(read.on_shift(moment), {self.ola.pk} if says == 'on' else set())

    def test_a_coming_moment_is_read_from_the_plan_and_says_nothing_of_who_came(self):
        self.raw(THU, self.early)
        self.clocked(at(WED, 6))                                       # in now, at noon on Wednesday
        row = self.of(at(THU, 10))
        self.assertEqual((row.plan, row.shift, row.presence, row.since), ('on', self.early, None, None))
        self.assertEqual(self.of(at(WED, 12)).presence, 'in')

    def test_a_person_without_an_account_is_a_row_and_never_an_alarms_recipient(self):
        self.raw(WED, self.early, self.in_a)
        self.assertEqual(self.of(at(WED, 10), self.in_a).plan, 'on')
        self.assertEqual(DutyRoster(at(WED, 10)).on_shift(), set())

    def test_a_closed_account_is_not_on_shift_for_an_alarm(self):
        self.raw(WED, self.early)
        self.ola.is_active = False
        self.ola.save()
        self.assertEqual(self.of(at(WED, 10)).plan, 'on')
        self.assertEqual((DutyRoster(at(WED, 10)).on_shift(), read.on_shift(at(WED, 10))), (set(), set()))

    def test_a_moment_it_was_not_read_for_is_refused_rather_than_answered_empty(self):
        self.raw(FRI, self.early)
        roster = DutyRoster(at(WED, 12), at(THU, 12))
        with self.assertRaises(ValueError):
            roster.on_shift(at(FRI, 10))


class WhoIsHereTests(RosterCase):
    def test_in_out_and_a_forgotten_clock_out(self):
        self.raw(WED, self.early)
        self.assertEqual(self.of(at(WED, 10)).presence, 'out')         # planned, and no clock-in: not here as far as is known
        record = self.clocked(at(WED, 5, 50))
        row = self.of(at(WED, 10))
        self.assertEqual((row.presence, row.since), ('in', at(WED, 5, 50)))
        AttendanceRecord.objects.filter(pk=record.pk).update(clock_in=at(MON, 6))
        self.assertEqual(self.of(at(WED, 10)).presence, 'forgotten')
        AttendanceRecord.objects.filter(pk=record.pk).update(clock_out=at(WED, 11))      # the lead found out: they were there
        self.assertEqual((self.of(at(WED, 10)).presence, self.of(at(WED, 11)).presence), ('in', 'out'))

    def test_a_person_who_left_and_never_clocked_out_is_still_listed_and_not_on_shift(self):
        self.raw(TUE, self.night)
        services.leave_company(self.lead, self.person, TUE)
        self.assertEqual(self.of(at(WED, 2)).plan, 'on')               # the night of the last day, to its end
        self.assertIsNone(self.of(at(WED, 10)))
        self.clocked(at(TUE, 21, 55))
        for moment, says, where in ((at(WED, 10), 'in', self.site), (at(THU, 10), 'forgotten', None)):
            with self.subTest(moment=moment), clock(moment):
                row = self.of(moment)
                self.assertEqual((row.plan, row.presence, row.site), ('no_plan', says, where))
                self.assertEqual(read.on_shift(moment), set())

    def test_it_agrees_with_the_board_and_the_emergency_count(self):
        self.raw(WED, self.early)
        self.clocked(at(WED, 6))
        self.clocked(at(WED, 7), person=self.other)
        rows = DutyRoster(at(WED, 10)).at()
        here = [row for row in rows if row.presence == 'in']
        board = read.board(self.lead, at(WED, 10), read.PRODUCTION)
        self.assertEqual(len(here), board.on_site)
        self.assertEqual(self.board_row(at(WED, 10)).shift, self.of(at(WED, 10)).shift)


class WhereTests(RosterCase):
    def setUp(self):
        super().setUp()
        self.far = Site.objects.create(name='Halifax', code='HF', timezone='America/Halifax')      # UTC-4 in early March
        type(self.dept_b).objects.filter(pk=self.dept_b.pk).update(site=self.far)

    def test_one_site_on_its_own_clock(self):
        self.raw(WED, self.early)
        self.raw(WED, self.early, self.other)                          # 06:00 to 14:00 in Halifax: 10:00 to 18:00 UTC
        roster = DutyRoster(at(WED, 0), at(WED, 23))
        for hour, on in ((7, {self.ola.pk}), (11, {self.ola.pk, self.kari.pk}), (17, {self.kari.pk}), (18, set())):
            with self.subTest(hour=hour):
                self.assertEqual(roster.on_shift(at(WED, hour)), on)
        self.assertEqual([row.employee for row in roster.at(at(WED, 11), site=self.far) if row.on_shift], [self.other])
        self.assertEqual([row.employee for row in roster.at(at(WED, 11), site=self.site) if row.on_shift], [self.person])
        self.assertEqual([row.employee for row in roster.at(at(WED, 11), department=self.dept_b)], [self.in_b, self.other])

    def test_a_night_stays_at_the_site_it_was_begun_on(self):
        mover = employee('E-61', '', '', user=user('mover'))
        place(mover, self.dept_b, until=TUE)
        place(mover, self.dept_a, start=WED)
        self.raw(TUE, self.night, mover)                               # 22:00 to 06:00 in Halifax: 02:00 to 10:00 UTC
        self.assertEqual((self.of(at(WED, 9), mover).plan, self.of(at(WED, 9), mover).site), ('on', self.far))
        self.assertEqual((self.of(at(WED, 11), mover).plan, self.of(at(WED, 11), mover).site), ('no_plan', self.site))


class NobodyOnShiftTests(RosterCase):
    def test_the_night_left_empty_between_two_shifts(self):
        self.raw(WED, self.late)
        self.raw(THU, self.early)
        roster = DutyRoster(at(WED, 15), at(THU, 14))
        self.assertEqual(roster.gaps({self.ola.pk}), [Gap(at(WED, 23), at(THU, 6), False)])

    def test_two_people_cover_for_each_other_and_only_those_asked_about_count(self):
        self.raw(WED, self.late)
        self.raw(WED, self.night, self.other)
        roster = DutyRoster(at(WED, 15), at(THU, 6))
        self.assertEqual(roster.gaps({self.ola.pk, self.kari.pk}), [])
        self.assertEqual(roster.gaps({self.ola.pk}), [Gap(at(WED, 23), at(THU, 0), False), Gap(at(THU, 0), at(THU, 6), True)])

    def test_a_day_not_planned_yet_is_told_apart_from_a_planned_day_off(self):
        self.raw(THU, None)
        roster = DutyRoster(at(THU, 0), at(d(7), 0))
        self.assertEqual(roster.gaps({self.ola.pk}), [Gap(at(THU, 0), at(FRI, 0), False), Gap(at(FRI, 0), at(d(7), 0), True)])

    def test_a_night_whose_worker_is_on_leave_is_a_gap_to_its_end(self):
        self.raw(WED, self.night)
        self.leave(WED, WED)
        roster = DutyRoster(at(WED, 22), at(THU, 6))
        self.assertEqual([(gap.start, gap.end) for gap in roster.gaps({self.ola.pk})], [(at(WED, 22), at(THU, 6))])

    def test_nobody_at_all_is_one_gap_that_says_nothing_is_planned(self):
        self.assertEqual(DutyRoster(at(WED, 12), at(FRI, 12)).gaps(set()), [Gap(at(WED, 12), at(FRI, 12), True)])


class TheClocksChangeTests(RosterCase):
    """The nights of 28 March and of 24 October 2026 in Oslo: 22:00 to 06:00 is seven real hours and nine."""

    def test_a_night_over_the_change_runs_to_its_end_on_the_wall(self):
        Site.objects.filter(pk=self.site.pk).update(timezone='Europe/Oslo')
        for eve, hours in ((date(2026, 3, 28), 7), (date(2026, 10, 24), 9)):
            with self.subTest(eve=eve):
                self.raw(eve, self.night)
                start = datetime(eve.year, eve.month, eve.day, 22, tzinfo=OSLO)
                morning = eve + timedelta(days=1)
                end = datetime(morning.year, morning.month, morning.day, 6, tzinfo=OSLO)
                roster = DutyRoster(start - timedelta(hours=1), end + timedelta(hours=1))
                began = start.astimezone(UTC)                          # real hours: on the wall one is skipped, or comes twice
                on = [n for n in range(-1, hours + 1) if roster.on_shift(began + timedelta(hours=n))]
                self.assertEqual(on, list(range(hours)))
                gaps = roster.gaps({self.ola.pk})
                self.assertEqual((gaps[0].end, gaps[-1].start), (start, end))
                self.assertFalse([gap for gap in gaps if gap.start < end and gap.end > start])


class TheReadsStayFewTests(RosterCase):
    def test_a_week_asked_moment_by_moment_costs_no_more_for_more_people(self):
        def cost(number):
            accounts = set()
            for n in range(number):
                person = employee(f'E-{8000 + 100 * number + n}', '', '', user=user(f'r{number}x{n}'))
                place(person, self.dept_a)
                self.raw(THU, self.early, person)
                accounts.add(person.user_id)
            with CaptureQueriesContext(connection) as queries, clock(at(WED, 12)):
                roster = DutyRoster(at(WED, 12), at(d(11), 12))
                self.assertTrue(roster.gaps(accounts))
                [row.site for row in roster.at()]
            return len(queries)
        cost(1)
        self.assertEqual(cost(2), cost(20))
