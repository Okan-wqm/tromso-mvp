"""Today in the plan ahead (growth.curve_from_today, the owner's decision of 2026-11-30): a plan from today has today as
its first day, and plans of it exactly what is left of today's ration, in kg (projection.ShareDay.left_kg: the day's
calculated ration less the feed recorded today, never below 0), on the pure function alone. Worked by hand: 10 % of the
body weight a day at FCR 1, nothing uneaten, 1,000 fish, so a day's whole ration grows them 10 %: 100 g × 10 % × 1,000
fish = 10 kg."""
import inspect
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from ..feeding import growth

D = Decimal
TODAY = date(2026, 11, 30)


def terms(day, weight_g):
    """10 % a day; the feed 'small' below 120 g, 'large' from it; no feed on 3 December."""
    if day == date(2026, 12, 3):
        return growth.Terms(fasting=True)
    return growth.Terms(D(10), D(1), D(0), feed='small' if weight_g < 120 else 'large')


def left(kilos):
    """What is left of today's ration, whatever the ration (projection.ShareDay.left_kg, worked out by its caller)."""
    return lambda ration_kg: D(kilos)


def plan(weight_g='100', target_g=None, horizon_days=30, today_kg='10', **more):
    return growth.curve_from_today(TODAY, D(weight_g), D(1000), None if target_g is None else D(target_g),
                                   horizon_days, terms, left(today_kg), **more)


class TodayTests(SimpleTestCase):
    def test_today_is_the_first_day_and_gives_exactly_what_is_left_of_its_ration(self):
        # 4.092 kg left: 4.092 g a fish, grown 4.092 g (FCR 1): 104.092 g; tomorrow the whole ration at that weight
        curve = plan(today_kg='4.092', horizon_days=2)
        self.assertEqual(curve.start, TODAY)
        self.assertEqual([(point.day, point.feed_kg, point.weight_g, point.feed) for point in curve.points], [
            (TODAY, D('4.092'), D('104.092'), 'small'),
            (TODAY + timedelta(days=1), D('10.4092'), D('114.5012'), 'small')])

    def test_nothing_left_of_today_plans_no_feed_and_no_growth_today(self):
        curve = plan(today_kg='0', horizon_days=2)
        self.assertEqual([(point.feed_kg, point.growth_kg, point.weight_g) for point in curve.points],
                         [(D(0), D(0), D(100)), (D(10), D(10), D(110))])

    def test_a_fast_today_gives_nothing_whatever_is_left(self):
        found = growth.curve_from_today(date(2026, 12, 3), D(100), D(1000), None, 2, terms, left('7'))
        self.assertEqual([(point.feed_kg, point.feed, point.fasting) for point in found.points],
                         [(D(0), None, True), (D(10), 'small', False)])

    def test_the_horizon_counts_today_as_its_first_day(self):
        self.assertEqual([point.day for point in plan(horizon_days=3).points],
                         [TODAY, TODAY + timedelta(days=1), TODAY + timedelta(days=2)])

    def test_the_target_day_counts_today(self):
        # today 110 g, tomorrow 121 g: reached tomorrow, the plan ends there
        curve = plan(target_g='121')
        self.assertEqual((curve.reached, [point.day.day for point in curve.points]), (date(2026, 12, 1), [30, 1]))

    def test_the_margin_runs_past_the_target_day(self):
        # the feed plan's safety margin (beyond_days): 2 December 133.1 g (large), 3 December the fast
        curve = plan(target_g='121', beyond_days=2)
        self.assertEqual(curve.reached, date(2026, 12, 1))
        self.assertEqual([(point.day.day, point.weight_g, point.feed) for point in curve.points], [
            (30, D(110), 'small'), (1, D(121), 'small'), (2, D('133.1'), 'large'), (3, D('133.1'), None)])

    def test_at_the_target_already_today_is_still_fed_without_a_margin(self):
        # REVIEW-3 P3-3: the fish are fed today whatever they weigh; reached today, nothing planned after it
        curve = plan(weight_g='130', target_g='121', today_kg='5')
        self.assertEqual((curve.reached, curve.start, curve.horizon), (TODAY, TODAY, False))
        self.assertEqual([(point.day, point.feed_kg) for point in curve.points], [(TODAY, D(5))])

    def test_at_the_target_already_the_margin_feeds_today_and_its_days(self):
        # today what is left (5 kg), then two days of the whole ration: today and the margin's two days
        curve = plan(weight_g='130', target_g='121', today_kg='5', beyond_days=2)
        self.assertEqual((curve.reached, curve.start, curve.target_g, curve.horizon), (TODAY, TODAY, D(121), False))
        self.assertEqual([(point.day.day, point.feed_kg) for point in curve.points],
                         [(30, D(5)), (1, D('13.5')), (2, D('14.85'))])

    def test_the_horizon_bounds_the_margin_at_the_target(self):
        curve = plan(weight_g='130', target_g='121', today_kg='5', beyond_days=5, horizon_days=2)
        self.assertEqual((curve.reached, curve.horizon, len(curve.points)), (TODAY, True, 2))

    def test_what_is_left_is_asked_with_the_ration_today_s_terms_give(self):
        # the whole ration at 100 g, 10 %, 1,000 fish: 10 kg; what is left of it is the caller's rule (left_kg)
        asked = []
        curve = growth.curve_from_today(TODAY, D(100), D(1000), None, 1, terms,
                                        lambda ration_kg: asked.append(ration_kg) or ration_kg - D(3))
        self.assertEqual((asked, curve.points[0].feed_kg), ([D(10)], D(7)))

    def test_what_is_left_today_must_be_given(self):
        # no default: a caller cannot forget today and plan from tomorrow by mistake
        self.assertIs(inspect.signature(growth.curve_from_today).parameters['left_of'].default,
                      inspect.Parameter.empty)
