"""The meal board's pips (docs/design/system, MealBoard): one per planned meal of a batch line, filled for the meals
recorded, ringed for the next when there is a next meal (ShareDay.next_meal_kg: by the kilos left, 8-G4), dashed for
the others; they only draw the line's own counts."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from farm.templatetags.feeding import day_meals, meal_pips


def line(planned, meals, next_kg=1):
    return SimpleNamespace(planned_meals=planned, meals=meals, next_meal_kg=next_kg)


class MealPipsTests(SimpleTestCase):
    def test_done_then_next_then_the_later_ones(self):
        self.assertEqual(meal_pips(line(4, 1)), ['done', 'next', '', ''])

    def test_none_done_rings_the_first(self):
        self.assertEqual(meal_pips(line(3, 0)), ['next', '', ''])

    def test_all_done_has_no_next(self):
        self.assertEqual(meal_pips(line(2, 2)), ['done', 'done'])

    def test_more_recorded_than_planned_fills_them_all_and_no_more(self):
        self.assertEqual(meal_pips(line(2, 5)), ['done', 'done'])

    def test_nothing_left_of_the_ration_rings_no_next(self):
        # the day's ration given in fewer records than its meals (8-G4): the meals not recorded stay dashed
        self.assertEqual(meal_pips(line(4, 1, next_kg=None)), ['done', '', '', ''])

    def test_no_meals_planned_draws_nothing(self):
        self.assertEqual(meal_pips(line(0, 1)), [])
        self.assertEqual(meal_pips(line(None, 0)), [])


class DayMealsTests(SimpleTestCase):
    """The ONE count and the ONE wording of a batch line's meals of the day, wherever they are said (the meal board in
    both looks, the monitoring card; monitor-design-2 REVIEW-2 R2-L2, amended by REVIEW-3 R3-H1, the coordinator's
    decision of 2026-12-11): the line's OWN batch's meals (ShareDay.fed_meals: every feeding split to it), never capped
    at the plan, never the line's count toward its plan (`meals`), never another batch's; said in two clauses that are
    each kept whole where they are drawn ("5 meals done", "4 planned")."""

    def test_a_fifth_meal_on_a_plan_of_four_is_said_and_fills_the_plan(self):
        meals = day_meals(SimpleNamespace(planned_meals=4, meals=4, fed_meals=5, next_meal_kg=1))
        self.assertEqual((meals.words, meals.pips), ('5 meals done, 4 planned', ['done'] * 4))
        self.assertEqual((meals.done_said, meals.planned_said), ('5 meals done', '4 planned'))

    def test_one_meal_is_said_in_the_singular(self):
        meals = day_meals(SimpleNamespace(planned_meals=4, meals=0, fed_meals=1, next_meal_kg=1))
        self.assertEqual((meals.words, meals.pips), ('1 meal done, 4 planned', ['done', 'next', '', '']))

    def test_a_line_with_nothing_fed_is_none_done(self):
        meals = day_meals(SimpleNamespace(planned_meals=3, meals=0, fed_meals=0, next_meal_kg=1))
        self.assertEqual((meals.words, meals.pips), ('0 meals done, 3 planned', ['next', '', '']))

    def test_nothing_left_of_the_ration_rings_no_next(self):
        # 8-G4: a day's ration given in one record without its meals: one meal done, none offered next
        meals = day_meals(SimpleNamespace(planned_meals=4, meals=1, fed_meals=1, next_meal_kg=None))
        self.assertEqual((meals.words, meals.pips), ('1 meal done, 4 planned', ['done', '', '', '']))

    def test_no_meals_planned_says_and_draws_nothing(self):
        meals = day_meals(SimpleNamespace(planned_meals=None, meals=0, fed_meals=2, next_meal_kg=None))
        self.assertEqual((meals.words, meals.pips), ('', []))

    def test_each_language_says_both_clauses(self):
        from django.utils import translation
        for language, words in (('nb', ('5 måltider gitt', '4 planlagt', '5 måltider gitt, 4 planlagt')),
                                ('tr', ('5 öğün verildi', '4 planlandı', '5 öğün verildi, 4 planlandı'))):
            with self.subTest(language=language), translation.override(language):
                meals = day_meals(SimpleNamespace(planned_meals=4, meals=4, fed_meals=5, next_meal_kg=1))
                self.assertEqual((meals.done_said, meals.planned_said, meals.words), words)
