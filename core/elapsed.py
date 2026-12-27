"""Elapsed time, always real time: the one way the code says how long it is from one moment to another, and which moment
lies a duration before or after another.

Two aware moments that carry the same time zone object subtract by their wall times, and a duration added to one moves
its wall time (Python's datetime arithmetic; zoneinfo hands the same object for the same zone). A day's start on a site's
clock, a feeding's moment, a shift's start are such moments, so on the night the clocks change a span between two of them
read an hour long or short (behaviour catalogue 6-B1: a fast of 47 hours read 48). Here both are taken to UTC first, and
a moment moved by a duration is moved in UTC and given back on its own clock, so its date and its time are still the
site's. core/tests_elapsed.py refuses such arithmetic anywhere else, with the rules kept on the calendar on purpose (a
site's day, whole fasting days) named there."""
from datetime import UTC, timedelta

# How far ahead of the clock a stored time may lie and still be one to wait for: the skew between two clocks of one
# platform (the server's, the database's). Further ahead, the clock was set back since (`since`).
AHEAD = timedelta(seconds=10)


def _aware(moment):
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('An aware moment is needed: a naive one has no real time.')
    return moment


def between(earlier, later):
    """The real time from `earlier` to `later` (negative when `later` comes first): a timedelta."""
    return _aware(later).astimezone(UTC) - _aware(earlier).astimezone(UTC)


def shifted(moment, duration):
    """The moment `duration` of real time after `moment` (before it, for a negative duration), on `moment`'s own clock."""
    return (_aware(moment).astimezone(UTC) + duration).astimezone(moment.tzinfo)



def ahead(moment, now):
    """Whether a time the platform stamped itself lies ahead of its clock: the clock ran fast then and was set back."""
    return between(now, moment) > AHEAD


def since(moment, now):
    """How long ago the platform stamped `moment`: a timedelta. A time ahead of its clock (`ahead`) is longer ago than any
    wait, `timedelta.max`: how long is not known, and a wait counted from a time still to come would last the hour the
    clock was fast (audit of 2026-12-26, ALM-4: an escalation 65 minutes late, a dead worker read as well). Only where
    being too early is the safe side; a wait that must be served in full begins again at `now`."""
    return timedelta.max if ahead(moment, now) else between(moment, now)
