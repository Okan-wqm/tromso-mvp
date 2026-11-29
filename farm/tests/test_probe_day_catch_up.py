"""The closing's catch-up in steps (farm/water/services.py catch_up_probe_days; the jobs run it hourly with a time
budget, deploy/web/jobs.sh). The owner's rule: a withdrawal never ends earlier than it would have. Each history below is
closed once at once and once in steps of 1, 2 and 3 days, in one run, on the same rows (a savepoint rolled back between
them): the withdrawals' ends, their floors and the days closed must be the same. A catch-up spread over runs (its time
up, or a step failing) keeps every withdrawal at no earlier than its end before the run, so it is never earlier than at
once either. The histories are a week's backlog after a closed day: projections met by warmer water (no floor), days
counted at the cap and closed higher (floored), days closed with nothing measured counted at an assumption above the
projection (floored), each crossing the withdrawal's end."""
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


class StepsAsAtOnceTests(CatchUpCase):
    def setUp(self):
        super().setUp()
        self.probed('4', 7)
        self.job(7)                                     # the last day closed before the jobs stopped
        self.assertEqual(list(ProbeDayClosing.objects.values_list('day', flat=True)), [self.day(7)])

    def test_projections_met_by_warmer_water_free_the_fish_on_time_without_a_floor(self):
        # 30 degree-days from 7 days back; 4 °C on the closed day, the six days since not closed: projected at 4 °C,
        # the end some days ahead. They were 10 °C: closed, the end falls inside the backlog, a projection met the
        # water (N-5): no floor, the fish go when the closed days say, however the days are stepped.
        self.probed('10', 6, 5, 4, 3, 2, 1)
        self.treat(self.medicine(degree_days=30), 7, 7)
        ahead = self.held()[0].settled
        holds, floors, closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [])
        self.assertEqual(closed, [self.day(n) for n in range(7, 0, -1)])
        self.assertEqual(holds, [])                     # released by the closed days
        self.assertGreater(ahead, self.day(1))

    def test_days_counted_at_the_cap_and_closed_higher_are_floored_at_the_end_shown_before(self):
        # Assumed 10 °C; a sample of 3 °C 7 days back: the days since count at 3 °C (the cap); 25 asked, the end some
        # days ahead. The probe read 10 °C on each: closed, days already counted count higher, the end would move
        # inside the backlog: the end that was shown stays as a floor, once, whatever the steps.
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.probed('10', 6, 5, 4, 3, 2, 1)
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(floors, [(treatment.pk, self.batch.pk, shown, 'closing')])
        self.assertEqual([floor for _until, _settled, floor in holds], [str(shown)])

    def test_days_closed_with_nothing_measured_at_an_assumption_above_the_projection_are_floored(self):
        # Assumed 12 °C; the closed day and the next two measured 3 °C; the four days after that nothing was measured:
        # closed, they count at the assumption, above the 3 °C they were projected at, which is not the water
        # (REVIEW-3, R3-3): floored, whatever the steps (a step that closes the 3 °C days alone must not lift the
        # projection the later steps are judged against).
        self.assume('12.0')
        self.probed('3', 6, 5)
        treatment = self.treat(self.medicine(degree_days=40), 7, 7)
        shown = self.held()[0].settled
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual([(each[0], each[2]) for each in floors], [(treatment.pk, shown)])

    def test_a_backlog_on_two_withdrawals_one_ending_inside_it(self):
        # Two courses on the fish: 20 degree-days (ends inside the backlog) and 60 (beyond it); the cap at 3 °C, the
        # water 10 °C: both move earlier, both are floored at the ends they had, once each.
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.probed('10', 6, 5, 4, 3, 2, 1)
        short = self.treat(self.medicine('Short', degree_days=20), 7, 7)
        long = self.treat(self.medicine('Long', degree_days=60), 7, 7)
        holds, floors, _closed = self.assert_the_same_each_way()[0]
        self.assertEqual(sorted(each[0] for each in floors), sorted([short.pk, long.pk]))


class AcrossRunsTests(CatchUpCase):
    def setUp(self):
        super().setUp()
        self.probed('4', 7)
        self.job(7)
        self.assume('10.0')
        self.temperature(self.t1, 7, '3')
        self.probed('10', 6, 5, 4, 3, 2, 1)

    def test_a_run_whose_time_is_up_keeps_every_end_and_the_next_run_closes_the_rest(self):
        # Floored at once too (days counted at the cap closed higher); a run stopped after its first step also floors
        # every other withdrawal in force at the end it had before the run (it cannot know what the next run would
        # floor at once): never earlier than at once, at worst later, until a person lifts it.
        treatment = self.treat(self.medicine(degree_days=25), 7, 7)
        shown = self.held()[0].settled
        at_once = self.each_way()[None][0][0]
        first = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(10))
        self.assertEqual(([closing.day for closing in first.closings], first.left), ([self.day(6)], 5))
        self.assertIn((treatment.pk, self.batch.pk, shown), [(floor.treatment_id, floor.batch_id, floor.not_before)
                                                             for floor in first.floors])
        rest = services.catch_up_probe_days(self.at(1), days=1, budget=5, clock=Ticking(1))
        self.assertEqual(([closing.day for closing in rest.closings], rest.left),
                         ([self.day(n) for n in range(5, 0, -1)], 0))
        holds = sorted((str(held.until), str(held.settled), str(held.floor.not_before) if held.floor else None)
                       for held in self.held())
        self.assertEqual(len(holds), len(at_once))
        for steps, once in zip(holds, at_once):
            self.assertGreaterEqual(steps[0], once[0])  # never earlier than at once
        self.assertEqual(holds[0][0], str(shown))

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
