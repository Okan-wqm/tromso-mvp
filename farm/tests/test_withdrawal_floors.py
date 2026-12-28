"""A floor holds every kind of withdrawal (HLT-V3, 28.12.2026): counted in days, in degree-days and one without a rule.
The landing step (`manage.py withdrawal_ends compare --floor`) stored a floor for a withdrawal in days, said "each of those
withdrawals ends no earlier than it did", and the fish were free all the same: the floor was read for degree-days only.
And the whole stock is folded once, not once a unit (HLT-11)."""
from core.testing import rewriting
import io
import os
import tempfile

from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .. import withdrawal_gate as gate
from ..health import services, withdrawal
from ..models import MedicineWithdrawal, WithdrawalFloor
from .helpers import going_on, minimum_withdrawal
from .test_health import HealthTestCase
from .test_stock import make_unit


class FloorTests(HealthTestCase):
    def rule(self, medicine, **values):
        """What a change of a rule at a landing does to a medicine's row: behind the guard, nobody asked."""
        with gate.opened('test fixture: what a landing does to a withdrawal row'):
            MedicineWithdrawal.objects.filter(medicine=medicine).update(**values)

    def landing(self, change, *arguments):
        """`dump` before the change, the change, `compare --floor` after it: what the command said."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'before.json')
            call_command('withdrawal_ends', 'dump', '--out', path, stdout=io.StringIO())
            change()
            out = io.StringIO()
            try:
                call_command('withdrawal_ends', 'compare', path, '--floor', '--reason', 'A new rule.', stdout=out)
            except CommandError as refused:
                return f'{out.getvalue()}{refused}', True
            return out.getvalue(), False

    def test_a_withdrawal_in_days_made_shorter_by_a_landing_ends_no_earlier_than_it_did(self):
        medicine = self.medicine(days=7)
        self.treat(medicine, 3, 3)
        said, stopped = self.landing(lambda: self.rule(medicine, days=2))
        self.assertEqual((stopped, '1 floors set, 1 of them hold' in said), (False, True), said)
        [held] = self.held()
        self.assertEqual((held.until, held.worked_out), (self.day(-5), self.today))
        self.assertIn(f'although the days counted give {self.today:%d.%m.%Y}', withdrawal.describe(held))
        self.assertEqual(self.held(day=self.day(-5)), [])                    # and it ends on that day

    def test_a_degree_day_withdrawal_that_becomes_one_in_days_keeps_its_end(self):
        for days_ago in range(1, 4):
            self.temperature(self.t1, days_ago, '10')
        medicine = self.medicine(degree_days=60)
        self.treat(medicine, 4, 4)
        [before] = self.held()
        said, stopped = self.landing(lambda: self.rule(medicine, degree_days=None, days=1))
        self.assertEqual((stopped, [held.until for held in self.held()]), (False, [before.until]), said)

    def test_a_floor_of_a_course_in_days_is_read_long_after_its_own_end(self):
        # The reader leaves out a course whose days are over whatever fish it reached: never one a floor still holds.
        medicine = self.medicine(days=1)
        course = self.treat(medicine, 9, 9)
        self.assertEqual(self.held(), [])
        moved = withdrawal.Moved(course, self.batch.pk, self.day(-3), withdrawal.end_of(course, self.batch.pk))
        [floor] = services.set_floors([moved], 'landing', 'A new rule.')
        self.assertEqual([held.until for held in self.held()], [self.day(-3)])
        with self.assertRaises(withdrawal.WithdrawalChanged):                # lifting it frees held fish: asked
            services.lift_floor(self.user, floor, 'the vet says so')
        going_on(services.lift_floor, self.user, floor, 'the vet says so')
        self.assertEqual(self.held(), [])

    @minimum_withdrawal(0)                      # the days of rule 8 alone: no temperature is recorded here
    def test_an_end_without_a_rule_does_not_give_up_before_its_floor(self):
        medicine = self.medicine(name='No row')
        course = self.treat(medicine, 3, 3)
        [held] = self.held()
        self.assertIsNone(held.until)
        for not_before in (held.gives_up + 9 * withdrawal.DAY, None):
            with self.subTest(not_before=not_before), gate.opened('test fixture: a floor'):
                with rewriting(WithdrawalFloor):
                    WithdrawalFloor.objects.all().delete()
                WithdrawalFloor.objects.create(treatment=course, batch=self.batch, not_before=not_before,
                                               origin='landing', reason='A new rule.')
                [now] = self.held()
                self.assertEqual((now.until, now.gives_up), (None, not_before))
                self.assertIn('A floor (', withdrawal.describe(now))

    def test_the_command_names_a_withdrawal_no_floor_can_hold_and_stops(self):
        medicine = self.medicine(days=7)
        course = self.treat(medicine, 3, 3)
        other = make_unit('T-09', self.hall)

        def elsewhere():
            with gate.opened('test fixture: a course that no longer reaches its fish'):
                course.units.set([other])

        said, stopped = self.landing(elsewhere)
        self.assertTrue(stopped, said)
        self.assertIn('0 of them hold', said)
        self.assertIn('NOT HELD\tT-01', said)
        self.assertIn('the course no longer reaches these fish', said)

    def test_the_stock_is_folded_once_whatever_the_number_of_units(self):
        self.treat(self.medicine(days=7), 3, 3)

        def reads():
            with CaptureQueriesContext(connection) as found:
                withdrawal.ends_now()
            return len(found)

        few = reads()
        for number in range(20, 30):
            make_unit(f'T-{number}', self.hall)
        self.assertEqual(reads(), few)
