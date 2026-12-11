"""The fast before a handling across the night the clocks change (behaviour catalogue 6-B1): the hours fasted, the moment
the fast must start and the first day it is complete are real time, never the wall clock's (core/elapsed.py). A fast is
never overstated (the owner's rule): on the night the clocks go forward a fast that reads 48 hours on the wall was 47.

The 2027 changes: Oslo forward on 28 March (02:00 → 03:00) and back on 31 October (03:00 → 02:00), Los Angeles forward on
14 March (02:00 → 03:00). A unit here is only what the clock needs of it: its department's site and the site's zone.
The same nights on a site in Oslo, with its records, plans and pages: farm/tests/test_harvest.py, OsloSpringTests and
OsloAutumnFastsTests."""
from datetime import UTC, date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from farm.feeding.read import LastFed, fed_moment
from farm.handling.fasting import (
    DAY, Fast, Requirement, complete_on, fasted, feed_until_text, hours_since, start_of_fast,
)

OSLO, LOS_ANGELES = 'Europe/Oslo', 'America/Los_Angeles'


def unit_in(zone):
    return SimpleNamespace(pk=zone, production_department=SimpleNamespace(site=SimpleNamespace(timezone=zone)))


def fed_at(day, zone, hour=0):
    return LastFed(datetime.combine(day, time(hour), tzinfo=ZoneInfo(zone)), SimpleNamespace(date=day, time=time(hour)))


HOURS_48 = Requirement(None, 48, None)


class FastAcrossClockChangesTests(SimpleTestCase):
    def test_the_hours_fasted_are_real_hours(self):
        cases = [
            (OSLO, date(2027, 3, 27), date(2027, 3, 29), Decimal('47.0')),        # forward: 48 on the wall
            (OSLO, date(2027, 10, 30), date(2027, 11, 1), Decimal('49.0')),       # back: 48 on the wall
            (LOS_ANGELES, date(2027, 3, 13), date(2027, 3, 15), Decimal('47.0')),
        ]
        for zone, fed_day, day, hours in cases:
            with self.subTest(zone=zone, day=day):
                unit = unit_in(zone)
                self.assertEqual(hours_since(unit, day, fed_at(fed_day, zone).moment), hours)

    def test_a_rule_of_48_hours_is_not_met_by_47_real_ones(self):
        unit = unit_in(OSLO)
        spring = fasted(unit, date(2027, 3, 29), fed_at(date(2027, 3, 27), OSLO), HOURS_48)
        self.assertEqual((spring.hours, spring.ok), (Decimal('47.0'), False))
        autumn = fasted(unit, date(2027, 11, 1), fed_at(date(2027, 10, 30), OSLO), Requirement(None, 49, None))
        self.assertEqual((autumn.hours, autumn.ok), (Decimal('49.0'), True))

    def test_the_fast_starts_48_real_hours_before_the_handling_day(self):
        cases = [
            # (zone, handling day, the start on the site's clock, the first fasting day)
            (OSLO, date(2027, 3, 29), datetime(2027, 3, 26, 23, 0), date(2027, 3, 26)),
            (OSLO, date(2027, 11, 1), datetime(2027, 10, 30, 1, 0), date(2027, 10, 30)),
            (LOS_ANGELES, date(2027, 3, 15), datetime(2027, 3, 12, 23, 0), date(2027, 3, 12)),
        ]
        for zone, day, starts, first in cases:
            with self.subTest(zone=zone, day=day):
                start = start_of_fast(unit_in(zone), day, HOURS_48)
                self.assertEqual(start.starts_at, starts.replace(tzinfo=ZoneInfo(zone)))
                self.assertEqual(start.starts_at.date(), first)

    def test_the_first_day_the_fast_is_complete_on(self):
        cases = [
            # fed at 00:00 on the day; 48 real hours later is 01:00 on the wall in spring, 23:00 the day before in autumn
            (OSLO, date(2027, 3, 27), date(2027, 3, 30)),
            (OSLO, date(2027, 10, 30), date(2027, 11, 1)),
            (LOS_ANGELES, date(2027, 3, 13), date(2027, 3, 16)),
        ]
        for zone, fed_day, complete in cases:
            with self.subTest(zone=zone, fed=fed_day):
                self.assertEqual(complete_on(unit_in(zone), fed_at(fed_day, zone), HOURS_48), complete)

    def test_away_from_a_clock_change_nothing_moves(self):
        unit = unit_in(OSLO)
        self.assertEqual(hours_since(unit, date(2027, 6, 3), fed_at(date(2027, 6, 1), OSLO).moment), Decimal('48.0'))
        start = start_of_fast(unit, date(2027, 6, 3), HOURS_48)
        self.assertEqual(start.starts_at, datetime(2027, 6, 1, 0, 0, tzinfo=ZoneInfo(OSLO)))
        self.assertEqual(complete_on(unit, fed_at(date(2027, 6, 1), OSLO), HOURS_48), date(2027, 6, 3))


class FeedingTimedInAClockChangeTests(SimpleTestCase):
    """A feeding keeps its time as it was typed, on its site's clock and without an offset (review 2 of core-fixes-2, L1).
    A time of the hour the clocks go back is there twice, and one of the hour they go forward not at all: it is read as
    the later of its two instants (farm.feeding.read.fed_moment), so a fast is never overstated."""

    def record(self, day, hour, minute, zone=OSLO):
        return SimpleNamespace(date=day, time=time(hour, minute), unit=unit_in(zone))

    def moment(self, day, hour, minute, zone=OSLO):
        return fed_moment(self.record(day, hour, minute, zone))

    def test_a_time_of_the_hour_the_clocks_go_back_is_its_second_pass(self):
        moment = self.moment(date(2027, 10, 31), 2, 30)
        self.assertEqual((moment.astimezone(UTC), moment.fold), (datetime(2027, 10, 31, 1, 30, tzinfo=UTC), 1))
        # To the start of 2.11 (23:00 UTC on 1.11) is 45.5 real hours: a 46 h rule is not met then (the first pass: 46.5).
        unit, fed = unit_in(OSLO), LastFed(moment, self.record(date(2027, 10, 31), 2, 30))
        done = fasted(unit, date(2027, 11, 2), fed, Requirement(None, 46, None))
        self.assertEqual((done.hours, done.ok), (Decimal('45.5'), False))
        self.assertEqual(complete_on(unit, fed, Requirement(None, 46, None)), date(2027, 11, 3))
        # the hours on either side of it are there once
        self.assertEqual(self.moment(date(2027, 10, 31), 1, 30).astimezone(UTC),
                         datetime(2027, 10, 30, 23, 30, tzinfo=UTC))
        self.assertEqual(self.moment(date(2027, 10, 31), 3, 30).astimezone(UTC),
                         datetime(2027, 10, 31, 2, 30, tzinfo=UTC))

    def test_a_time_of_the_hour_the_clocks_go_forward_is_read_as_after_the_change(self):
        # 02:30 on 28.03 is not on Oslo's clock: read as 03:30 summer time (01:30 UTC), not 01:30 winter time (00:30 UTC)
        moment = self.moment(date(2027, 3, 28), 2, 30)
        self.assertEqual(moment.astimezone(UTC), datetime(2027, 3, 28, 1, 30, tzinfo=UTC))
        self.assertEqual(hours_since(unit_in(OSLO), date(2027, 3, 30), moment), Decimal('44.5'))
        self.assertEqual(self.moment(date(2027, 3, 14), 2, 30, LOS_ANGELES).astimezone(UTC),
                         datetime(2027, 3, 14, 10, 30, tzinfo=UTC))


def fast_before(day, zone, hours, kind='harvest'):
    """The Fast a plan of `kind` on `day` asks under a rule of `hours`, on a unit whose site reads `zone`."""
    unit, requirement = unit_in(zone), Requirement(None, hours, None)
    return Fast(SimpleNamespace(unit=unit, date=day, kind=kind, time=None), requirement,
                start_of_fast(unit, day, requirement))


class FirstFastingDayTests(SimpleTestCase):
    """The first day of a fast that starts inside it is fed until the fast's start (the owner's decision of 2026-12-06,
    behaviour catalogue 6-G8), and its share of the day's ration is the real hours before that moment over the day's
    real hours (the code keeps no meal times), across the clock changes too; a fast that starts at the start of a day
    covers it whole. farm/tests/test_fast_first_day.py: the same on the pages."""

    def test_the_share_of_the_first_day_is_its_real_hours_before_the_fast(self):
        cases = [
            # (zone, handling day, rule h, first day, the start on the site's clock, the share of the first day)
            (OSLO, date(2027, 3, 29), 72, date(2027, 3, 25), time(23), Decimal(23) / 24),     # 72 h at 23:00
            (OSLO, date(2027, 3, 30), 36, date(2027, 3, 28), time(12), Decimal(11) / 23),     # the 23 h spring day
            (OSLO, date(2027, 11, 2), 36, date(2027, 10, 31), time(12), Decimal(13) / 25),    # the 25 h autumn day
            (OSLO, date(2027, 6, 3), 36, date(2027, 6, 1), time(12), Decimal(1) / 2),         # a day of 24 h
            (LOS_ANGELES, date(2027, 3, 15), 36, date(2027, 3, 13), time(11), Decimal(11) / 24),
        ]
        for zone, day, hours, first, starts, share in cases:
            with self.subTest(zone=zone, day=day, hours=hours):
                fast = fast_before(day, zone, hours)
                until = datetime.combine(first, starts, tzinfo=ZoneInfo(zone))
                self.assertEqual((fast.first_day, fast.feeds_until(first)), (first, until))
                self.assertEqual(fast.fed_share(first), share)
                self.assertTrue(fast.covers(first))
                # the day after it fasts whole; the day before it is not touched
                self.assertEqual((fast.feeds_until(first + DAY), fast.fed_share(first + DAY)), (None, 0))
                self.assertEqual(fast.fed_share(first - DAY), 1)

    def test_a_fast_that_starts_at_the_start_of_a_day_covers_it_whole(self):
        fast = fast_before(date(2027, 6, 3), OSLO, 48)
        self.assertEqual((fast.first_day, fast.feeds_until(date(2027, 6, 1)), fast.fed_share(date(2027, 6, 1))),
                         (date(2027, 6, 1), None, 0))

    def test_a_stop_in_the_hour_the_clocks_go_back_is_said_with_its_offset(self):
        # 22 h and 23 h before the start of 1.11.2027 in Oslo are both 02:00 on the wall: the second pass (UTC+01:00) and
        # the first (UTC+02:00); "Feed until 02:00" alone could be either (round 4, N4). Away from it, no offset.
        for hours, said in ((22, 'Feed until 02:00 (UTC+01:00)'), (23, 'Feed until 02:00 (UTC+02:00)')):
            with self.subTest(hours=hours):
                fast = fast_before(date(2027, 11, 1), OSLO, hours)
                self.assertEqual(feed_until_text(fast.starts_at, fast.item.unit), said)
        fast = fast_before(date(2027, 11, 2), OSLO, 36)
        self.assertEqual(feed_until_text(fast.starts_at, fast.item.unit), 'Feed until 12:00')

    def test_the_first_days_words_say_until_when(self):
        fast = fast_before(date(2027, 3, 29), OSLO, 72)
        said = 'Fasting before the harvest of 29.03.2027: from 25.03.2027 23:00 (72 h).'
        self.assertEqual(fast.why(), said)
        self.assertEqual(fast.why(date(2027, 3, 25)), f'{said} Feed until 23:00.')
        self.assertEqual(fast.why(date(2027, 3, 26)), said)
