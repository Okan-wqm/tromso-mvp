"""A batch in several units, one of them not measured that day (WAT-3 of the audit of 26.12.2026): the batch's day is
the lowest of EVERY unit it is in (farm/water/degree_days.py), and a unit with nothing measured counts at the species'
assumed temperature under its cap, or at 0 °C, as a day with nothing measured anywhere does. Before, the units without a
measurement were left out before the lowest was taken: 500 fish moved from a tank at 14 °C to one nobody measures went
on counting at 14 °C, so measuring less ended a withdrawal earlier, and the fish could go to food.

The hand numbers are in each test. The world: a bath of one day 6 days ago in T-01, T-01 measured at noon, 500 of its
2,000 fish moved to T-02 5 days ago."""
import random
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..health import withdrawal
from ..models import Species
from ..stock import services as stock_services
from ..water.degree_days import ASSUMED, CAPPED, DAY, NOTHING, PROJECTED, SAMPLES, BatchWater
from .helpers import make_facility
from .test_health import HealthTestCase
from .test_stock import make_unit
from farm import withdrawal_gate as gate

D = Decimal


class SplitCase(HealthTestCase):
    def assume(self, value):
        with gate.opened('test fixture: the species’ assumed temperature'):
            Species.objects.filter(pk=self.salmon.pk).update(withdrawal_temperature_c=value)

    def moved(self, units, fish=500, days_ago=5):
        self.going_on(stock_services.record_transfer, self.user, source=self.t1, batch=self.batch,
                      day=self.day(days_ago), legs=[(unit, fish) for unit in units], reason='density')

    def world(self, assumed, second=(), first=range(0, 11), degree_days=56):
        self.assume(assumed)
        for days_ago in first:
            self.temperature(self.t1, days_ago, '14.0')
        self.course = self.treat(self.medicine(degree_days=degree_days), 6, 6)
        self.moved([self.t2])
        for days_ago, value in second:
            self.temperature(self.t2, days_ago, value)

    def water(self):
        return BatchWater({self.batch.pk}, self.today)

    def end(self):
        """The withdrawal of the course, the same one from both units; None when it holds nobody."""
        found = [self.held(unit) for unit in (self.t1, self.t2)]
        self.assertEqual([each.until for each in found[0]], [each.until for each in found[1]])
        return found[0][0] if found[0] else None


class LowestOfEveryUnitTests(SplitCase):
    def test_a_unit_never_measured_counts_at_the_assumed_temperature(self):
        # 5 days at 6.0 are 30 by yesterday and today's 6 make 36: 20 left of 56, at the mean of what the last seven
        # measured days counted, (6 x 6 + 14) / 7 = 7.14: 3 days. Before: 4 days x 14 = 56, free since yesterday.
        self.world(D('6.0'))
        held = self.end()
        self.assertEqual((held.until, held.estimated, held.accrual.counted, dict(held.accrual.days)),
                         (self.day(-4), True, D(36), {ASSUMED: 6, PROJECTED: 3}))
        said = withdrawal.describe(held)
        self.assertIn('6 days without a measured water temperature are counted at the assumed 6.0 °C', said)
        self.assertIn('On 6 days not every unit of these fish was measured: the lowest counts, and that was a unit '
                      'without a measurement. Record the water temperature in every unit they are in.', said)

    def test_its_own_last_measurement_caps_it_until_it_is_measured_again(self):
        # T-02 was 5.0 on the day of the move: that day 5, and no day after it more than 5 (T-02's own cap does not run
        # out inside its gap): 30 with today; 26 left at (6 x 5 + 14) / 7 = 6.29: 5 days.
        self.world(D('6.0'), [(5, '5.0')])
        held = self.end()
        self.assertEqual((held.until, held.accrual.counted, dict(held.accrual.days)),
                         (self.day(-6), D(30), {SAMPLES: 1, CAPPED: 5, PROJECTED: 5}))

    def test_its_first_measurement_after_the_gap_caps_it_too(self):
        # The tanks sampled in turn, T-01 14.0 on days 5, 3, 1 and T-02 5.0 on 4, 2 and today: every day counts 5.
        self.world(D('6.0'), [(4, '5.0'), (2, '5.0'), (0, '5.0')], first=(10, 9, 8, 7, 5, 3, 1), degree_days=40)
        held = self.end()
        self.assertEqual((held.until, held.accrual.counted, set(held.accrual.values.values())),
                         (self.day(-3), D(30), {D(5)}))

    def test_without_an_assumed_temperature_it_counts_as_zero_and_the_text_says_what_to_set(self):
        # 0 a day; 56 left at (6 x 0 + 14) / 7 = 2.0: 28 days.
        self.world(None)
        held = self.end()
        self.assertEqual((held.until, held.accrual.counted, held.accrual.days[NOTHING]), (self.day(-29), D(0), 6))
        self.assertIn('counted as 0 °C: set the species’ assumed temperature in Reference data › Species.',
                      withdrawal.describe(held))

    def test_both_measured_counts_the_lower_one_and_says_nothing_of_an_unmeasured_unit(self):
        self.world(D('6.0'), [(days_ago, '5.0') for days_ago in range(6)])
        held = self.end()
        self.assertEqual((held.until, held.accrual.counted, dict(held.accrual.days)),
                         (self.day(-6), D(30), {SAMPLES: 6, PROJECTED: 5}))
        self.assertNotIn('not every unit', withdrawal.describe(held))

    def test_a_measured_unit_colder_than_the_assumption_counts_as_measured(self):
        self.world(D('15.0'), first=())
        for days_ago in range(6):
            self.temperature(self.t1, days_ago, '4.0')
        held = self.end()
        self.assertEqual((held.accrual.counted, held.accrual.days[SAMPLES], held.accrual.missing, held.accrual.partly),
                         (D(24), 6, 0, 0))

    def test_a_harvest_for_food_from_the_unmeasured_unit_is_refused(self):
        self.world(D('6.0'), [(5, '5.0')])
        with self.assertRaises(ValidationError) as refused:
            stock_services.record_harvest(
                self.user, unit=self.t2, batch=self.batch, day=self.today, count=10, measured_weight_kg=D('1.25'),
                facility=make_facility(name='Nordlaks', approval_number='M250'), purpose='food')
        self.assertIn('withdrawal', str(refused.exception))


class SameDaySameValueTests(SplitCase):
    """What a day counts for never depends on the order the days are asked in: the withdrawal walks forward, the fast
    backward, a second course begins elsewhere (the cap of a gap is worked out once and kept)."""

    def test_forward_backward_and_shuffled_days_count_the_same(self):
        # T-01: 14.0 to day 7, nothing on 6 to 4, 4.0 on day 3 only; T-02 never. Days 6 to 4 are capped at 4.0 (the
        # first day after their gap), day 3 is 4.0, days 2 and 1 are capped at 4.0 (the coldest of the week before).
        self.assume(D('6.0'))
        for days_ago, value in ((10, '14.0'), (9, '14.0'), (8, '14.0'), (7, '14.0'), (3, '4.0')):
            self.temperature(self.t1, days_ago, value)
        self.moved([self.t2], days_ago=8)
        expected = {self.day(days_ago): D(value) for days_ago, value in (
            (8, 6), (7, 4), (6, 4), (5, 4), (4, 4), (3, 4), (2, 4), (1, 4))}
        # (day 7: T-02 not measured, the first day measured after it is day 3's 4.0)
        forward = self.water().accrue(self.batch.pk, self.day(8), self.day(1))
        backward = self.water().walk(self.batch.pk, self.day(1), backward=True, days=8)
        self.assertEqual(forward.values, expected)
        self.assertEqual(backward.values, expected)
        self.assertEqual(forward.hows, backward.hows)
        floor = forward.horizon
        for seed in range(6):
            days, water = list(expected), self.water()
            random.Random(seed).shuffle(days)
            self.assertEqual({day: water.day(self.batch.pk, day, floor).value for day in days}, expected, seed)

    def test_the_water_before_the_days_read_is_looked_for_once_however_many_units_are_not_measured(self):
        # Each new tank was last measured long before the walk, at 5.0: its own cap, found in the days before.
        self.assume(D('6.0'))
        for days_ago in range(0, 11):
            self.temperature(self.t1, days_ago, '14.0')

        def asked(units):
            for unit in units:
                self.temperature(unit, 90, '5.0')
            self.moved(units, fish=100)
            with CaptureQueriesContext(connection) as queries:
                accrual = self.water().accrue(self.batch.pk, self.day(4), self.day(1))
            self.assertEqual(set(accrual.values.values()), {D(5)})
            return len(queries)
        one = asked([self.t2])
        more = [make_unit(f'T-{number:02d}', self.hall) for number in range(30, 34)]
        self.assertEqual(asked(more), one)
