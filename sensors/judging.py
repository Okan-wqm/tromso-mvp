"""How an alarm rule is judged: whether it holds for a channel at its place at one moment, and what its event does then.
The ONE judging, worked out from what it is given and nothing else: it reads no table, no clock and writes nothing. Every
pass asks it with what the database says now and writes down what it answers (sensors/alarms.py `evaluate`); a rule's
form asks it with the readings of the last days (sensors/rehearsal.py), so what the form says a rule would have done is
what the pass would have done. What each kind of rule means is said in sensors/alarms.py.

What was before the moment is asked of a `history`: `value_at(moment, since)`, (ts, value) of the channel's newest clean
reading at or before the moment and at or after `since`, or None; `last_inside(rule, after, until)`, the time of its last
clean reading after one moment and up to another that is not past the rule's threshold, or None."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import NamedTuple

from core import elapsed

from .models import AlarmKind


@dataclass(frozen=True)
class Seen:
    """What the passes have seen of a rule with a time above or below at one place (the values of its AlarmRuleWatch):
    the rule's kind and threshold it was judged by, since when its value is past the threshold, when it was last found
    back inside."""
    judged: str
    past_since: datetime | None = None
    clear_at: datetime | None = None


class Judged(NamedTuple):
    holds: bool
    value: float | None
    seen: Seen | None           # what the passes have seen after this one: another than before is written down


class Step(NamedTuple):
    """What a rule's event does at a pass: whether the one that is open closes, whether one opens (both: a rule raised to
    critical), and since when the open one's rule is over (None: it holds)."""
    closes: bool
    opens: bool
    clear_since: datetime | None


def past(rule, value):
    """Whether a value is past an above or below rule's threshold."""
    return value > rule.threshold if rule.kind == AlarmKind.HIGH else value < rule.threshold


def there(state, binding):
    """The channel's state as its place sees it: emptied when its value was not measured while the binding held."""
    if binding.took(state.at):
        return state
    return replace(state, value=None, at=None, good_at=None, quality=None)


def _watched(rule, seen, value, at):
    """What the passes have seen after one that saw `value`, of the device time `at`: moved on when the value crossed the
    threshold, begun again when the rule was edited."""
    judged = f'{rule.kind} {rule.threshold!r}'
    if seen is None or seen.judged != judged:
        seen = Seen(judged)
    if past(rule, value):
        return seen if seen.past_since is not None else replace(seen, past_since=at)
    if seen.past_since is not None or seen.clear_at is None:
        return replace(seen, past_since=None, clear_at=at)
    return seen


def _past_for(rule, state, now, floor, seen, history):
    """(whether, seen): whether the channel's value has been past the threshold for the rule's time (the audit of
    2026-12-26, ALM-3 and MON-5), by its readings: the one standing `for_s` seconds ago (none before `floor`, when the
    channel came to its place, its pH scale changed or a pass saw the value inside) and every clean one since, a late one
    at its own time; one stamped ahead of `now` is not used. Or by what the passes saw (`seen`), unless a reading since
    says it was inside: then the time starts again. Nothing between two values that are past counts as past: the safer
    side of a gap."""
    begin = now - timedelta(seconds=rule.for_s)
    standing = history.value_at(begin, max(filter(None, (floor, seen.clear_at))))
    if standing is not None and past(rule, standing[1]) and history.last_inside(rule, begin, now) is None:
        return True, seen
    inside = history.last_inside(rule, min(begin, seen.past_since), now)
    if inside is not None and inside >= seen.past_since:
        return False, replace(seen, past_since=min(state.at, now))
    return inside is None and seen.past_since <= begin, seen


def holds(rule, state, online, now, opened, binding, scale_from, seen, history):
    """Judged: whether the rule holds for the channel at its place now (an open event closes only past the hysteresis).
    `state`: the channel's (sensors.read.State) as its place sees it (`there`); `online`: its device's; `opened`: whether
    an event of the rule is open there; `scale_from`: when a pH channel's scale changed, else None; `seen`: what the
    passes have seen there, None for nothing yet."""
    value = state.value
    if rule.kind == AlarmKind.NO_DATA:
        # Counted from where the value's freshness is (State.fresh_from), so a backlog replayed at a reconnect, received
        # now but measured long ago, keeps the rule holding as the page keeps saying "no recent data"; nothing since
        # the channel came: from then.
        last = state.fresh_from or binding.valid_from
        return Judged(now - last > timedelta(seconds=state.fresh_s + rule.for_s), value, seen)
    if rule.kind == AlarmKind.DEVICE_OFFLINE:
        return Judged(not online, value, seen)
    if value is None or not state.fresh:
        return Judged(opened, value, seen)      # nothing new to judge: an open event stays as it is
    if rule.kind == AlarmKind.RATE:
        # the value then, taken while bound here and still fresh then (`since`, a lower time bound for the look-up)
        then = now - timedelta(seconds=rule.for_s)
        before = history.value_at(then, max(binding.valid_from, then - timedelta(seconds=state.fresh_s)))
        if before is not None and scale_from is not None and before[0] < scale_from:
            before = None                       # on the scale before the change: no change of the water to compare
        moved = before is not None and binding.took(before[0]) and abs(value - before[1]) > rule.threshold
        return Judged(moved, value, seen)
    if rule.for_s:
        seen = _watched(rule, seen, value, min(state.at, now))
    if opened:
        high = rule.kind == AlarmKind.HIGH
        limit = rule.threshold - rule.hysteresis if high else rule.threshold + rule.hysteresis
        return Judged((value > limit) if high else (value < limit), value, seen)
    holding = past(rule, value)
    if holding and rule.for_s:
        holding, seen = _past_for(rule, state, now, max(filter(None, (binding.valid_from, scale_from))), seen, history)
    return Judged(holding, value, seen)


def step(holding, opened, clear_since, now, delay, *, gone=False, raised=False):
    """The Step of the rule's event at a pass where the rule holds or not. An open one closes once the rule has not held on
    any pass for `delay`: since the first pass that saw it over (`clear_since`, kept on the event; from `now` again when
    that lies ahead of a clock set back since: core.elapsed), or at once when its place's fish are `gone`; and when the
    rule was `raised` to critical while it was open, and another opens."""
    if holding:
        return Step(opened and raised, not opened or raised, None)
    if not opened or gone:
        return Step(opened, False, clear_since)
    if clear_since is None or elapsed.ahead(clear_since, now):
        clear_since = now
    return Step(now - clear_since >= delay, False, clear_since)
