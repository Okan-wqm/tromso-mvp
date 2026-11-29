"""The closing's catch-up in steps (farm/water/services.py catch_up_probe_days; the jobs run it hourly with a time
budget, deploy/web/jobs.sh). The owner's rule: a withdrawal never ends earlier than it would have. Each history below is
closed once at once and once in steps of 1, 2 and 3 days, in one run, on the same rows (a savepoint rolled back between
them): the withdrawals' ends, their floors and the days closed must be the same. A catch-up spread over runs (its time
up, or a step failing) keeps every withdrawal at no earlier than its end before the run, so it is never earlier than at
once either, and where it holds the fish longer a recorded floor holds them. The histories are a week's backlog after a
closed day: days the probe is still expected for (projected until closed: no floor at once, none in steps) and days it
was silent before (counted at the cap until closed, then higher: floored at once and in steps), crossing the ends."""
from datetime import datetime, time
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction

from sensors.provider import PROVIDER

from ..health import withdrawal
from ..models import ProbeDayClosing, WithdrawalFloor
from ..water import services
from .test_degree_days_sources import SourcesCase

STEPS = (1, 2, 3)


class Ticking:
    """A clock that moves `step` seconds each time it is read: a budget is spent after a known number of steps."""

    def __init__(self, step):
        self.now, self.step = 0, step

    def __call__(self):
        self.now += self.step
        return self.now


class CatchUpCase(SourcesCase):
    def at(self, days_ago):
        """Half an hour into the day after `days_ago`: a run then closes every day over by then."""
        return datetime.combine(self.day(days_ago - 1), time(0, 30), tzinfo=self.zone())

    def outcome(self):
        """What the fish see: each withdrawal holding them (its end, its settled end, its floor), the live floors, the
        days closed."""
        holds = sorted((str(held.until), str(held.settled), str(held.floor.not_before) if held.floor else None)
                       for held in self.held())
        floors = sorted(WithdrawalFloor.objects.filter(lifted_at__isnull=True)
                        .values_list('treatment_id', 'batch_id', 'not_before', 'origin'))
        closed = sorted(ProbeDayClosing.objects.values_list('day', flat=True))
        return holds, floors, closed

    def each_way(self, days_ago=1, **catch_up):
        """{days per step (None: at once): (the outcome, the days the run closed)}, each on the same rows."""
        found = {}
        for days in (None, *STEPS):
            with transaction.atomic():
                closed = services.catch_up_probe_days(self.at(days_ago), days=days, **catch_up)
                found[days] = (self.outcome(), [closing.day for closing in closed.closings], closed.left)
                transaction.set_rollback(True)
        return found

    def assert_the_same_each_way(self):
        found = self.each_way()
        for days in STEPS:
            with self.subTest(days=days):
                self.assertEqual(found[days], found[None])
        return found[None]


class ProjectedDaysTests(CatchUpCase):
    """The probe gave a row for the last closed day, so the days after it are still EXPECTED from it
    (degree_days.Temperatures._expected): until closed they are projected, never counted (B-2), at the mean of the last
    days measured (the closed day). Closing them can only meet a projection with the water (N-5): no floor at once, and
    none in steps."""

    def setUp(self):
        super().setUp()
        self.probed('4', 7)
        self.job(7)                                     # the last day closed before the jobs stopped
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True)), [self.day(7)])

    def test_projections_met_by_warmer_water_free_the_fish_on_time_without_a_floor(self):
        # 30 degree-days from 7 days back; 4 °C on the closed day, the six days since projected at 4 °C, the end some
        # days ahead. They were 10 °C: closed, the end falls inside the backlog: no floor, released, however stepped.
        self.probed('10', 6, 5, 4, 3, 2, 1)
        self.treat(self.medicine(degree_days=30), 7, 7)
        ahead = self.held()[0].settled
        holds, floors, closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [])
        self.assertEqual(closed, [self.day(n) for n in range(7, 0, -1)])
        self.assertEqual(holds, [])                     # released by the closed days
        self.assertGreater(ahead, self.day(1))

    def test_a_sample_on_the_closed_day_lowers_the_projection_and_the_warmer_days_still_set_no_floor(self):
        # The closed day's sample (3 °C) is its lowest: the days since are projected at 3 °C, not counted at a cap. Two
        # courses (22 and 45 degree-days) end inside the backlog once the 10 °C days are closed: projections met by
        # the water, no floor for either, whatever the steps.
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.probed('10', 6, 5, 4, 3, 2, 1)
        self.treat(self.medicine('Short', degree_days=22), 7, 7)
        self.treat(self.medicine('Long', degree_days=45), 7, 7)
        self.assertEqual(len(self.held()), 2)
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual((holds, floors), ([], []))

    def test_days_closed_with_nothing_measured_count_at_the_cap_below_the_projection_and_hold_the_fish_longer(self):
        # Assumed 12 °C; projected at 4 °C (the closed day). Closed: two days at 3 °C, then four with nothing measured,
        # which count at the assumption CAPPED by the coldest day before the gap (3 °C, degree_days.Temperatures.cap):
        # 3 °C, below the 4 °C projection, so no day "above the projection it replaced" (R3-3) and the end moves LATER:
        # nothing to floor, at once or in steps.
        self.assume('12.0')
        self.probed('3', 6, 5)
        self.treat(self.medicine(degree_days=40), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [])
        self.assertGreater(holds[0][0], str(shown))     # later than shown: the safe direction


class CountedDaysTests(CatchUpCase):
    """The probe was silent on the last closed day (no row: degree_days.Temperatures._expected is False), so the days
    after it are COUNTED before they are closed, at the species' assumed temperature capped by the coldest measured day
    (a sample of 3 °C). Closed at 10 °C, days already counted count higher, the end moves earlier: floored at the end
    shown, at once (as the first closing's floor in test_degree_days_sources) and, judged against the run's first
    step, the same in steps."""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)                                     # closed with no probe reading that day: no row
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True)), [self.day(7)])
        self.probed('10', 6, 5, 4, 3, 2, 1)

    def test_days_counted_at_the_cap_and_closed_higher_are_floored_at_the_end_shown_before(self):
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [(treatment.pk, self.batch.pk, shown, 'closing')])
        self.assertEqual([floor for _until, _settled, floor in holds], [str(shown)])

    def test_a_backlog_on_two_withdrawals_one_ending_inside_it(self):
        # 22 degree-days (shown ending tomorrow, inside the backlog once closed) and 60 (beyond it): both floored at the
        # ends they had, once each, whatever the steps.
        short = self.treat(self.medicine('Short', degree_days=22), 7, 7)
        long = self.treat(self.medicine('Long', degree_days=60), 7, 7)
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(sorted(each[0] for each in floors), sorted([short.pk, long.pk]))


class AcrossRunsTests(CatchUpCase):
    """A run stopped with days left floors every withdrawal in force at its end before the run (owner-approved
    2026-11-29): the next run cannot judge against that end. Never earlier than at once; where it holds the fish longer
    than at once would, a recorded floor (origin closing) is what holds them."""

    def setUp(self):
        super().setUp()
        self.probed('4', 7)
        self.job(7)
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.probed('10', 6, 5, 4, 3, 2, 1)

    def test_a_run_whose_time_is_up_keeps_every_end_and_the_next_run_closes_the_rest(self):
        # At once: projections met by the water, released, no floor (ProjectedDaysTests). Stopped after its first step,
        # the run floors the end shown; the next run closes the rest; the fish are held to the floor, a person lifts it.
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        at_once = self.each_way()[None][0]
        self.assertEqual((at_once[0], at_once[1]), ([], []))
        first = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertEqual(([closing.day for closing in first.closings], first.left), ([self.day(6)], 5))
        self.assertIn((treatment.pk, self.batch.pk, shown), [(floor.treatment_id, floor.batch_id, floor.not_before)
                                                             for floor in first.floors])
        rest = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(1))
        self.assertEqual(([closing.day for closing in rest.closings], rest.left),
                         ([self.day(n) for n in range(5, 0, -1)], 0))
        [held] = self.held()
        self.assertEqual((held.until, held.floor.not_before, held.floor.origin), (shown, shown, 'closing'))
        self.assertIn('stopped before its last day', held.floor.reason)

    def test_a_step_that_fails_keeps_the_steps_before_and_every_end(self):
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        real, calls = PROVIDER.covered, []

        def failing_second(*args, **kwargs):
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError('down')
            return real(*args, **kwargs)

        with mock.patch.object(PROVIDER, 'covered', side_effect=failing_second), \
                self.assertRaises(services.SensorsUnread):
            services.catch_up_probe_days(self.at(1), days=1)
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True).order_by('day')),
                         [self.day(7), self.day(6)])
        self.assertIn((treatment.pk, shown), WithdrawalFloor.objects.filter(lifted_at__isnull=True)
                      .values_list('treatment_id', 'not_before'))
        self.assertEqual(withdrawal.floors()[-1].origin, 'closing')

    def test_the_command_says_the_days_left_and_refuses_nonsense(self):
        out = StringIO()
        with mock.patch.object(services, 'monotonic', Ticking(10)):
            call_command('close_probe_days', budget=5, stdout=out)
        self.assertIn('1 day closed', out.getvalue())
        self.assertIn('days left for the next run', out.getvalue())
        for bad in ({'days': 0}, {'budget': 0}):
            with self.subTest(bad=bad), self.assertRaises(CommandError):
                call_command('close_probe_days', stdout=StringIO(), **bad)
