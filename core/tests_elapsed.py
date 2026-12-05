"""Elapsed time is real time (core/elapsed.py): the one way to say how long it is from one moment to another, or which
moment lies a duration away, in UTC; and a guard that no code does that arithmetic on a moment of a site's clock.

Why a guard. Two aware moments that carry the same time zone object subtract by their wall times, and a duration added
to one moves its wall time (Python's datetime arithmetic; zoneinfo hands the same object for the same zone). So on the
night the clocks change a span reads an hour long or short: fish last fed at 00:00 on 27.03.2027 in Oslo had fasted 47
real hours at the start of 29.03.2027, and the wall clock said 48 (behaviour catalogue 6-B1). The guard reads every module
of the project's apps (not their tests) and fails on a subtraction or an addition with a moment of a site's clock in it,
or a comparison of two such moments, outside the exemptions below, each with its reason.

What the guard sees: the moments the project's own makers give on a site's clock (`start_of`, `end_of`, `fed_moment`,
`local_time`, Django's `localtime` and `make_aware`, `core.elapsed.shifted`, `datetime.combine(..., tzinfo=<a zone>)`,
`.astimezone(<a zone>)`), a feeding's `.moment`, and the names a function assigns from them. What it cannot see: such a
moment handed in as a parameter or kept on another attribute, and `max`, `min` or `sorted` over moments of one clock
(their order is the wall clock's, exact but for the hour the clocks go back, which no fast or plan starts in).

Kept on the wall clock or the calendar on purpose (not durations, so nothing to fix; named so nobody "fixes" them):
- a site's day: `farm.stock.dates.start_of` / `end_of` / `day_of`, every daily record's date, the correction window;
- whole fasting days: every day from the day a fast starts on to the handling is a fasting day in full
  (farm/handling/fasting.py, `Fast.first_day`, `covers`): the start itself is now real time, so a spring fast can start on
  the evening before the wall-clock one and its day is then a fasting day too;
- a shift's nominal length (hr/models/scheduling.py `span_minutes`: 22:00-06:00 is 8 h on the shift's form); the length
  worked on a day is real time already (hr/clock.py, `span` in UTC);
- the withdrawal of a medicine in days and degree-days, and degree-days themselves: calendar days by rule;
- the sensors' calendar-day steps (sensors/read.py, a start moved by whole local days) and the salted window of the alarm
  sources (alarms/sources.py: days back on the site's clock)."""
import ast
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

# The calls that give a moment on a site's clock (or any zone but UTC).
LOCAL_CALLS = {'start_of', 'end_of', 'fed_moment', 'local_time', 'localtime', 'make_aware', 'shifted'}
# The attributes that hold one: a last feeding's moment (farm.feeding.read.LastFed).
LOCAL_ATTRS = {'moment'}
# (module, function) -> why its arithmetic on a local moment is not a duration.
EXEMPT = {
    ('farm/stock/dates.py', 'end_of'): 'the last moment of a calendar day on the site’s clock: one microsecond '
                                       'before the next day starts there (a day boundary, never a duration)',
}


def _name(func):
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''


def _utc(node):
    return 'utc' in ast.unparse(node).lower()


def _local(node, names):
    """Whether `node` is a moment on a site's clock as far as the source says."""
    if isinstance(node, ast.Call):
        name = _name(node.func)
        if name in LOCAL_CALLS:
            return True
        if name == 'combine' and any(each.arg == 'tzinfo' and not _utc(each.value) for each in node.keywords):
            return True
        if name == 'astimezone' and node.args and not _utc(node.args[0]):
            return True
        if name == 'replace' and isinstance(node.func, ast.Attribute) and _local(node.func.value, names):
            return not any(each.arg == 'tzinfo' for each in node.keywords)
    if isinstance(node, ast.Attribute) and node.attr in LOCAL_ATTRS:
        return True
    return isinstance(node, ast.Name) and node.id in names


def _own(scope):
    """The nodes of a scope, without those of the functions and classes nested in it."""
    stack, found = list(ast.iter_child_nodes(scope)), []
    while stack:
        node = stack.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))
    return found


def wall_arithmetic(path, source):
    """[(path, line, function, the expression)] of `source`: every subtraction or addition with a local moment in it,
    and every comparison of two, outside EXEMPT."""
    tree = ast.parse(source)
    found = []
    for scope in [tree, *(node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))]:
        nodes, names = _own(scope), set()
        for _pass in range(2):          # a name assigned from a name assigned from a maker
            for node in nodes:
                if isinstance(node, ast.Assign) and (_local(node.value, names) or (
                        isinstance(node.value, ast.BinOp) and (_local(node.value.left, names)
                                                               or _local(node.value.right, names)))):
                    names |= {target.id for target in node.targets if isinstance(target, ast.Name)}
        owner = getattr(scope, 'name', '<module>')
        if (path, owner) in EXEMPT:
            continue
        for node in nodes:
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Sub, ast.Add)) and (
                    _local(node.left, names) or _local(node.right, names)):
                found.append((path, node.lineno, owner, ast.unparse(node)))
            elif isinstance(node, ast.Compare) and sum(_local(side, names) for side in (node.left, *node.comparators)) > 1:
                found.append((path, node.lineno, owner, ast.unparse(node)))
    return sorted(set(found))


class WallClockGuardTests(SimpleTestCase):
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
        ]
        allowed = [
            'def f(a, b):\n    return elapsed.between(a, b)\n',
            'def f():\n    return timezone.now() - timedelta(hours=1)\n',
            'def f(day):\n    return day - timedelta(days=1)\n',
            'def f(moment):\n    return moment.astimezone(UTC) - timedelta(hours=1)\n',
            'def f(d, t):\n    return datetime.combine(d, t, tzinfo=UTC) - timedelta(days=1)\n',
            'def f(found, now):\n    return now - found.at\n',
        ]
        for source in past:
            with self.subTest(past=source):
                self.assertEqual(len(wall_arithmetic('x.py', source)), 1)
        for source in allowed:
            with self.subTest(allowed=source):
                self.assertEqual(wall_arithmetic('x.py', source), [])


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
