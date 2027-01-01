"""A shift on a day as real instants. A shift is a wall-clock start and end; the day it belongs to is the day it starts;
the zone is the site's (`farm.models.site.zone_of`). The length of a shift is the distance between its two instants, so
22:00-06:00 is 7 hours on the night the clocks go forward and 9 hours on the night they go back (the source took the
wall-clock difference: docs/aquaculture-platform-bugs.md HR-08)."""
from datetime import datetime, time, timedelta, timezone as utc

from core.dates import on_clock_or_change


def span(day, shift, zone):
    """(start, end) of `shift` on `day` as aware UTC instants, the end never before the start. A time the clocks show twice
    takes its first reading; one they skip (the hour lost when they go forward) is the moment they change, the first there is
    (core.dates.on_clock_or_change): 02:30-03:00 on that night has no length, where it was planned with minus half an hour."""
    end_day = day if shift.ends_at > shift.starts_at else day + timedelta(days=1)
    start, end = (on_clock_or_change(datetime.combine(on, at), zone).astimezone(utc.utc)
                  for on, at in ((day, shift.starts_at), (end_day, shift.ends_at)))
    return start, end


def minutes(start, end):
    """Whole minutes between two instants."""
    return int((end - start).total_seconds() // 60)


def net_minutes(start, end, break_minutes):
    """The planned minutes of a span without its unpaid break; none when the night the clocks go forward left less than the
    break of it."""
    return max(minutes(start, end) - break_minutes, 0)


def start_of_day(day, zone):
    """The first instant of `day` on the zone's clock, in UTC."""
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(utc.utc)
