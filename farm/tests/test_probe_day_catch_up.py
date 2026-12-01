"""The closing's catch-up in steps (farm/water/services.py catch_up_probe_days; the jobs run it hourly with a time
budget, deploy/web/jobs.sh). The owner's rule: a withdrawal never ends earlier than it would have. Each history below is
closed once at once and once in steps of 1, 2 and 3 days, in one run, on the same rows (a savepoint rolled back between
them): the withdrawals' ends, their floors and the days closed must be the same. A catch-up cut between its steps (its
time up, a step failing, or killed from outside) and finished by a later run ends the same as well: the withdrawals as
they stood before its first step are written with that step (farm.ClosingBaseline) and judged against until its last.
The histories are a week's backlog after a closed day: days the probe is still expected for (projected until closed:
no floor at once, none in steps), days it was silent before (counted at the cap until closed, then higher: floored at
once and in steps), and a first day at the cap whose probe row turns the rest from counted to projected."""
import threading
from datetime import datetime, time
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections, transaction
from django.test import TestCase

from core.testing import until

from sensors.provider import PROVIDER

from ..health import withdrawal
from ..models import ClosingBaseline, ClosingCatchUp, ProbeDayClosing, WithdrawalFloor
from ..water import services
from .helpers import correction_window, point_of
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

    def test_the_command_names_each_step_before_it_begins_and_says_how_long_it_took(self):
        # Review 4, R4-7: a step the jobs' time limit cuts is rolled back and says nothing of its own; its days are
        # said (and flushed) BEFORE it begins, so the log names the step a time-out cut, and every step's time after
        # it, so a step growing towards the limit is seen before it reaches it.
        out, said_before = StringIO(), []
        real = services._close

        def watched(step, *args, **kwargs):
            said_before.append(out.getvalue())
            return real(step, *args, **kwargs)

        with mock.patch.object(services, '_close', side_effect=watched):
            call_command('close_probe_days', stdout=out)
        self.assertEqual(len(said_before), 6)                         # a day a step: days 6 to 1
        self.assertRegex(said_before[0], rf'closing \S+ {self.day(6).isoformat()} \.\.\.\n$')
        self.assertRegex(said_before[5], rf'closing \S+ {self.day(1).isoformat()} \.\.\.\n$')
        self.assertRegex(out.getvalue(), rf'closing \S+ {self.day(1).isoformat()} \.\.\.\n  done in \d+\.\d s\n')
        self.assertRegex(out.getvalue(), r'\nslowest step: \d+\.\d s \(\S+ \d{4}-\d\d-\d\d\)\n')


class MidnightTests(CatchUpCase):
    """A catch-up that runs past a midnight (its budget spent, or a step failing for hours): the days it found pending
    are closed against the withdrawals as they stood when it began, and a day that became over after that is a fresh
    closing, judged against the withdrawals as the catch-up's days left them (the review of the catch-up, R1): the
    reference is the run that began the catch-up, had it closed every day then, followed by the normal closings."""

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


class AssumptionKeptTests(CatchUpCase):
    """The review's R3: what the baseline keeps beyond the days counted. Days closed with no probe day that counts are
    counted at the assumption, capped; above the projection they replaced, which is not the water, the earlier end is
    floored (R3-3). That projection is the baseline's `projected_at`: the steps after the first read it from the
    database, so it must come back exactly."""

    def setUp(self):
        super().setUp()
        # T-02's own fish; the species assumed at 10 °C; a probe that counted 4.37 °C on the days 12 to 9 ago, 8 °C
        # two days ago, and read only 17 hours yesterday (its row does not count). Closed up to 3 days ago: the two
        # days left are projected at 4.37 °C (the days measured), and closing them counts yesterday at the assumption
        # capped at 8 °C (the coldest day before its gap): above the projection, floored at once.
        with correction_window(400):
            self.stock(self.t2, count=500, days_ago=20)
        self.assume('10.0')
        probe = self.channel('T2')
        self.bind(probe, point_of(self.t2), days_ago=16)
        for days_ago in (12, 11, 10, 9):
            self.readings(days_ago, '4.37', channel=probe)
        self.readings(2, '8', channel=probe)
        self.readings(1, '8', hours=range(17), channel=probe)
        self.job(12)
        self.job(3)
        self.treatment = self.treat(self.medicine(degree_days=60), 13, 13, units=[self.t2])
        [before] = self.held(unit=self.t2)
        self.shown = before.settled
        self.assertEqual(before.accrual.projected_at, Decimal('4.37'))

    def outcome(self):
        holds = sorted((str(held.until), str(held.settled), str(held.floor.not_before) if held.floor else None)
                       for held in self.held(unit=self.t2))
        floors = sorted(WithdrawalFloor.objects.filter(lifted_at__isnull=True)
                        .values_list('treatment_id', 'batch_id', 'not_before', 'origin'))
        return holds, floors, sorted(ProbeDayClosing.objects.values_list('day', flat=True))

    def test_a_day_counted_at_the_assumption_above_the_kept_projection_is_floored_each_way(self):
        at_once = self.assert_the_same_each_way()
        self.assertEqual([(each[0], each[2]) for each in at_once[0][1]], [(self.treatment.pk, self.shown)])

    def test_and_across_runs_the_projection_read_back_from_the_database(self):
        at_once = self.each_way()[None][0]
        with self.assertRaises(Killed):
            services.catch_up_probe_days(self.at(1), days=1, budget=1000, clock=Cut())
        kept = ClosingBaseline.objects.get(treatment=self.treatment)
        self.assertEqual(kept.accrual['projected_at'], '4.37')
        services.catch_up_probe_days(self.at(1), days=1)
        self.assertEqual(self.outcome(), at_once)


class ExactValuesTests(CatchUpCase):
    """Temperatures with decimals are kept and come back from the baseline exactly (as text, never a float): the days
    counted at the sample's 3.4 °C (a sample keeps one decimal) come back as the withdrawal counted them, and the run
    cut after its first step ends as at once."""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.temperature(self.t1, 7, '3.37')
        self.job(7)
        self.probed('3.37', 6, 5, 4, 3, 2, 1)
        self.treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        self.counted = self.held()[0].accrual.values       # the days as the withdrawal counted them before the catch-up
        self.assertEqual(set(self.counted.values()), {Decimal('3.4')})

    def test_each_way_and_across_runs(self):
        at_once = self.assert_the_same_each_way()[0]
        self.assertEqual(at_once[1], [])
        with self.assertRaises(Killed):
            services.catch_up_probe_days(self.at(1), days=1, budget=1000, clock=Cut())
        kept = ClosingBaseline.objects.get(treatment=self.treatment)
        self.assertEqual(set(kept.accrual['values'].values()), {'3.4'})
        self.assertEqual(withdrawal.from_kept(kept.settled, kept.accrual).accrual.values, self.counted)
        services.catch_up_probe_days(self.at(1), days=2)
        self.assertEqual(self.outcome(), at_once)


class DuringTheCatchUpTests(CatchUpCase):
    """What happens while a catch-up is under way (its first run stopped by its budget): a withdrawal of it is held,
    never freed on the half-closed days (R7); a course recorded meanwhile is judged against what it was first seen as;
    a withdrawal that ends inside the catch-up is judged as at once."""

    def test_a_withdrawal_is_held_while_its_catch_up_is_under_way(self):
        # The projected history: at once the 10 °C days free the fish (no floor). After one closed day the half-closed
        # state would free them too; they wait for the catch-up, saying why, and go when it has closed every day.
        self.probed('4', 7)
        self.job(7)
        self.probed('10', 6, 5, 4, 3, 2, 1)
        self.treat(self.medicine(degree_days=30), 7, 7)
        at_once = self.each_way()[None][0]
        self.assertEqual(at_once[0], [])
        services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        [held] = self.held()
        self.assertEqual((held.catching_up, held.waits, held.until), (True, True, self.day(-1)))
        self.assertIn('catching up after a stop', withdrawal.describe(held))
        services.catch_up_probe_days(self.at(1), days=1)
        self.assertEqual(self.outcome(), at_once)

    def test_a_course_recorded_during_the_catch_up_and_one_that_ends_inside_it(self):
        # The counted history (days counted at the cap until closed at 10 °C), the probe silent on the first day of the
        # backlog (closed with no row, so the days after it stay counted, not expected): a short course ends inside the
        # backlog; a third course is recorded after the first run stopped. Each is floored at the end it was shown: the
        # first two at the ends before the catch-up, the late one at the end it was shown when recorded (the days left
        # counted at the cap then), which its baseline, written with the next step, keeps.
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)
        self.probed('10', 5, 4, 3, 2, 1)
        short = self.treat(self.medicine('Short', degree_days=22), 7, 7)
        long = self.treat(self.medicine('Long', degree_days=60), 7, 7)
        at_once = self.each_way()[None][0]
        services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        late = self.treat(self.medicine('Late', degree_days=80), 7, 7)    # its end shown well after today
        shown_late = withdrawal.end_of(late, self.batch.pk).settled
        services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertTrue(ClosingBaseline.objects.filter(treatment=late).exists())
        services.catch_up_probe_days(self.at(1), days=1)
        floors = {treatment_id: day for treatment_id, _batch, day, _origin in self.outcome()[1]}
        once = {treatment_id: day for treatment_id, _batch, day, _origin in at_once[1]}
        self.assertEqual({key: floors[key] for key in (short.pk, long.pk)}, once)
        self.assertEqual(floors.get(late.pk), shown_late)
        self.assertEqual(ClosingBaseline.objects.count(), 0)

    def test_a_course_recorded_during_the_catch_up_is_judged_against_its_row_read_back_at_the_next_run(self):
        # Review 4, R4-3: the late course's row is written by the step right after it is recorded, and that step
        # closes its day AT the cap (3 °C: not raised, no floor), while its probe row turns the days after it from
        # counted into expected (projected at 3 °C). So the step that writes the row cannot tell the row from the
        # withdrawal as it stands; the next run can: against its row (the days counted at the cap, closed at 10 °C)
        # the late course is floored at the end it was shown; against how it stands then (projections met by the
        # water) it would be freed earlier. Only a row read back, and winning over the withdrawal as it stands, holds it.
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.job(7)                                     # closed with no probe row: the days after it are counted
        self.probed('3', 5)
        self.probed('10', 4, 3, 2, 1)
        first = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertEqual([closing.day for closing in first.closings], [self.day(6)])
        late = self.treat(self.medicine('Late', degree_days=80), 7, 7)
        shown_late = withdrawal.end_of(late, self.batch.pk).settled
        second = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertEqual(([closing.day for closing in second.closings], second.floors), ([self.day(5)], []))
        self.assertTrue(ClosingBaseline.objects.filter(treatment=late).exists())
        services.catch_up_probe_days(self.at(1), days=1)
        floors = {treatment_id: day for treatment_id, _batch, day, _origin in self.outcome()[1]}
        self.assertEqual(floors, {late.pk: shown_late})
        self.assertEqual((ClosingBaseline.objects.count(), ClosingCatchUp.objects.count()), (0, 0))


class ExactCapTests(CatchUpCase):
    """Review 4, R4-3: a probe day's mean keeps two decimals (0.01 °C), and it is what caps the days after it
    (degree_days.cap): the withdrawal's measured day at 4.37 °C is kept and comes back exactly, never at a rounding
    (4.4) that would hide the raise of the capped days to 4.40 °C. The course ends eight days ago, when the probe read
    4.37 °C; it was silent seven days ago (closed with no row: the days after it are counted at the species' assumed
    10 °C, capped by that day, 4.37 °C); the days since read 4.40 °C. (A sample keeps one decimal: ExactValuesTests.)"""

    def setUp(self):
        super().setUp()
        self.assume('10.0')
        self.probed('4.37', 8)
        self.job(8)
        self.job(7)
        self.probed('4.40', 6, 5, 4, 3, 2, 1)
        self.treatment = self.treat(self.medicine(degree_days=40), 8, 8)   # shown ending after today
        self.counted = self.held()[0].accrual.values
        self.assertEqual(set(self.counted.values()), {Decimal('4.37')})

    def test_each_way_and_across_runs(self):
        at_once = self.assert_the_same_each_way()[0]
        with self.assertRaises(Killed):
            services.catch_up_probe_days(self.at(1), days=1, budget=1000, clock=Cut())
        kept = ClosingBaseline.objects.get(treatment=self.treatment)
        self.assertEqual(set(kept.accrual['values'].values()), {'4.37'})
        self.assertEqual(withdrawal.from_kept(kept.settled, kept.accrual).accrual.values, self.counted)
        services.catch_up_probe_days(self.at(1), days=2)
        self.assertEqual(self.outcome(), at_once)


class EndedUnclosedTests(CatchUpCase):
    """Review 4, R4-5: a catch-up whose days no place's clock has pending any more ends (its days and its baselines
    removed), and what is pending then is a catch-up of its own. Its days closed another way, that is quiet; a day of
    its own NOT closed (its clock has no place any more: a site's time zone was changed during it) is said loudly, in
    the log and in the command's output: the clock, the days left unclosed and the baselines dropped."""

    def setUp(self):
        super().setUp()
        self.probed('4', 7)
        self.job(7)
        self.clock = ProbeDayClosing.objects.get().timezone

    def test_a_catch_up_ended_with_days_of_its_own_not_closed_is_said(self):
        ClosingCatchUp.objects.create(timezone='America/Halifax', through=self.day(3))
        out = StringIO()
        with self.assertLogs('farm.water.services', 'ERROR') as logged:
            call_command('close_probe_days', stdout=out)
        [line] = logged.output
        for part in ('America/Halifax', f'through {self.day(3).isoformat()}', 'none closed', '0 baselines dropped'):
            self.assertIn(part, line)
        self.assertIn(f'America/Halifax through {self.day(3).isoformat()} (none closed)', out.getvalue())
        self.assertEqual(ClosingCatchUp.objects.count(), 0)
        self.assertEqual(sorted(ProbeDayClosing.objects.filter(timezone=self.clock).values_list('day', flat=True)),
                         [self.day(n) for n in range(7, 0, -1)])    # the places' own days: a catch-up of their own

    def test_a_catch_up_whose_days_were_closed_another_way_ends_quietly(self):
        ClosingCatchUp.objects.create(timezone=self.clock, through=self.day(7))
        out = StringIO()
        with self.assertNoLogs('farm.water.services', 'ERROR'):
            call_command('close_probe_days', stdout=out)
        self.assertNotIn('not closed', out.getvalue())
        self.assertEqual(ClosingCatchUp.objects.count(), 0)

    def test_with_two_clocks_the_step_that_ends_the_catch_up_says_the_moved_clocks_days(self):
        # REVIEW-followups-1 F1-3: a catch-up pinned on two clocks, one of which no place is on any more (its site's
        # time zone changed during it): the other clock's days are still pending, so the catch-up ends with the step
        # that closes the last of them, not in the "no day left" branch. That step must say the moved clock's days it
        # leaves unclosed, as that branch does; the clock it closed is not said.
        ClosingCatchUp.objects.bulk_create([ClosingCatchUp(timezone=self.clock, through=self.day(1)),
                                            ClosingCatchUp(timezone='America/Halifax', through=self.day(3))])
        out = StringIO()
        with self.assertLogs('farm.water.services', 'ERROR') as logged:
            call_command('close_probe_days', stdout=out)
        [line] = logged.output
        self.assertIn(f'America/Halifax through {self.day(3).isoformat()} (none closed)', line)
        self.assertNotIn(self.clock, line.split('not closed:')[1])
        self.assertIn(f'America/Halifax through {self.day(3).isoformat()} (none closed)', out.getvalue())
        self.assertEqual(ClosingCatchUp.objects.count(), 0)
        self.assertEqual(sorted(ProbeDayClosing.objects.filter(timezone=self.clock).values_list('day', flat=True)),
                         [self.day(n) for n in range(7, 0, -1)])


class LockWaitTests(TestCase):
    """REVIEW-followups-1 F1-5: a run that has to wait for the closing's lock (another closing holds it: a manual
    `close_probe_days`, or the jobs' own run still going) says so before it waits, so a time-out there is not read as a
    step that never fits (deploy/web/jobs.sh names the last line above as the cause)."""

    def test_a_run_waiting_for_the_closings_lock_says_so_before_it_waits(self):
        with connection.cursor() as cursor:                  # another closing holds the lock (this test's session)
            cursor.execute('SELECT pg_advisory_lock(%s)', [services.CLOSING_LOCK])
        out = StringIO()

        def run():
            try:
                call_command('close_probe_days', stdout=out)
            finally:
                connections.close_all()                      # this thread's own connection

        waiting = threading.Thread(target=run)
        waiting.start()
        try:
            until(lambda: "waiting for the closing's lock" in out.getvalue(), 60, 'the wait said')
            self.assertTrue(waiting.is_alive(), 'it waits for the lock')
        finally:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [services.CLOSING_LOCK])
            waiting.join(60)
        self.assertFalse(waiting.is_alive())
        self.assertRegex(out.getvalue(), r"^waiting for the closing's lock \(another closing holds it\) \.\.\.\n")
