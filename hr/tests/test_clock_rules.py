from dataclasses import replace
from datetime import date, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .. import clock, rules
from ..rules import Limits, Planned

OSLO, AUCKLAND, PACIFIC = ZoneInfo('Europe/Oslo'), ZoneInfo('Pacific/Auckland'), ZoneInfo('America/Los_Angeles')
NIGHT = SimpleNamespace(starts_at=time(22), ends_at=time(6), break_minutes=0)
DAY = SimpleNamespace(starts_at=time(14), ends_at=time(22), break_minutes=30)
EARLY = SimpleNamespace(starts_at=time(6), ends_at=time(14), break_minutes=30)
SETTINGS = Limits(min_rest_minutes=660, standard_week_minutes=2400, week_limit_minutes=2400, max_day_minutes=540,
                  min_weekly_rest_minutes=2100, max_consecutive_days=6, rest_rule='warn')


def planned(day, shift, zone=OSLO):
    start, end = clock.span(day, shift, zone)
    return Planned(day, start, end, clock.net_minutes(start, end, shift.break_minutes))


class SpanTests(SimpleTestCase):
    def test_a_night_is_as_long_as_the_clocks_make_it(self):
        self.assertEqual(clock.minutes(*clock.span(date(2026, 3, 27), NIGHT, OSLO)), 480)    # an ordinary night
        self.assertEqual(clock.minutes(*clock.span(date(2026, 3, 28), NIGHT, OSLO)), 420)    # clocks forward: 7 h
        self.assertEqual(clock.minutes(*clock.span(date(2026, 10, 24), NIGHT, OSLO)), 540)   # clocks back: 9 h
        self.assertEqual(clock.minutes(*clock.span(date(2026, 10, 25), NIGHT, OSLO)), 480)

    def test_a_shift_over_a_change_of_the_clocks_has_the_hours_that_pass_never_less_than_none(self):
        """FBK-13. By hand, Oslo: on 28.03.2027 02:00 is 03:00 (01:00 UTC), on 31.10.2027 03:00 is 02:00 again (01:00 UTC)."""
        spring, autumn = date(2027, 3, 28), date(2027, 10, 31)
        for day, starts, ends, rest, whole, net in (
                (spring, time(2, 30), time(3), 0, 0, 0),                  # was planned with minus half an hour
                (spring, time(2, 30), time(3), 30, 0, 0),                 # no hours left to take the break off
                (spring, time(2, 15), time(3, 10), 0, 10, 10),            # 03:00 to 03:10; was minus five minutes
                (spring, time(1, 30), time(2, 30), 0, 30, 30),            # until the clocks change
                (spring, time(2, 30), time(10, 30), 30, 450, 420),        # from 03:00
                (spring - timedelta(1), time(22), time(2, 30), 0, 240, 240),
                (spring - timedelta(1), time(22), time(6), 30, 420, 390),
                (autumn - timedelta(1), time(22), time(6), 30, 540, 510),
                (autumn - timedelta(1), time(22), time(2, 30), 0, 270, 270),       # the first 02:30
                (autumn, time(2, 30), time(10, 30), 30, 540, 510),                 # from the first 02:30
                (autumn, time(2), time(3), 0, 120, 120), (autumn, time(3), time(11), 0, 480, 480)):
            with self.subTest(day=day, starts=starts, ends=ends, rest=rest):
                start, end = clock.span(day, SimpleNamespace(starts_at=starts, ends_at=ends), OSLO)
                self.assertEqual((clock.minutes(start, end), clock.net_minutes(start, end, rest)), (whole, net))
        start, _end = clock.span(spring, SimpleNamespace(starts_at=time(2, 30), ends_at=time(10)), OSLO)
        self.assertEqual(start.isoformat(), '2027-03-28T01:00:00+00:00')
        quarters = [time(quarter // 4, quarter % 4 * 15) for quarter in range(96)]
        for day in (spring - timedelta(1), spring, autumn - timedelta(1), autumn):                    # every shift there can be
            for starts in quarters:
                for ends in quarters:
                    start, end = clock.span(day, SimpleNamespace(starts_at=starts, ends_at=ends), OSLO)
                    self.assertLessEqual(start, end, (day, starts, ends))

    def test_the_instants_are_utc_and_follow_the_sites_zone(self):
        start, end = clock.span(date(2026, 1, 15), EARLY, AUCKLAND)       # UTC+13 in January
        self.assertEqual((start.isoformat(), end.isoformat()), ('2026-01-14T17:00:00+00:00', '2026-01-15T01:00:00+00:00'))
        start, _ = clock.span(date(2026, 1, 15), EARLY, PACIFIC)          # UTC-8
        self.assertEqual(start.isoformat(), '2026-01-15T14:00:00+00:00')

    def test_net_minutes_take_the_break_off(self):
        start, end = clock.span(date(2026, 3, 2), EARLY, OSLO)
        self.assertEqual(clock.net_minutes(start, end, 30), 450)


class RuleTests(SimpleTestCase):
    def found(self, plan, leave=(), holidays=(), weeks=(date(2026, 3, 2),), settings=SETTINGS):
        return [(f.code, f.severity, f.day, f.detail) for f in
                rules.findings(plan, set(leave), set(holidays), settings, weeks)]

    def test_a_night_then_the_afternoon_leaves_eight_hours_not_thirty_two(self):
        # 22:00-06:00 on the 2nd, then 14:00-22:00 on the 3rd: 8 hours of rest (the source computed 1920 minutes)
        plan = [planned(date(2026, 3, 2), NIGHT), planned(date(2026, 3, 3), DAY)]
        self.assertEqual(self.found(plan), [('rest_short', 'warn', date(2026, 3, 3), 480)])

    def test_the_rest_across_the_border_of_the_week_counts(self):
        # Sunday 22:00 to Monday 06:00, then Monday 14:00: the Sunday shift is in the week before the one asked for
        plan = [planned(date(2026, 3, 1), NIGHT), planned(date(2026, 3, 2), DAY)]
        self.assertEqual(self.found(plan), [('rest_short', 'warn', date(2026, 3, 2), 480)])
        self.assertEqual(self.found(plan, weeks=(date(2026, 2, 23),)), [('rest_short', 'warn', date(2026, 3, 2), 480)])
        self.assertEqual(self.found(plan, weeks=(date(2026, 3, 16),)), [])     # far away: not asked for

    def test_the_rest_rule_decides_between_warning_and_blocking(self):
        plan = [planned(date(2026, 3, 2), NIGHT), planned(date(2026, 3, 3), DAY)]
        strict = replace(SETTINGS, rest_rule='block')
        self.assertEqual(self.found(plan, settings=strict), [('rest_short', 'block', date(2026, 3, 3), 480)])
        self.assertTrue(rules.findings(plan, set(), set(), strict, [date(2026, 3, 2)])[0].blocks)
        lax = replace(SETTINGS, min_rest_minutes=480)
        self.assertEqual(self.found(plan, settings=lax), [])                      # exactly the minimum is enough

    def test_the_rest_rule_decides_the_short_rest_and_nothing_else(self):
        """1-G12: the setting offered to block a long week and too many days in a row too, which it never did."""
        monday = date(2026, 3, 2)
        long_day = SimpleNamespace(starts_at=time(6), ends_at=time(20), break_minutes=0)
        plan = [planned(monday + timedelta(days=n), long_day) for n in range(7)]          # 14 hours a day, 10 between, seven days
        warned, blocked = ({(code, severity) for code, severity, *_rest in self.found(
            plan, holidays=[monday], settings=replace(SETTINGS, rest_rule=rule))} for rule in ('warn', 'block'))
        self.assertEqual({code for code, _severity in warned}, {
            rules.REST_SHORT, rules.WEEK_HOURS, rules.DAY_HOURS, rules.CONSECUTIVE_DAYS, rules.WEEKLY_REST, rules.HOLIDAY_WORK})
        self.assertEqual(blocked - warned, {(rules.REST_SHORT, 'block')})

    def test_the_rest_on_the_night_the_clocks_change_is_read_in_real_time(self):
        # 22:00-06:00 from the 28th (7 h of night), then 17:00 the same day it ends: the gap is 11 h of real time
        plan = [planned(date(2026, 3, 28), NIGHT), planned(date(2026, 3, 29), SimpleNamespace(
            starts_at=time(17), ends_at=time(23), break_minutes=0))]
        self.assertEqual(self.found(plan, weeks=(date(2026, 3, 23),)), [])

    def test_overlapping_shifts_and_a_shift_on_leave_block(self):
        small_hours = SimpleNamespace(starts_at=time(2), ends_at=time(10), break_minutes=0)
        plan = [planned(date(2026, 3, 2), NIGHT), planned(date(2026, 3, 3), small_hours)]    # 02:00 is inside the night
        self.assertEqual(self.found(plan), [('span_overlap', 'block', date(2026, 3, 3), 0)])
        back_to_back = [planned(date(2026, 3, 2), NIGHT), planned(date(2026, 3, 3), EARLY)]   # 06:00 ends, 06:00 starts
        self.assertEqual(self.found(back_to_back), [('rest_short', 'warn', date(2026, 3, 3), 0)])
        self.assertEqual(self.found([planned(date(2026, 3, 4), EARLY)], leave=[date(2026, 3, 4)]),
                         [('leave_overlap', 'block', date(2026, 3, 4), 0)])

    def test_a_long_week_a_long_run_and_a_holiday_warn(self):
        week = [planned(date(2026, 3, 2) + timedelta(days=n), EARLY) for n in range(6)]        # 6 x 7.5 h = 45 h
        self.assertEqual(self.found(week), [('week_hours', 'warn', date(2026, 3, 2), 2700)])
        seven = week + [planned(date(2026, 3, 8), EARLY)]
        got = self.found(seven)
        self.assertIn(('consecutive_days', 'warn', date(2026, 3, 8), 7), got)
        self.assertEqual(self.found([planned(date(2026, 3, 5), EARLY)], holidays=[date(2026, 3, 5)]),
                         [('holiday_work', 'warn', date(2026, 3, 5), 0)])

    def test_a_day_off_breaks_the_run_and_the_standard_week_is_not_a_limit_at_exactly_that(self):
        days = [0, 1, 2, 3, 4, 6]        # Mon-Fri, then Sunday
        plan = [planned(date(2026, 3, 2) + timedelta(days=n), EARLY) for n in days]
        codes = [code for code, *_ in self.found(plan)]
        self.assertNotIn('consecutive_days', codes)
        exact = replace(SETTINGS, week_limit_minutes=450 * 6)
        self.assertNotIn('week_hours', [code for code, *_ in self.found(plan, settings=exact)])

    def test_findings_are_for_the_weeks_asked_for_only(self):
        plan = [planned(date(2026, 3, 9), NIGHT), planned(date(2026, 3, 10), DAY)]
        self.assertEqual(self.found(plan), [])                                    # the 9th is in the next week
