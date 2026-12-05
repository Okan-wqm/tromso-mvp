"""The fast before a handling across the night the clocks change (behaviour catalogue 6-B1): the hours fasted, the moment
the fast must start and the first day it is complete are real time, never the wall clock's (core/elapsed.py). A fast is
never overstated (the owner's rule): on the night the clocks go forward a fast that reads 48 hours on the wall was 47.

The 2027 changes: Oslo forward on 28 March (02:00 → 03:00) and back on 31 October (03:00 → 02:00), Los Angeles forward on
14 March (02:00 → 03:00). A unit here is only what the clock needs of it: its department's site and the site's zone."""
from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from farm.feeding.read import LastFed
from farm.handling.fasting import Requirement, complete_on, fasted, hours_since, start_of_fast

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
