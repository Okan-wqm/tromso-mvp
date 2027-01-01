"""8-G4 (behaviour catalogue, chapter 8; REVIEW-06-08 M1): what is left of today's ration and what the next meal is
are ONE rule, read by the meal board, Record meal, the unit's drawer, the monitoring cards and the plan from today
(projection.ShareDay.left_kg, the owner's rule of 2026-11-30: the day's calculated ration less the feed recorded that
day, never below 0; and `next_meal_kg`, the band's meal at the estimate now, never more than what is left, None when
nothing is).

Before, the board's "left" and its next meal counted the meals recorded (a record that says no meals counts one) and
never the kilos: after feedings recorded without their meals the board disagreed with the plan, in both directions.
- A barge's daily total recorded as one record without meals left three meals "to go": the next shift fed them, about
  175 % of the day's ration (REVIEW-06-08: TT-01 of the walk).
- An automatic feeder's four small rounds without meals made the board say "Meals done" with most of the ration due.

The fish (farm/tests/test_production_plan.py, PlanTestCase): 10,000 salmon estimated at 60.8 g at the start of today on
a site that reads UTC, one band, 4 meals, SFR 1 % a day at 10 °C, FCR 1.00, 20 % uneaten. The day's ration is 6.08 kg,
4 meals of 1.52 kg."""
from datetime import UTC, datetime, time
from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.urls import reverse

from core.testing import FrozenClock

from ..feeding import read as feeding_read, services as feeding_services
from ..templatetags.feeding import day_meals
from .test_fast_first_day import FirstDayCase
from .test_production_plan import PlanTestCase

D = Decimal
# the board's Next meal cell when nothing is left: "ration given", never "meals done", which a day's total recorded as
# one meal would contradict beside the pips' "1 meal done, 4 planned" (REVIEW-1 of core-fixes-5, a NIT)
RATION_GIVEN = '<span class="ui-why">ration given</span>'


class LeftTodayCase(PlanTestCase):
    def today_of_t1(self):
        return feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]

    def today_planned(self):
        """Today's planned row of the plan's file (GrowthPlanTests.today_planned): its feed planned is column 4."""
        rows = self.file()
        self.assertEqual((rows[1][0], rows[2][0]), (self.today.isoformat(), self.today.isoformat()))
        return rows[2]

    def board(self):
        response = self.client.get(reverse('farm:meal_board'))
        row = next(row for row in response.context['rows'] if row['unit'] == self.t1)
        return response, row['lines'][0]

    def record_meal(self):
        """What Record meal fills in (None: no next meal)."""
        meal = self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]), {'meal': 'next'},
                               headers={'X-Modal': '1'})
        return meal.context['form'].initial.get('amount_kg') if meal.context['meal'] else None

    def card(self, day):
        lines = feeding_read.meal_lines(day, {}, self.today)
        card = SimpleNamespace(day=day, lines=lines, feeding=None, template=SimpleNamespace(builtin=False))
        return [render_to_string(template, {'card': card, 'view': SimpleNamespace(opts={})})
                for template in ('monitoring/widgets/_feeding.html', 'monitoring/widgets/next/_feeding.html')]


class OneRecordOfTheDaysTotalTests(LeftTodayCase):
    """6 kg recorded today as one record that says no meals (a barge's daily total): it counts one meal at the estimate
    before it, 1.52 kg, and grows the fish by 6 × 0.8 ÷ 1.00 = 4.8 kg: 61.28 g. The three meals to come at 61.28 g are
    3 × 6.128 ÷ 4 = 4.596 kg: the day's calculated ration is 6.116 kg, of which 6 kg is given. 0.116 kg is left, and that
    is the next meal; the board said 4.596 kg left and a next meal of 1.532 kg (six more kilos in the day)."""

    def setUp(self):
        super().setUp()
        self.record(kilos='6', days_ago=0)

    def test_one_rule_for_left_and_the_next_meal(self):
        day = self.today_of_t1()
        share = day.production[0]
        self.assertEqual((share.calculated_kg, share.fed_kg, share.left_kg), (D('6.116'), D('6'), D('0.116')))
        self.assertEqual((share.next_meal_kg, day.next_meal_kg, day.left_kg), (D('0.116'), D('0.116'), D('0.116')))
        # the plan from today plans the same 0.116 kg today (growth.curve_from_today reads left_kg)
        self.assertEqual(self.today_planned()[4], '0.116')

    def test_the_board_record_meal_the_drawer_and_the_cards_say_it(self):
        response, line = self.board()
        self.assertEqual(line['share'].next_meal_kg, D('0.116'))
        self.assertContains(response, '0.116 kg left')
        self.assertNotContains(response, '4.6 kg left')
        self.assertEqual(self.record_meal(), D('0.116'))
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(drawer, '0.116 kg to go')
        self.assertContains(drawer, 'next meal 0.116 kg')
        for html in self.card(self.today_of_t1()):
            self.assertIn('0.116 kg', html)
            self.assertNotIn('4.6 kg', html)
        # the pips: one meal recorded, the next one to come
        self.assertEqual(day_meals(line['share']).pips, ['done', 'next', '', ''])


class FourRoundsWithoutMealsTests(LeftTodayCase):
    """An automatic feeder records four rounds of 0.3 kg that say no meals: each counts a meal of the band's 4 at the
    estimate before it, so the day's calculated ration is 6.0836 kg, of which 1.2 kg is given: 4.8836 kg is left (the
    plan's own figure, farm/tests/test_production_plan.py). The next meal is the band's at the estimate now, 60.896 g:
    6.0896 ÷ 4 = 1.5224 kg. The board said "Meals done" and nothing left."""

    def setUp(self):
        super().setUp()
        for _round in range(4):
            self.record(kilos='0.3', days_ago=0)

    def test_the_rest_of_the_ration_is_left_and_the_next_meal_is_the_bands(self):
        day = self.today_of_t1()
        share = day.production[0]
        self.assertEqual((share.meals, share.left_kg, share.next_meal_kg), (4, D('4.8836'), D('1.5224')))
        self.assertEqual((day.left_kg, day.next_meal_kg), (D('4.8836'), D('1.5224')))
        self.assertEqual(self.today_planned()[4], '4.884')
        response, line = self.board()
        self.assertContains(response, '4.88 kg left')
        self.assertNotContains(response, RATION_GIVEN)
        self.assertEqual(self.record_meal(), D('1.522'))
        # the pips count the meals recorded: four of the band's four, none to come, while kilos are still due
        self.assertEqual(day_meals(line['share']).pips, ['done', 'done', 'done', 'done'])


class AboveTheRationTests(LeftTodayCase):
    """7 kg recorded today, one meal: above the day's calculated ration (6.11648 kg): nothing is left, no next meal, and
    the board says the ration is given. (The batch's own figures are asserted first, the next meal before what is left:
    the meal board read before 8-G4 gave a next meal of 1.532 kg here, REVIEW-1 of core-fixes-5, L6.)"""

    def test_nothing_is_left_and_there_is_no_next_meal(self):
        self.record(kilos='7', days_ago=0, meals=1)
        day = self.today_of_t1()
        share = day.production[0]
        self.assertEqual((share.next_meal_kg, share.left_kg), (None, D(0)))
        self.assertEqual((day.left_kg, day.next_meal_kg), (D(0), None))
        response, line = self.board()
        self.assertContains(response, RATION_GIVEN)                  # where the next meal would be
        self.assertIsNone(self.record_meal())
        self.assertEqual(day_meals(line['share']).pips, ['done', '', '', ''])


class AfterTheFastBeganTests(FrozenClock, FirstDayCase):
    """15:00 on the day a transport's fast starts at 12:00 (farm/tests/test_fast_first_day.py): half the day was fed,
    3.04 kg in 4 meals of 0.76 kg. One meal of 0.5 kg was recorded at 08:00, under its portion of 0.76 kg. The fast has
    begun: nothing is left of the day, whatever the portions say (before, 0.26 kg was left for the plan from today; the
    batch's figure is asserted before the unit's, REVIEW-1 of core-fixes-5, L6)."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)

    def test_nothing_is_left_once_the_fast_began(self):
        feeding_services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.feed, amount_kg=D('0.5'),
                                        meals=1, time=time(8, 0))
        day = self.today_of_t1()
        share = day.production[0]
        self.assertTrue(share.stopped)
        self.assertEqual((share.portions_kg, share.fed_kg), (D('0.76'), D('0.5')))
        self.assertEqual((share.left_kg, share.next_meal_kg), (D(0), None))
        self.assertEqual((day.left_kg, day.next_meal_kg), (D(0), None))
        # FED-5: the day's calculated ration stays what was due before the fast, 0.76 kg and three quarters of the ration
        # now (0.5 kg × 0.8 grew 0.04 g: 3.042 kg), so the meals not given are seen; it said 0.76 kg once the fast began
        self.assertEqual(share.calculated_kg, D('0.76') + share.ration_kg * 3 / 4)
        self.assertAlmostEqual(day.deviation_kg, D('0.5') - D('3.0415'), places=4)


class LessThanAGramLeftTests(LeftTodayCase):
    """REVIEW-1 of core-fixes-5, L1: four meals recorded as Record meal fills each in, every prefill rounded to the gram
    (1.520, 1.523, 1.526 and 1.529 kg), leave 0.264 g of the day's ration. Less than a gram left, the scale's resolution
    (MIN_AMOUNT_KG), is nothing left: no next meal of "0 kg" on the board or a card, and no 0.000 kg in Record meal."""

    def test_the_rounding_of_the_prefills_leaves_nothing_due(self):
        filled = []
        for _meal in range(4):
            amount = self.record_meal()
            filled.append(amount)
            self.record(kilos=str(amount), days_ago=0, meals=1)
        self.assertEqual(filled, [D('1.520'), D('1.523'), D('1.526'), D('1.529')])
        share = self.today_of_t1().production[0]
        self.assertEqual((share.next_meal_kg, share.left_kg), (None, D(0)))
        self.assertIsNone(self.record_meal())
        response, _line = self.board()
        self.assertContains(response, RATION_GIVEN)

    def test_less_than_a_gram_over_the_ration_is_not_over(self):
        from ..feeding.projection import ShareDay
        end = SimpleNamespace(fcr=D('1.00'))
        share = ShareDay(None, 10000, D('60.8'), None, D('60.8'), D('60.8'), None, 0, end, end, fed_kg=D('6.0804'),
                         credited_kg=D('6.08'))
        self.assertEqual(share.over_kg, D(0))
        share.fed_kg = D('6.082')
        self.assertEqual(share.over_kg, D('0.002'))
