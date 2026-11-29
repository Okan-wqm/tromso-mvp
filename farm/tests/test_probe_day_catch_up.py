"""The closing's catch-up in steps (farm/water/services.py catch_up_probe_days; the jobs run it hourly with a time
budget, deploy/web/jobs.sh). The owner's rule: a withdrawal never ends earlier than it would have. Each history below is
closed once at once and once in steps of 1, 2 and 3 days, in one run, on the same rows (a savepoint rolled back between
them): the withdrawals' ends, their floors and the days closed must be the same. A catch-up cut between its steps (its
time up, a step failing, or killed from outside) and finished by a later run ends the same as well: the withdrawals as
they stood before its first step are written with that step (farm.ClosingBaseline) and judged against until its last.
The histories are a week's backlog after a closed day: days the probe is still expected for (projected until closed:
no floor at once, none in steps), days it was silent before (counted at the cap until closed, then higher: floored at
once and in steps), and a first day at the cap whose probe row turns the rest from counted to projected."""
from datetime import datetime, time
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction

from sensors.provider import PROVIDER

from ..models import ClosingBaseline, ProbeDayClosing, WithdrawalFloor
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
    (a sample of 3 °C). Closed higher, days already counted count higher, the end moves earlier: floored at the end
    shown, at once (as the first closing's floor in test_degree_days_sources) and the same in steps."""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)                                     # closed with no probe reading that day: no row
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True)), [self.day(7)])

    def test_days_counted_at_the_cap_and_closed_higher_are_floored_at_the_end_shown_before(self):
        self.probed('10', 6, 5, 4, 3, 2, 1)
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [(treatment.pk, self.batch.pk, shown, 'closing')])
        self.assertEqual([floor for _until, _settled, floor in holds], [str(shown)])

    def test_a_backlog_on_two_withdrawals_one_ending_inside_it(self):
        # 22 degree-days (shown ending tomorrow, inside the backlog once closed) and 60 (beyond it): both floored at the
        # ends they had, once each, whatever the steps.
        self.probed('10', 6, 5, 4, 3, 2, 1)
        short = self.treat(self.medicine('Short', degree_days=22), 7, 7)
        long = self.treat(self.medicine('Long', degree_days=60), 7, 7)
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(sorted(each[0] for each in floors), sorted([short.pk, long.pk]))

    def test_a_first_day_at_the_cap_then_warmer_ones_are_judged_against_the_first_step(self):
        # The history of the review of the catch-up (N1): the first day of the backlog closes at the cap (3 °C: not
        # raised, the end unchanged), and its probe row turns the days after it from counted into expected, projected.
        # Judged against the withdrawals as they were after it, the 10 °C days would be projections met by the water,
        # and the fish free days earlier than at once; judged against the first step, they are days counted at 3 °C
        # and closed at 10 °C: floored, at once and in every step.
        self.probed('3', 6)
        self.probed('10', 5, 4, 3, 2, 1)
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [(treatment.pk, self.batch.pk, shown, 'closing')])
        self.assertEqual(ClosingBaseline.objects.count(), 0)


class Killed(Exception):
    """What ends a run between two committed steps here: as a SIGKILL, an OOM, a lost connection would."""


class Cut:
    """A clock that ends the run (Killed) the `at`-th time it is read: the first read is the run's start, each later
    one comes after a step has committed."""

    def __init__(self, at=2):
        self.reads, self.at = 0, at

    def __call__(self):
        self.reads += 1
        if self.reads >= self.at:
            raise Killed()
        return 0


class AcrossRunsTests(CatchUpCase):
    """A catch-up cut between its steps, by its budget, a failing step or from outside (the review of the catch-up, N1):
    the withdrawals as they stood before its first step were written with that step (farm.ClosingBaseline), so the next
    run judges against them, and the whole ends exactly as closing every day at once does."""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)
        self.probed('3', 6)
        self.probed('10', 5, 4, 3, 2, 1)
        self.treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        self.shown = self.held()[0].settled
        self.at_once = self.each_way()[None][0]
        self.assertEqual(self.at_once[1], [(self.treatment.pk, self.batch.pk, self.shown, 'closing')])

    def test_a_run_killed_after_its_first_step_and_the_next_end_as_at_once(self):
        with self.assertRaises(Killed):
            services.catch_up_probe_days(self.at(1), days=1, budget=1000, clock=Cut())
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True).order_by('day')),
                         [self.day(7), self.day(6)])
        self.assertEqual(list(ClosingBaseline.objects.values_list('treatment_id', 'settled')),
                         [(self.treatment.pk, self.shown)])           # kept with the step, not after it
        rest = services.catch_up_probe_days(self.at(1), days=1)
        self.assertEqual([closing.day for closing in rest.closings], [self.day(n) for n in range(5, 0, -1)])
        self.assertEqual(self.outcome(), self.at_once)
        self.assertEqual(ClosingBaseline.objects.count(), 0)          # removed with the last day

    def test_runs_stopped_by_their_budget_end_as_at_once_and_floor_once(self):
        for _run in range(3):                                          # a day a run: three runs, then the rest
            stopped = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
            self.assertEqual(len(stopped.closings), 1)
            self.assertTrue(stopped.left)
        services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(1))
        self.assertEqual(self.outcome(), self.at_once)
        self.assertEqual(WithdrawalFloor.objects.filter(lifted_at__isnull=True).count(), 1)   # one floor, not one a run

    def test_a_step_that_fails_keeps_the_steps_before_and_the_next_run_ends_as_at_once(self):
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
        self.assertEqual(ClosingBaseline.objects.count(), 1)
        services.catch_up_probe_days(self.at(1), days=2)
        self.assertEqual(self.outcome(), self.at_once)

    def test_the_command_says_the_days_left_and_refuses_nonsense(self):
        out = StringIO()
        with mock.patch.object(services, 'monotonic', Ticking(10)):
            call_command('close_probe_days', budget=5, stdout=out)
        self.assertIn('1 day closed', out.getvalue())
        self.assertIn('5 days left for the next run', out.getvalue())
        for bad in ({'days': 0}, {'budget': 0}):
            with self.subTest(bad=bad), self.assertRaises(CommandError):
                call_command('close_probe_days', stdout=StringIO(), **bad)


class MidnightTests(CatchUpCase):
    """A catch-up that runs past a midnight (its budget spent, or a step failing for hours): the days it found pending
    are closed against the withdrawals as they stood when it began, and a day that became over after that is a fresh
    closing, judged against the withdrawals as the fish were shown them that day (the review of the catch-up, R1)."""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)                                     # closed with no probe row: the probe is not expected after
        self.probed('10', 0)                            # silent on days 6..1, 10 °C today, a day not over yet
        self.treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        self.shown = self.held()[0].settled

    def tomorrow(self):
        """The clock the next morning: today is over, its probe day pending."""
        return mock.patch('django.utils.timezone.now',
                          return_value=datetime.combine(self.day(-1), time(9), tzinfo=self.zone()))

    def test_a_day_that_became_over_during_a_catch_up_is_judged_as_it_was_shown_then(self):
        # At once this morning, then the next morning's closing of today: today was shown counted at the cap (3 °C)
        # all through tomorrow and closes at 10 °C: floored at the end shown. A catch-up stopped this morning after
        # one day and finished tomorrow must end the same: today is not one of the days it began with.
        with transaction.atomic():
            services.catch_up_probe_days(self.at(1))
            with self.tomorrow():
                services.catch_up_probe_days(self.at(0))
                at_once = self.outcome()
            transaction.set_rollback(True)
        self.assertEqual(at_once[1], [(self.treatment.pk, self.batch.pk, self.shown, 'closing')])
        stopped = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertEqual(([closing.day for closing in stopped.closings], stopped.left), ([self.day(6)], 5))
        with self.tomorrow():
            services.catch_up_probe_days(self.at(0), days=1)
            self.assertEqual(self.outcome(), at_once)
        self.assertEqual(ClosingBaseline.objects.count(), 0)
