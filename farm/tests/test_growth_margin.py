"""The plan ahead fed on past its target (growth.curve's `beyond_days`, the feed plan's safety margin) and the feed each
day's band names (growth.Terms.feed → growth.Point.feed), on the pure function alone. Worked by hand: 10 % of the body
weight a day at FCR 1, nothing uneaten, so the fish grow 10 % a day: 100 → 110 → 121 → 133.1 → 146.41 g."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from ..feeding import growth

D = Decimal
START = date(2026, 11, 30)


def terms(day, weight_g):
    """10 % a day; the feed 'small' below 120 g, 'large' from it; no feed on 3 December."""
    if day == date(2026, 12, 3):
        return growth.Terms(fasting=True)
    return growth.Terms(D(10), D(1), D(0), feed='small' if weight_g < 120 else 'large')


class MarginTests(SimpleTestCase):
    def test_without_a_margin_the_plan_ends_on_the_day_the_target_is_reached(self):
        curve = growth.curve(START, D(100), D(1000), D(121), 30, terms)
        self.assertEqual((curve.reached, [point.day.day for point in curve.points]), (date(2026, 12, 2), [1, 2]))

    def test_the_margin_feeds_on_that_many_days_and_keeps_the_day_reached(self):
        curve = growth.curve(START, D(100), D(1000), D(121), 30, terms, beyond_days=3)
        # 1 Dec 110 g (small), 2 Dec 121 g (small: the target), 3 Dec fasting (no feed, no growth), 4 Dec 133.1 g (large),
        # 5 Dec 146.41 g (large): three days past 2 December
        self.assertEqual(curve.reached, date(2026, 12, 2))
        self.assertEqual([(point.day.day, point.weight_g, point.feed, point.feed_kg) for point in curve.points], [
            (1, D(110), 'small', D(10)), (2, D(121), 'small', D(11)), (3, D(121), None, D(0)),
            (4, D('133.1'), 'large', D('12.1')), (5, D('146.41'), 'large', D('13.31'))])
        self.assertEqual((curve.why, curve.horizon), ('', False))

    def test_the_horizon_bounds_the_margin_and_a_target_reached_stays_reached(self):
        curve = growth.curve(START, D(100), D(1000), D(121), 3, terms, beyond_days=5)
        self.assertEqual((curve.reached, curve.horizon, len(curve.points)), (date(2026, 12, 2), True, 3))

    def test_a_start_at_the_target_feeds_the_margin_from_the_start(self):
        curve = growth.curve(START, D(130), D(10), D(121), 30, terms, beyond_days=2)
        self.assertEqual((curve.reached, [point.day for point in curve.points]),
                         (START, [START + timedelta(days=1), START + timedelta(days=2)]))

    def test_a_stop_inside_the_margin_says_why_and_keeps_the_day_reached(self):
        def stopping(day, weight_g):
            return growth.Stop('no protocol') if day.day == 4 else terms(day, weight_g)
        curve = growth.curve(START, D(100), D(1000), D(121), 30, stopping, beyond_days=5)
        self.assertEqual((curve.reached, curve.why, curve.points[-1].day.day), (date(2026, 12, 2), 'no protocol', 3))
