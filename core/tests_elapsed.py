"""Elapsed time is real time (core/elapsed.py): the one way to say how long it is from one moment to another, or which
moment lies a duration away, in UTC; and a guard that no code does that arithmetic on a moment of a site's clock.

Why a guard. Two aware moments that carry the same time zone object subtract by their wall times, and a duration added
to one moves its wall time (Python's datetime arithmetic; zoneinfo hands the same object for the same zone). So on the
night the clocks change a span reads an hour long or short: fish last fed at 00:00 on 27.03.2027 in Oslo had fasted 47
real hours at the start of 29.03.2027, and the wall clock said 48 (behaviour catalogue 6-B1). The guard reads every module
of the project's apps (not their tests) and fails on a subtraction or an addition with a moment of a site's clock in it,
or a comparison of two such moments, outside the exemptions below, each with its reason.

What the guard sees: the moments given on a site's clock (or any zone but UTC) by the project's own makers (`start_of`,
`end_of`, `fed_moment`, `local_time`, Django's `localtime` and `make_aware`, `core.elapsed.shifted`) and by Python's:
`datetime(..., tzinfo=<a zone>)` and `datetime.combine(day, time, <a zone>)` (the zone by position or by name),
`.replace(tzinfo=<a zone>)` (and `.replace(...)` of such a moment that keeps its zone or drops it: the wall time stays),
`.astimezone(<a zone>)`, `datetime.now(<a zone>)` and `fromtimestamp(..., <a zone>)`; a feeding's `.moment` and a fast's
`.starts_at` (two fasts' starts compared by the wall could not tell the hour the clocks go back twice over); and every
name bound to one of them: a plain, annotated, unpacked (`a, b = x, y`) or walrus assignment, in a module, a function, and
the functions and lambdas nested in it (a parameter of the same name hides it). It counts a `-` or `+` and a `-=` or `+=`
with such a moment on either side, and a comparison of two.

What it cannot see, named so nobody counts on it: a moment handed in as a parameter, given by any other function, or kept
on another attribute or in a container (`for moment in moments`); a name rebound to something else further down (a name
once bound to a local moment counts as one in its whole function); and `max`, `min` and `sorted` over moments of one
clock, whose order is the wall clock's and wrong in the hour the clocks go back. A fast can start in that hour now that
its start is real time, so the orders of fasts and starts go by UTC by hand (farm/handling/fasting.py `start_of_fast`;
farm/feeding/read.py `fed_moment`; `fasts` compares two starts, which the guard sees).

Kept on the wall clock or the calendar on purpose (not durations, so nothing to fix; named so nobody "fixes" them):
- a site's day: `farm.stock.dates.start_of` / `day_of` (`end_of` is the moment before the next day starts, in real
  time), every daily record's date, the correction window;
- the days a fast covers: every day after the one it starts on to the handling is a fasting day in full, and the day it
  starts on is fed until its start (the owner's decision of 2026-12-06; farm/handling/fasting.py, `Fast.first_day`,
  `covers`, `feeds_until`; its share of the day's ration is real hours, `fed_share`): the start itself is real time, so
  a spring fast can start on the evening before the wall-clock one, and that day is fed until then;
- a shift's nominal length (hr/models/scheduling.py `span_minutes`: 22:00-06:00 is 8 h on the shift's form); the length
  worked on a day is real time already (hr/clock.py, `span` in UTC);
- the withdrawal of a medicine in days and degree-days, and degree-days themselves: calendar days by rule;
- the sensors' calendar-day steps (sensors/read.py, a start moved by whole local days; the day ticks of a binding's
  timeline, sensors/lists.py, EXEMPT) and the salted window of the alarm sources (alarms/sources.py: days back on the
  site's clock)."""
import ast
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

from core import elapsed

# The calls that give a moment on a site's clock (or any zone but UTC).
LOCAL_CALLS = {'start_of', 'end_of', 'fed_moment', 'local_time', 'localtime', 'make_aware', 'shifted'}
# The attributes that hold one: a last feeding's moment (farm.feeding.read.LastFed) and the start of a fast
# (farm.handling.fasting.Start, Fast; a shift's `starts_at` is a time of day, and nothing adds to or compares two of them).
LOCAL_ATTRS = {'moment', 'starts_at'}
# Python's makers that take a zone: the call -> (the zone's position, its name).
ZONED_CALLS = {'datetime': (7, 'tzinfo'), 'combine': (2, 'tzinfo'), 'now': (0, 'tz'), 'fromtimestamp': (1, 'tz'),
               'astimezone': (0, 'tz')}
# (module, function) -> why its arithmetic on a local moment is not a duration.
EXEMPT = {
    ('sensors/lists.py', 'binding_timeline'): 'the day ticks of a binding’s timeline: midnights on the place’s clock, '
                                              'whole calendar days apart (a tick is a date, never a duration)',
}


def _name(func):
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''


def _utc(node):
    return 'utc' in ast.unparse(node).lower()


def _zone(call, position, keyword):
    """The zone argument of `call` (by position or by name), or None."""
    if len(call.args) > position:
        return call.args[position]
    return next((each.value for each in call.keywords if each.arg == keyword), None)


def _a_zone(node):
    """Whether `node` names a time zone other than UTC (not None, not UTC)."""
    return node is not None and not (isinstance(node, ast.Constant) and node.value is None) and not _utc(node)


def _local(node, names):
    """Whether `node` is a moment on a site's clock as far as the source says."""
    if isinstance(node, ast.NamedExpr):
        return _local(node.value, names)
    if isinstance(node, ast.Call):
        name = _name(node.func)
        if name in LOCAL_CALLS:
            return True
        if name == 'replace' and isinstance(node.func, ast.Attribute):
            zone = next((each.value for each in node.keywords if each.arg == 'tzinfo'), False)
            if zone is False or (isinstance(zone, ast.Constant) and zone.value is None):
                return _local(node.func.value, names)        # the same wall time, zoned or naive
            return _a_zone(zone)
        if name in ZONED_CALLS:
            return _a_zone(_zone(node, *ZONED_CALLS[name]))
    if isinstance(node, ast.Attribute) and node.attr in LOCAL_ATTRS:
        return True
    return isinstance(node, ast.Name) and node.id in names


def _local_side(node, names):
    """Whether `node` is a local moment or a sum or difference with one in it."""
    return _local(node, names) or (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Sub, ast.Add))
                                   and (_local_side(node.left, names) or _local_side(node.right, names)))


def _bound(target, value):
    """(name, value) of each name `target = value` binds: a tuple unpacks into its parts."""
    if isinstance(target, ast.Name):
        return [(target.id, value)]
    if (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
            and len(target.elts) == len(value.elts)):
        return [pair for each, part in zip(target.elts, value.elts) for pair in _bound(each, part)]
    return []


def _bindings(node):
    if isinstance(node, ast.Assign):
        return [pair for target in node.targets for pair in _bound(target, node.value)]
    if isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
        return _bound(node.target, node.value)
    return []


def _own(scope):
    """The nodes of a scope, without those of the functions, lambdas and classes nested in it (which are among them)."""
    stack, found = list(ast.iter_child_nodes(scope)), []
    while stack:
        node = stack.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))
    return found


def _parameters(scope):
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return set()
    arguments = scope.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return {each.arg for each in every if each is not None}


def _scan(path, scope, owner, outer, found):
    """Each finding of `scope` and of the scopes nested in it; `outer`: the local names of the scopes around it."""
    nodes = _own(scope)
    names = set(outer) - _parameters(scope)
    while True:                         # a name bound to a name bound to a maker, to the end of the chain
        more = {name for node in nodes for name, value in _bindings(node) if _local_side(value, names)}
        if more <= names:
            break
        names |= more
    if (path, owner) not in EXEMPT:
        for node in nodes:
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Sub, ast.Add)) and (
                    _local(node.left, names) or _local(node.right, names)):
                found.append((path, node.lineno, owner, ast.unparse(node)))
            elif isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.Sub, ast.Add)) and (
                    _local(node.target, names) or _local(node.value, names)):
                found.append((path, node.lineno, owner, ast.unparse(node)))
            elif isinstance(node, ast.Compare) and sum(_local(side, names) for side in (node.left, *node.comparators)) > 1:
                found.append((path, node.lineno, owner, ast.unparse(node)))
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _scan(path, node, node.name, names, found)
        elif isinstance(node, ast.Lambda):
            _scan(path, node, owner, names, found)        # a lambda is its function's, for EXEMPT
        elif isinstance(node, ast.ClassDef):
            _scan(path, node, owner, names, found)


def wall_arithmetic(path, source):
    """[(path, line, function, the expression)] of `source`: every subtraction or addition (`-`, `+`, `-=`, `+=`) with a
    local moment in it, and every comparison of two, outside EXEMPT."""
    found = []
    _scan(path, ast.parse(source), '<module>', set(), found)
    return sorted(set(found))


class WallClockGuardTests(SimpleTestCase):
    maxDiff = None              # a finding is named in full, every one of them

    def test_no_code_works_out_a_duration_on_a_sites_clock(self):
        base, found = Path(settings.BASE_DIR).resolve(), []
        for config in apps.get_app_configs():
            path = Path(config.path).resolve()
            if not path.is_relative_to(base):
                continue
            for source in path.rglob('*.py'):
                parts = source.relative_to(base).parts
                if 'tests' in parts or 'migrations' in parts or source.name.startswith('test'):
                    continue
                found += wall_arithmetic('/'.join(parts), source.read_text(encoding='utf-8'))
        self.assertEqual([f'{path}:{line} ({owner}): {text}' for path, line, owner, text in found], [],
                         'a duration on the wall clock: use core.elapsed (between, shifted)')
        for (module, function), why in EXEMPT.items():
            self.assertIn(f'def {function}(', (base / module).read_text(encoding='utf-8'), why)

    def test_the_guard_sees_each_way(self):
        """What the guard counts and what it lets be, each a source of its own."""
        past = [
            'def f(day, unit, moment):\n    return start_of(day, unit) - moment\n',
            'def f(fed):\n    return fed.moment + timedelta(hours=48)\n',
            'def f(day, unit):\n    return start_of(day, unit) - timedelta(hours=48)\n',
            'def f(day, unit, fed):\n    due = elapsed.shifted(fed.moment, timedelta(hours=1))\n    return start_of(day, unit) < due\n',
            'def f(d, t, zone, other):\n    return datetime.combine(d, t, tzinfo=zone) - other\n',
            'def f(at, zone, now):\n    local = timezone.localtime(at, zone)\n    return now - local\n',
            'def f(moment, other):\n    return elapsed.shifted(moment, timedelta(hours=1)) - other\n',
            'def f(moment, zone):\n    return moment.astimezone(zone) + timedelta(minutes=30)\n',
            # review 2 of core-fixes-2, L3: each way the first guard did not see
            'def f(day, unit, other):\n    start, end = start_of(day, unit), other\n    return start - timedelta(hours=1)\n',
            'def f(day, unit):\n    moment = start_of(day, unit)\n    moment += timedelta(hours=1)\n    return moment\n',
            'def f(moment, day, unit):\n    moment -= start_of(day, unit)\n    return moment\n',
            'def f(items, unit):\n    return sorted(items, key=lambda item: start_of(item.day, unit) - timedelta(hours=1))\n',
            'def f(day, unit):\n    start = start_of(day, unit)\n    return lambda other: other - start\n',
            'def f(day, unit):\n    start = start_of(day, unit)\n    def g(other):\n        return other - start\n    return g\n',
            'def f(zone):\n    return datetime(2027, 3, 28, tzinfo=zone) + timedelta(hours=1)\n',
            'def f(zone):\n    return datetime(2027, 3, 28, 0, 0, 0, 0, zone) + timedelta(hours=1)\n',
            'def f(moment, zone):\n    return moment.replace(tzinfo=zone) - timedelta(hours=1)\n',
            'def f(day, unit):\n    return start_of(day, unit).replace(tzinfo=None) - timedelta(hours=1)\n',
            'def f(d, t, zone):\n    return datetime.combine(d, t, zone) + timedelta(hours=1)\n',
            'def f(zone):\n    return datetime.now(zone) - timedelta(hours=1)\n',
            'def f(stamp, zone):\n    return datetime.fromtimestamp(stamp, zone) - timedelta(hours=1)\n',
            'def f(day, unit, other):\n    start: datetime = start_of(day, unit)\n    return start < start_of(other, unit)\n',
            'def f(day, unit):\n    if (start := start_of(day, unit)) is not None:\n        return start - timedelta(hours=1)\n',
            'START = start_of(DAY, UNIT)\ndef f(other):\n    return START - other\n',
            'class C:\n    def f(self, day, unit):\n        return start_of(day, unit) - timedelta(hours=1)\n',
            'def f(fast, found):\n    return fast.starts_at < found.starts_at\n',
        ]
        allowed = [
            'def f(a, b):\n    return elapsed.between(a, b)\n',
            'def f():\n    return timezone.now() - timedelta(hours=1)\n',
            'def f(day):\n    return day - timedelta(days=1)\n',
            'def f(moment):\n    return moment.astimezone(UTC) - timedelta(hours=1)\n',
            'def f(d, t):\n    return datetime.combine(d, t, tzinfo=UTC) - timedelta(days=1)\n',
            'def f(found, now):\n    return now - found.at\n',
            'def f(fast, found):\n    return elapsed.between(found.starts_at, fast.starts_at) < timedelta(0)\n',
            'def f(d, t):\n    return datetime.combine(d, t, dt_timezone.utc) - timedelta(days=1)\n',
            'def f(moment):\n    return moment.replace(tzinfo=UTC) - timedelta(hours=1)\n',
            'def f(moment):\n    return moment.replace(tzinfo=None) - timedelta(hours=1)\n',
            'def f():\n    return datetime(2027, 3, 28, tzinfo=UTC) + timedelta(hours=1)\n',
            'def f():\n    return datetime.now(UTC) - timedelta(hours=1)\n',
            'def f(day, unit):\n    start = start_of(day, unit)\n    def g(start):\n        return start - timedelta(hours=1)\n    return g\n',
            'def f(day, unit):\n    return start_of(day, unit).date() - timedelta(days=1)\n',
            'def f(day, unit, total):\n    total += timedelta(hours=1)\n    return total, start_of(day, unit)\n',
        ]
        for source in past:
            with self.subTest(past=source):
                self.assertEqual(len(wall_arithmetic('x.py', source)), 1, wall_arithmetic('x.py', source))
        for source in allowed:
            with self.subTest(allowed=source):
                self.assertEqual(wall_arithmetic('x.py', source), [])

    def test_an_exemption_holds_for_its_function_only(self):
        source = 'def binding_timeline(day, unit):\n    return start_of(day, unit) + timedelta(days=1)\n'
        self.assertEqual(wall_arithmetic('sensors/lists.py', source), [])
        self.assertEqual(len(wall_arithmetic('sensors/read.py', source)), 1)
        self.assertEqual(len(wall_arithmetic('sensors/lists.py', source.replace('binding_timeline', 'other'))), 1)


OSLO, LOS_ANGELES = ZoneInfo('Europe/Oslo'), ZoneInfo('America/Los_Angeles')


def at(day, hour, zone):
    return datetime.combine(day, time(hour), tzinfo=zone)


class ElapsedTests(SimpleTestCase):
    """core.elapsed across the 2027 clock changes: Oslo forward on 28 March and back on 31 October, Los Angeles forward on
    14 March."""

    def test_the_time_between_two_moments_of_one_clock_is_real_time(self):
        from core import elapsed
        self.assertEqual(elapsed.between(at(date(2027, 3, 27), 0, OSLO), at(date(2027, 3, 29), 0, OSLO)), timedelta(hours=47))
        self.assertEqual(elapsed.between(at(date(2027, 10, 30), 0, OSLO), at(date(2027, 11, 1), 0, OSLO)),
                         timedelta(hours=49))
        self.assertEqual(elapsed.between(at(date(2027, 3, 13), 0, LOS_ANGELES), at(date(2027, 3, 15), 0, LOS_ANGELES)),
                         timedelta(hours=47))
        self.assertEqual(elapsed.between(at(date(2027, 3, 29), 0, OSLO), at(date(2027, 3, 27), 0, OSLO)),
                         -timedelta(hours=47))

    def test_a_moment_a_duration_away_is_real_time_on_its_own_clock(self):
        from core import elapsed
        back = elapsed.shifted(at(date(2027, 3, 29), 0, OSLO), -timedelta(hours=48))
        self.assertEqual((back, back.tzinfo), (datetime(2027, 3, 26, 23, 0, tzinfo=OSLO), OSLO))
        self.assertEqual(back.astimezone(UTC), datetime(2027, 3, 26, 22, 0, tzinfo=UTC))
        ahead = elapsed.shifted(at(date(2027, 10, 30), 0, OSLO), timedelta(hours=48))
        self.assertEqual(ahead, datetime(2027, 10, 31, 23, 0, tzinfo=OSLO))
        self.assertEqual(elapsed.shifted(at(date(2027, 3, 15), 0, LOS_ANGELES), -timedelta(hours=48)),
                         datetime(2027, 3, 12, 23, 0, tzinfo=LOS_ANGELES))

    def test_a_naive_moment_has_no_real_time(self):
        from core import elapsed
        with self.assertRaises(ValueError):
            elapsed.between(datetime(2027, 3, 27), at(date(2027, 3, 29), 0, OSLO))
        with self.assertRaises(ValueError):
            elapsed.shifted(datetime(2027, 3, 27), timedelta(hours=1))


class SinceTests(SimpleTestCase):
    """How long ago the platform stamped a time (`elapsed.since`): one ahead of its clock is longer ago than any wait
    (audit of 2026-12-26, ALM-4), but for the skew between two clocks."""

    def test_a_time_ahead_of_the_clock_is_longer_ago_than_any_wait(self):
        now = datetime(2027, 3, 28, 1, tzinfo=UTC)
        for seconds, found in ((-30, timedelta(seconds=30)), (0, timedelta()), (10, timedelta(seconds=-10)),
                               (11, timedelta.max), (3600, timedelta.max)):
            with self.subTest(seconds=seconds):
                moment = now + timedelta(seconds=seconds)
                self.assertEqual(elapsed.since(moment, now), found)
                self.assertEqual(elapsed.ahead(moment, now), seconds > 10)

    def test_it_is_real_time_over_the_clock_change(self):
        oslo = ZoneInfo('Europe/Oslo')
        self.assertEqual(elapsed.since(datetime(2027, 3, 28, 1, 30, tzinfo=oslo), datetime(2027, 3, 28, 3, 30, tzinfo=oslo)),
                         timedelta(hours=1))
