"""The tests' clock. A test whose records are dated on fixed days must not read the day it runs on: the rules that count
from today (a record dated at most the correction window back, nothing in the future, a value's freshness) would fail
it, or pass it, by the calendar. `FrozenClock` holds the clock the code reads at one moment for a test class's whole
life, its class data included. That clock is `django.utils.timezone.now`: the code's days and moments come from it
(core.dates, farm.stock.dates; core/tests_company_clock.py refuses `date.today()` and the like). Not held: the
database's own clock (`now()` in SQL). A model field's default names `core.models.now`, which reads this clock when the
row is made (a default of `timezone.now` kept the real function and is refused, core/tests_company_clock.py).

Nor must a test read the hour it runs at. The server's day (UTC) and the company's (settings.COMPANY_TIME_ZONE, Oslo)
differ for an hour or two before every UTC midnight, and a site on a third zone differs for longer: a test that says
"today" on one clock while the code reads another passes all day and fails in those hours. `BAD_HOURS` are moments
inside them; core/tests_day_boundary.py runs the tests that count days again at each (`at_bad_hours`), and
`TEST_CLOCK` starts a whole run's clock at any moment (`run_clock`: scripts/test.sh passes it on), to look for more.

Nor must a test time the machine it runs on. A wall-clock bound ("this took under half a second") passes on a quiet
machine and fails on a loaded one, and says nothing of why the code is quick: what keeps a round, a page or a lookup
cheap is what it reads, and that the database counts exactly: `reads` gives the rows a block read of each table, by
PostgreSQL's own counters, and the rows each of its statements handed back: the same on any machine.
core/tests_wall_clock.py refuses a test that asserts on a time it measured."""
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.db import DEFAULT_DB_ALIAS, connections
from django.test import TransactionTestCase

from core.modules import is_test_module  # noqa: F401  a re-export: production imports core.modules, never this module
from core.pagesays import clock_held as held  # noqa: F401  a re-export: whether timezone.now() stands still

CLOCK = 'django.utils.timezone.now'


# Moments at which the UTC day is not the company's (Europe/Oslo unless the environment names another). The first is
# the middle of the CI run that found the class (run 42921917659, 23:17 to 23:57 UTC on 10.11.2026).
BAD_HOURS = {
    'WinterNight': datetime(2026, 11, 10, 23, 30, tzinfo=dt_timezone.utc),      # 00:30 on the 11th in Oslo (UTC+1)
    'SummerNight': datetime(2026, 7, 10, 22, 30, tzinfo=dt_timezone.utc),       # 00:30 on the 11th in Oslo (UTC+2)
    'JustBeforeOslosMidnight': datetime(2026, 11, 10, 22, 59, 59, tzinfo=dt_timezone.utc),   # the same day on both
    'JustAfterOslosMidnight': datetime(2026, 11, 10, 23, 0, 0, tzinfo=dt_timezone.utc),      # Oslo is a day ahead
    'NewYearsEve': datetime(2026, 12, 31, 23, 30, tzinfo=dt_timezone.utc),      # 2027 in Oslo, 2026 on the server
}


class FrozenClock:
    """Mixed in before the TestCase: `timezone.now()` is NOW (an aware datetime) while the class's data is made
    (setUpTestData) and in every test of it, and the real clock again afterwards, also when the set-up fails."""
    NOW = None
    RUNS_ON = False             # StartedClock: the clock starts at NOW and runs on

    @classmethod
    def setUpClass(cls):
        if cls.NOW is None or cls.NOW.tzinfo is None:
            raise TypeError(f'{cls.__name__}.NOW is the moment its clock stands at: an aware datetime.')
        if cls.RUNS_ON:
            began = datetime.now(dt_timezone.utc)
            clock = mock.patch(CLOCK, side_effect=lambda: cls.NOW + (datetime.now(dt_timezone.utc) - began))
        else:
            clock = mock.patch(CLOCK, return_value=cls.NOW)
        clock.start()
        cls.addClassCleanup(clock.stop)
        super().setUpClass()


class StartedClock(FrozenClock):
    """As FrozenClock, but the clock starts at NOW when the class's data is made and runs on from there: for tests
    whose records must be made one after the other (the newest by `created_at`, a history in order), which a clock
    that stands gives the same moment. The day and the year are NOW's all the same (a class runs for seconds)."""
    RUNS_ON = True


# The time zones the tests put a site, a person or a clock on, beside UTC and the company's: NoMidnightInside keeps clear
# of each one's midnight. core.tests_testing holds it to every zone named in a test module, so a new one cannot slip by.
TEST_ZONES = ('America/Halifax', 'America/Los_Angeles', 'America/New_York', 'America/Santiago', 'Asia/Kolkata',
              'Asia/Tokyo', 'Europe/Istanbul', 'Europe/London', 'Pacific/Auckland', 'Pacific/Kiritimati', 'Pacific/Pago_Pago')


class NoMidnightInside:
    """Mixed in before the TestCase (or into a base of many): for a class whose set-up reads today and whose tests let the
    code read it again (a dialog shown, then posted; a command that dates its records today; a stocking dated today and
    the day's figures). On the real clock a midnight that fell between the two gave them two days (CI run 46321573773).
    The class's clock is the run's, unless a midnight of UTC, of the company or of a zone the tests put a site on
    (TEST_ZONES: a third zone's midnight fell inside the nightly's hours, REVIEW-1 T1-4) comes within MARGIN of the
    class's start: then it starts just after that midnight (and the next, while another follows within MARGIN) and runs
    on from there. So no midnight falls inside a class (none
    runs for an hour), whenever it runs, and the code's clock is never behind the database's; the midnight check
    (TEST_MIDNIGHT) leaves such a class on this clock. A class of it that holds a clock of its own (FrozenClock,
    StartedClock) keeps that one."""
    MARGIN_MINUTES = 60

    @classmethod
    def clear_of_midnight(cls, moment):
        """`moment`, or just after the midnight of UTC, of the company or of a zone of TEST_ZONES that comes within MARGIN
        of it (and past the next, while one follows within MARGIN)."""
        from datetime import timedelta

        from django.conf import settings
        from zoneinfo import ZoneInfo
        zones = [dt_timezone.utc, ZoneInfo(settings.COMPANY_TIME_ZONE), *(ZoneInfo(name) for name in TEST_ZONES)]
        start, margin = moment, timedelta(minutes=cls.MARGIN_MINUTES)
        moved = True
        while moved:
            moved = False
            for zone in zones:
                local = start.astimezone(zone)
                midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tzinfo=zone)
                if midnight - start < margin:
                    start, moved = midnight.astimezone(dt_timezone.utc) + timedelta(seconds=1), True
        return start

    @classmethod
    def setUpClass(cls):
        if not issubclass(cls, FrozenClock):
            from django.utils import timezone
            # From the clock as the run gives it (the real one, or TEST_CLOCK's), and on at real speed, on a clock of
            # the class's own: the midnight check's (TEST_MIDNIGHT) is not this class's.
            start, began = cls.clear_of_midnight(timezone.now()), datetime.now(dt_timezone.utc)
            clock = mock.patch(CLOCK, side_effect=lambda: start + (datetime.now(dt_timezone.utc) - began))
            clock.start()
            cls.addClassCleanup(clock.stop)
        super().setUpClass()


def at_bad_hours(namespace, *cases, moments=BAD_HOURS):
    """Puts into `namespace` (a test module's globals()) one class per test class of `cases` and moment of `moments`:
    the same tests with the clock held at that moment (`<Case>At<Moment>`). The cases are given as attributes of their
    modules (`test_pages.WallTests`): a class imported by name would be collected a second time where it is imported."""
    for case in cases:
        for name, moment in moments.items():
            frozen = type(f'{case.__name__}At{name}', (FrozenClock, case), {
                'NOW': moment, '__module__': namespace['__name__'],
                '__doc__': f'{case.__module__}.{case.__name__} with the clock held at {moment.isoformat()}.'})
            namespace[frozen.__name__] = frozen


def run_clock(text=None):
    """The clock of a whole run started at the moment `text` (ISO, with its offset: 2026-11-10T23:30:00+00:00) and
    running on from there, or None without one (TEST_CLOCK in the environment unless given): started by the test runner
    before any test or class data (config/test_runner.py), in every worker. A class's FrozenClock still holds its own.
    The database's clock stays the real one, so a test that compares the two fails in such a run: it is a way to look
    for tests that read the hour, the day or the year they run in, not a way to run the suite. What fails by the run's
    own making, and says nothing of the code: the tests of this module (they compare with the real clock), a test that
    runs makemigrations (the clock is a mock where a migration names `timezone.now`), and a test that writes a row the
    product judges on the database's clock on the code's (core.testing.database_now is the way). The account mails'
    lease no longer does: its rows' default is core.models.now, the run's clock (core 0023)."""
    text = os.environ.get('TEST_CLOCK', '') if text is None else text
    if not text:
        return None
    start = datetime.fromisoformat(text)
    if start.tzinfo is None:
        raise ValueError(f'TEST_CLOCK {text!r} is the moment the run\'s clock starts at: give its offset (+00:00).')
    began = datetime.now(dt_timezone.utc)
    clock = mock.patch(CLOCK, side_effect=lambda: start + (datetime.now(dt_timezone.utc) - began))
    clock.start()
    return clock


# ---- A midnight inside every test ----------------------------------------------------------------------------------
# The clocks a midnight is put inside every test of: UTC's (the server's) and the company's (settings.COMPANY_TIME_ZONE).
MIDNIGHTS = ('utc', 'company')
# The tests left out of a run with a midnight inside each, each with why: {test id or `module.Class`: reason}. Exact
# names; the list may only shrink (core.tests_testing.MidnightTests holds it to MIDNIGHT_EXEMPT_MOST). A test that reads
# today in its set-up and again in its body is not exempted: its class keeps a clock of its own (NoMidnightInside,
# FrozenClock), which this clock never overrides; a row the code judges on the database's clock is written on it
# (database_now).
MAKEMIGRATIONS = ('runs makemigrations, which reads the migration files: they name django.utils.timezone.now as a '
                  'field default, and under this check that name is the check\'s clock, a mock the autodetector cannot '
                  'deconstruct (ValueError in deep_deconstruct). Not a clock the code reads.')
MIDNIGHT_EXEMPT = {
    'core.tests.DatabaseTests.test_the_migrations_match_the_models': MAKEMIGRATIONS,
    'monitoring.tests.test_boards.MigrationTests.test_the_models_and_the_migration_agree': MAKEMIGRATIONS,
}
MIDNIGHT_EXEMPT_MOST = 2


def _steady():
    """The time now as a clock that never goes back: the machine's own, set right while a run goes, can (CI run 53178595818: a
    share's revoke was dated before the share)."""
    from datetime import timedelta
    from time import monotonic
    began, at = datetime.now(dt_timezone.utc), monotonic()
    return lambda: began + timedelta(seconds=monotonic() - at)


class MidnightClock:
    """The clock of a run with a midnight inside every test (`TEST_MIDNIGHT`): before a test's body (its class's data, its
    set-up) the clock reads just before the next midnight of `zone` after the run began, crawling (a thousandth of real
    time, so records made one after the other keep their order and a minute of set-up stays under a midnight that is a
    minute away for a thousand of them); in the body it reads just after that midnight and runs at real speed from
    there. So every test whose set-up says "today" while its body lets the code say it again sees two days, at once and
    every run, not only when a real midnight falls inside it (CI run 46321573773)."""
    LEAD = 60                   # seconds before the midnight the crawl starts at

    def __init__(self, zone, real=None):
        from datetime import time as day_time, timedelta
        self._real = real or _steady()
        local = self._real().astimezone(zone)
        self.midnight = datetime.combine(local.date() + timedelta(days=1), day_time(0), tzinfo=zone)
        self._spent = 0.0       # real seconds spent before bodies so far
        self._since = self._real()
        self._in_body = False

    def now(self):
        from datetime import timedelta
        elapsed = (self._real() - self._since).total_seconds()
        if self._in_body:
            moment = self.midnight + timedelta(seconds=1 + elapsed)
        else:
            moment = self.midnight - timedelta(seconds=self.LEAD - (self._spent + elapsed) / 1000)
        return moment.astimezone(dt_timezone.utc)    # in UTC, as Django's own: code may read its fields (hour, date)

    def body(self):
        """A test's body begins: the clock goes past the midnight."""
        if not self._in_body:
            self._spent += (self._real() - self._since).total_seconds()
            self._since, self._in_body = self._real(), True

    def outside(self):
        """A test's body has ended: the clock goes back before the midnight, where it crawled to."""
        if self._in_body:
            self._since, self._in_body = self._real(), False


def midnight_between(which=None, again=False):
    """`TEST_MIDNIGHT=utc` or `=company` (scripts/test.sh passes it on; CI runs the suite once with each): every test's
    set-up runs just before a midnight of that clock and its body just after it (MidnightClock), in every worker; the
    tests of MIDNIGHT_EXEMPT are skipped, with their reason. Returns a stop function, or None without one. A class with a
    clock of its own (FrozenClock, StartedClock, NoMidnightInside, a test's own patch) holds it over this one. Not with
    TEST_CLOCK. Once a process: a worker that finds it there already keeps that one, unless `again` (a test of this
    function); installed twice, a worker's tests met two clocks (run 46441524117, core.tests_testing)."""
    import unittest

    from django.conf import settings
    from zoneinfo import ZoneInfo
    which = os.environ.get('TEST_MIDNIGHT', '') if which is None else which
    if not which:
        return None
    if which not in MIDNIGHTS:
        raise ValueError(f'TEST_MIDNIGHT {which!r}: one of {", ".join(MIDNIGHTS)}.')
    if os.environ.get('TEST_CLOCK'):
        raise ValueError('TEST_MIDNIGHT and TEST_CLOCK each set the run\'s clock: give one.')
    if getattr(unittest.TestCase._callTestMethod, 'midnight', None) is not None and not again:
        return None
    clock_of = MidnightClock(ZoneInfo('UTC' if which == 'utc' else settings.COMPANY_TIME_ZONE))
    clock = mock.patch(CLOCK, side_effect=clock_of.now)
    clock.start()
    original = unittest.TestCase._callTestMethod

    def call(test, method):
        cls = type(test)
        reason = MIDNIGHT_EXEMPT.get(test.id()) or MIDNIGHT_EXEMPT.get(f'{cls.__module__}.{cls.__qualname__}')
        if reason:
            raise unittest.SkipTest(f'TEST_MIDNIGHT: {reason}')
        clock_of.body()
        try:
            return original(test, method)
        finally:
            clock_of.outside()
    call.midnight = clock_of
    unittest.TestCase._callTestMethod = call

    def stop():
        unittest.TestCase._callTestMethod = original
        clock.stop()
    return stop


def database_now(using=DEFAULT_DB_ALIAS):
    """The database's own clock as the product's checks read it: `statement_timestamp()`, which Django's `Now()` is on
    PostgreSQL (never `now()`, the transaction's start: a TestCase's transaction starts at its class's first query, so a
    row written "N s ago" on it would be N s plus the class's age old when the product reads it). For the moments a test
    writes into rows the code judges on that clock and not on the code's: the alarm worker's row (alarms.watch, against
    `Now()`), a team member's or a share's window (experiments.sealing.live, `Now()`), what a worker in a process of its
    own reads. Written on the code's clock they were hours off it whenever the two differ (a held clock, the midnight
    check: run 46418507969)."""
    with connections[using].cursor() as cursor:
        cursor.execute('SELECT statement_timestamp()')
        return cursor.fetchone()[0]


@contextmanager
def one_moment():
    """`timezone.now()` held at the moment the block starts, for the whole block: for a test that renders two things and
    compares what they say (a page in its two looks), when what they say has the time on it (the Production overview's
    "Stock records at 21:59"). Two renders on either side of a minute's edge said two different times (CI run
    46062378753, monitoring.tests.test_silent_oxygen; 46117946195, the calculator's report); held, both say the same.
    Yields the moment."""
    from django.utils import timezone
    moment = timezone.now()
    with mock.patch(CLOCK, return_value=moment):
        yield moment


# ---- What a block reads ----------------------------------------------------------------------------------------------
# Transaction control: run as it is, never counted around (after a failed statement only a rollback may run).
CONTROL = re.compile(r'\s*(savepoint|rollback|release|begin|commit|start transaction)\b', re.IGNORECASE)


class Unmeasured(AssertionError):
    """A statement `reads` could not measure touches the table asked about: the answer would be a silent zero."""


@dataclass(frozen=True)
class Statement:
    sql: str
    returned: int | None     # the rows it handed back to Python (None: a server-side cursor's, not known when it runs)
    read: dict               # {table: rows it read}, the tables it read none of left out


def _counters(connection):
    """{schema.table: rows read} by this connection in this transaction, from PostgreSQL's own counters (the
    pg_stat_xact_user_tables figures, by function): the live rows sequential scans of the table handed up, and the
    entries its indexes handed out (an index scan, an index-only scan, a bitmap). Exact integers, never a plan's rounded
    average. Not in them: the dead rows a sequential scan steps over, the pages it reads to find them, TOAST: a table
    churned between vacuums (a queue: alarm_outbox, alarm_open) reads as cheaper than its pages are. An index scan's
    dead entries are in them, until the scan marks them dead. Keyed by schema, so a name two schemas have is two."""
    with connection.wrap_database_errors, connection.connection.cursor() as cursor:
        cursor.execute(r"""
            SELECT n.nspname || '.' || c.relname, pg_stat_get_xact_tuples_returned(c.oid)
                   + COALESCE((SELECT sum(pg_stat_get_xact_tuples_returned(i.indexrelid)) FROM pg_index i
                               WHERE i.indrelid = c.oid), 0)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'm') AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%'
        """)
        return {name: int(count) for name, count in cursor.fetchall()}


def _difference(after, before):
    return {name: count - before.get(name, 0) for name, count in after.items() if count != before.get(name, 0)}


def _qualified(relation):
    """`alarms` is public's; `_timescaledb_internal._hyper_1_1_chunk` is as given."""
    return relation if '.' in relation else f'public.{relation}'


def _names(sql, relation):
    name = _qualified(relation).split('.', 1)[1]
    return re.search(rf'(?<![\w$]){re.escape(name)}(?![\w$])', sql) is not None


class Reads(list):
    """The statements a `reads` block ran on its connection (each a Statement, in order), the rows the whole block read
    of each table (`counted`, every statement of the connection included, however it was written: a UNION, an
    executemany, a cursor's later fetches), and the statements it saw run on another thread's connection
    (`elsewhere`), which no counter of this connection sees."""

    def __init__(self):
        super().__init__()
        self.counted = {}
        self.elsewhere = []

    def _measured(self, relation):
        missed = [sql for sql in self.elsewhere if _names(sql, relation)]
        if missed:
            raise Unmeasured(f'{len(missed)} statement(s) naming {relation} ran on another thread, where this block '
                             f'counts nothing: {missed[0][:300]}')

    def read(self, relation):
        """The rows the block read of `relation` (sequentially, or as its indexes' entries)."""
        self._measured(relation)
        return self.counted.get(_qualified(relation), 0)

    def most_returned(self, relation=None):
        """The most rows one statement handed back (of those that read `relation`, if given); 0 when none did."""
        if relation is not None:
            self._measured(relation)
        found = [statement for statement in self if relation is None or _qualified(relation) in statement.read]
        # A server-side cursor reads its rows when they are fetched, after its statement: asked of its text.
        unknown = [statement.sql for statement in self if statement.returned is None
                   and (relation is None or _qualified(relation) in statement.read or _names(statement.sql, relation))]
        if unknown:
            raise Unmeasured(f'{len(unknown)} statement(s) reading {relation or "anything"} handed their rows back '
                             f'through a server-side cursor, after they ran: {unknown[0][:300]}')
        return max((statement.returned for statement in found), default=0)

    def reads(self):
        """{table: rows read} of the tables the block read at all, for a test's message and its measurement line."""
        return dict(sorted(self.counted.items()))

    def described(self, relation, more_than=100):
        """The statements that read more than `more_than` rows of `relation`, most first, with what they read: for a
        bound's message, so a failure names the statement to look at."""
        relation = _qualified(relation)
        heavy = sorted((statement for statement in self if statement.read.get(relation, 0) > more_than),
                       key=lambda statement: -statement.read[relation])
        return '\n'.join(f'{statement.read[relation]:,} rows: {statement.sql[:400]}' for statement in heavy) or (
            f'no single statement read more than {more_than} rows of {relation}: the block\'s own reads, or a cursor')


@contextmanager
def reads(using=DEFAULT_DB_ALIAS):
    """What the block reads of each table, counted by PostgreSQL (`_counters`) around the block and around each statement
    it runs on the database `using`, and the rows each statement hands back. Nothing is run twice and nothing is left
    out on this connection; a statement on another thread's connection is kept in `elsewhere`, and asking about a
    table one of them names raises Unmeasured. Inside a transaction only (a TestCase's test): the counters are the
    transaction's."""
    from django.db.backends.utils import CursorWrapper

    connection = connections[using]
    if not connection.in_atomic_block:
        raise RuntimeError('reads() counts what the transaction read: run it inside one (a TestCase).')
    found, mine = Reads(), threading.get_ident()

    def count(execute, sql, params, many, context):
        if CONTROL.match(sql):          # a savepoint and its rollback read nothing (and may follow a failed statement)
            return execute(sql, params, many, context)
        before = _counters(connection)
        result = execute(sql, params, many, context)
        raw = context['cursor'].cursor
        returned = None if getattr(raw, 'name', None) else (raw.rowcount if raw.description is not None else 0)
        found.append(Statement(sql, returned, _difference(_counters(connection), before)))
        return result

    def watched(method):
        def run(self, sql, *args, **kwargs):
            if threading.get_ident() != mine:
                found.elsewhere.append(str(sql))
            return method(self, sql, *args, **kwargs)
        return run

    # A parallel plan's workers read in processes of their own, whose counters are not this transaction's: the block
    # runs without them (its own setting, given back after), so every row a statement reads is counted here.
    with connection.wrap_database_errors, connection.connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('max_parallel_workers_per_gather'), "
                       "set_config('max_parallel_workers_per_gather', '0', true)")
        (workers, _set), = cursor.fetchall()
    began = _counters(connection)
    try:
        with connection.execute_wrapper(count), \
                mock.patch.object(CursorWrapper, 'execute', watched(CursorWrapper.execute)), \
                mock.patch.object(CursorWrapper, 'executemany', watched(CursorWrapper.executemany)):
            yield found
        found.counted = _difference(_counters(connection), began)
    finally:
        from psycopg.pq import TransactionStatus
        if connection.connection.info.transaction_status != TransactionStatus.INERROR:   # (a failed one ends anyway)
            with connection.wrap_database_errors, connection.connection.cursor() as cursor:
                cursor.execute("SELECT set_config('max_parallel_workers_per_gather', %s, true)", [workers])


def assert_reads_do_not_grow(test, grow, measure, tables, what, more_than=100):
    """That what `measure()` (a block's Reads) reads of each of `tables` does not grow with the history: `grow()` adds
    to the history and returns the rows it added to each table, then measure() runs twice and the second counts (the
    first warms the session: the planner's first looks at indexes fresh rows filled, which no vacuum has seen); again
    after a second grow(). The two counts of each table may differ by at most `more_than` rows either way, where a scan
    of the history adds all that grow() added; and the first must be below what grow() added, or a scan in it could
    hide one in the second behind a small difference (review 2, M2). A difference, so what does not depend on the
    history counts alike on both sides. Writes both counts to stderr."""
    import sys

    found = []
    for _grow in range(2):
        added = grow()
        measure()
        found.append(measure())
    first, second = found
    sys.stderr.write(f'\n[reads] {what}, beside the history and beside it grown: {first.reads()}, {second.reads()}\n')
    for table in tables:
        with test.subTest(what=what, table=table):
            said = (f'{what}: {first.read(table):,} rows of {table}, then {second.read(table):,}\n'
                    f'first: {first.described(table)}\nthen: {second.described(table)}')
            test.assertLessEqual(abs(second.read(table) - first.read(table)), more_than, said)
            test.assertLess(first.read(table), added, said)


def platform_settings_data(**overrides):
    """What the Platform settings form posts for the row as stored, with `overrides`: every field the form has (a new
    setting is taken along without touching the tests that post it), a ticked box as 'on' and an unticked one left out,
    as a browser sends them, and the row's version."""
    from core.forms import PlatformSettingsForm
    from core.models import PlatformSettings
    row = PlatformSettings.get()
    data = {'version': row.version}
    for name, field in PlatformSettingsForm.base_fields.items():
        if name == 'version' or not hasattr(row, name):
            continue
        data[name] = getattr(row, name)
    data.update(overrides)
    for name, value in list(data.items()):
        if isinstance(value, bool):
            if value:
                data[name] = 'on'
            else:
                del data[name]
    return data


def delete_confirmed(client, url, data=None, **extra):
    """Posts a tab's delete as its confirmation page does: with the version the confirmation shows of the record as it
    is now (core.crud.DeleteView refuses a delete without it, and one of a record changed since). When the
    confirmation does not open (a record the person may not reach, a route that is no tab's), the post goes as it is,
    so the refusal the test expects is the view's own. `data` and `extra` are the post's."""
    data = dict(data or {})
    if 'version' not in data:
        page = client.get(url, **extra)
        version = None
        if page.status_code == 200 and page.context is not None:
            try:
                version = page.context['version']
            except KeyError:
                try:
                    version = page.context['props'].get('version')
                except KeyError:
                    version = None
        if version is not None:
            data['version'] = version
    return client.post(url, data, **extra)


def mark_database(text=None):
    """The test database's comment set to `text` (the go-live stack's mark, core.management.stackproof.MARK, unless
    another is given) for the running test's transaction, which a TestCase rolls back: as deploy/ci/stack.sh marks the
    stack's database before its seeder runs."""
    from django.db import connection

    from core.management.stackproof import MARK
    with connection.cursor() as cursor:
        cursor.execute('SELECT current_database()')
        name = cursor.fetchone()[0]
        cursor.execute(f'COMMENT ON DATABASE {connection.ops.quote_name(name)} IS %s', [MARK if text is None else text])


def until(found, seconds, what):
    """found()'s first true value, looked for until `seconds` have passed; else the test fails naming `what` (words, or
    a function that gives them, with what was seen instead). For what another process, thread or the database is to do:
    the wait is for the thing itself, with a ceiling, never a sleep that "should be enough"."""
    import time            # only the waits need it

    end = time.monotonic() + seconds
    while True:
        value = found()
        if value or time.monotonic() >= end:
            break
        time.sleep(0.05)
    if not value:
        raise AssertionError(f'not within {seconds} s: {what() if callable(what) else what}')
    return value


class DialogPages:
    """For the tests of the new look's dialogs (core/dialogs.py), mixed into a TestCase whose signed-in person is
    `self.signed_in`: the classic dialog and the new look's page at an address, in a language, and the check every such
    test makes: the page is drawn by the record-form island, opens no classic dialog in its <main>, and says everything
    the classic dialog says (core.pagesays.unsaid, the clock held); its props kept for the browser tests (`keep`: the
    languages kept as dialog-<key>-<language>, frontend/test/prodrest.pages.ts)."""

    def dialog_pages(self, url, query=None, language='en'):
        from core.language import save_account_language
        save_account_language(self.signed_in, language)
        self.client.cookies['django_language'] = language
        old = self.client.get(url, {**(query or {}), 'ui': 'classic'})
        new = self.client.get(url, {**(query or {}), 'ui': 'next'})
        self.assertEqual((old.status_code, new.status_code), (200, 200), url)
        # the classic page's own links name its look (a `next` back to it): the same address in the other look
        old = old.content.decode().replace('ui%3Dclassic', 'ui%3Dnext').replace('ui=classic', 'ui=next')
        return old, new.content.decode()

    def assert_dialog_says_all(self, key, url, query=None, languages=('en', 'nb', 'tr'), keep=('en', 'nb'), ignore=()):
        """The new look's dialog at `url` in each of `languages`; its props in the first of them returned."""
        from core.island_props import keep as kept, props_of
        from core.pagesays import unsaid
        first = None
        for language in languages:
            with self.subTest(dialog=key, language=language):
                old, new = self.dialog_pages(url, query, language)
                props = props_of(new, 'record-form')
                first = props if first is None else first
                main = new.split('<main', 1)[1].split('</main>', 1)[0]
                self.assertNotIn('data-modal', main)
                self.assertEqual(unsaid(old, props, new_html=new, ignore=ignore), [])
                if language in keep:
                    kept(f'dialog-{key}-{language}', {'island': 'record-form', 'props': props})
        return first


class LookPages:
    """For the tests of a page brought into the new look (COVERAGE.md branch 3: the read pages, the admin lists, the auth
    frame), mixed into a TestCase whose client is signed in (or not, for the auth pages): the classic page and the new
    look's at an address, in a language, and the check every such test makes: the new page is on the new shell
    (`data-ui="next"`), its <main> is drawn by an island or as plates (`island`: the island's name, else plates or the
    empty state), opens no classic dialog, and says everything the classic page says (core.pagesays.unsaid, the clock held;
    `ignore`: what it says another way, named by the caller); what it drew is kept for the browser test
    (frontend/test/prodrest.pages.ts: `keep` the key, `base` the template whose style sheets it is served on, `whole` the
    element of the page kept for a page that is not drawn in the console's <main>)."""

    NEW_BODY = re.compile(r'class="(?:[^"]*\s)?ui-(?:plates|plate|empty)[\s"]')

    def look_pages(self, url, query=None, language='en', status=200):
        from core.language import save_account_language
        user = getattr(self, 'signed_in', None)
        if user is not None:
            save_account_language(user, language)
        self.client.cookies['django_language'] = language
        old = self.client.get(url, {**(query or {}), 'ui': 'classic'})
        new = self.client.get(url, {**(query or {}), 'ui': 'next'})
        self.assertEqual((old.status_code, new.status_code), (status, status), url)
        return old.content.decode(), new.content.decode()

    def assert_page_says_all(self, url, query=None, language='en', island=None, keep=None, ignore=(), status=200,
                             base='app_base.html', whole=None):
        """The new look's page at `url` in `language`; its props (an island's) or its <main> (plates) returned."""
        from core.island_props import keep as kept, props_of
        from core.pagesays import unsaid
        old, new = self.look_pages(url, query, language, status)
        self.assertRegex(new, r'<html[^>]*\sdata-ui="next"', 'the new shell')
        self.assertNotRegex(old, r'<html[^>]*\sdata-ui="next"', 'the classic page stays classic')
        main = new[new.index('<main'):new.index('</main>') + len('</main>')]
        self.assertIsNone(re.search(r'\sdata-modal[\s>=]', main), 'nothing opens the classic dialog')
        if island:
            props = props_of(new, island)
            self.assertEqual(unsaid(old, props, new_html=new, ignore=ignore), [])
            if keep:
                kept(keep, {'island': island, 'props': props})
            return props
        self.assertRegex(main, self.NEW_BODY, 'drawn as plates or the empty state')
        old_main = old[old.index('<main'):old.index('</main>')]
        self.assertNotRegex(old_main, self.NEW_BODY, 'the classic page draws no plate')
        self.assertEqual(unsaid(old, {}, new_html=new, ignore=ignore), [])
        if keep:
            if whole:
                start = new.index(whole)
                kept(keep, {'html': new[start:new.rindex('</body>')], 'base': base})
            else:
                kept(keep, {'html': main, 'base': base})
        return main


def schema_behind_leaves(connection=None):
    """The migrations of every app's leaf plan that the database's recorder does not hold as applied, sorted: empty when
    the schema is where the code stands."""
    from django.db import connection as default
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.recorder import MigrationRecorder
    connection = connection or default
    executor = MigrationExecutor(connection)
    plan = {(migration.app_label, migration.name)
            for migration, _backwards in executor.migration_plan(executor.loader.graph.leaf_nodes(), clean_start=True)}
    return sorted(plan - set(MigrationRecorder(connection).applied_migrations()))


def restore_schema(connection=None):
    """Migrates the database to every app's leaf (an executor of its own, so its graph and the applied set are read now)
    and asserts that nothing of the leaves' plan is left unapplied."""
    from django.db import connection as default
    from django.db.migrations.executor import MigrationExecutor
    connection = connection or default
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())
    behind = schema_behind_leaves(connection)
    if behind:
        raise AssertionError(f'the schema is not at the leaves after the test: {behind} left unapplied')


@contextmanager
def rewriting(*models):
    """Rows the database holds as written (core.operations.WrittenOnce), changed all the same inside the block, for a test
    that arranges a past no page can write: a sample recorded last week, a row as an old version left it. Every other
    trigger and rule stays in force, and the hold is back when the block ends."""
    connection = connections[DEFAULT_DB_ALIAS]
    tables = [model._meta.db_table for model in models]
    with connection.cursor() as cursor:
        cursor.execute("SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE c.relname = "
                       "ANY(%s) AND t.tgname IN ('trg_' || c.relname || '_append_only', 'trg_' || c.relname || '_written_once')",
                       [tables])
        held = cursor.fetchall()
        if {table for table, _trigger in held} != set(tables):
            raise AssertionError(f'not all held by the database: {tables}, only {held}')

        def switch(word):
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')         # an ALTER TABLE is refused while a check waits
            for table, trigger in held:
                cursor.execute(f'ALTER TABLE {connection.ops.quote_name(table)} {word} TRIGGER '
                               f'{connection.ops.quote_name(trigger)}')
            cursor.execute('SET CONSTRAINTS ALL DEFERRED')
        switch('DISABLE')
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            switch('ENABLE')


class MigrationTestCase(TransactionTestCase):
    """THE base of a test that migrates the schema back and forth (core/tests_migration_tests.py names every one). A
    TransactionTestCase commits its DDL, so a test that leaves the schema below the leaves breaks the tests after it in
    the same worker, in whatever order the shards put them: farm/tests/test_migration_withdrawal_acknowledgements.py
    took farm back to 0026 and forward again to farm's leaf alone, which left inventory 0005 (which depends on farm 0063)
    unapplied, and inventory.tests.test_migration_place then found no inventory_items.medicine_id (stack run
    49090560393, shard 5). Whatever the test does, and whatever its own clean-up restores, every app is migrated to its
    leaf before the tables are flushed, and that is asserted (`restore_schema`). The rows the migrations seed come back
    for the tests after it (serialized_rollback)."""
    serialized_rollback = True

    def _fixture_teardown(self):
        try:
            restore_schema()
        finally:
            super()._fixture_teardown()


# The filters that answer for a name that is not there: a template that uses one knows it may be absent.
SAY_OTHERWISE = {'default', 'default_if_none', 'yesno'}


@contextmanager
def absent_names():
    """Yields {a template's expression: how it failed} of every name the templates drawn inside asked for and did not find, which
    Django draws as nothing at all: a report's page had no heading for five days because the property it named was gone. Not
    counted: what follows from a None ("record.feeder.name" of a record without a feeder), a name with a filter that says what
    stands in its place (SAY_OTHERWISE), and what `{% if %}` and `{% for %}` ask of the page, of a dict or of a form, which need
    not hold it (a form shows a person the fields their role opens). What they ask of a record or another object is counted: an
    `{% if object.overdue %}` of an attribute that is gone is never true, and says so to nobody."""
    from django.forms import BaseForm, BaseFormSet
    from django.template.base import FilterExpression, Variable, VariableDoesNotExist
    from django.template.context import BaseContext
    found, last = {}, [None, None, False]
    read_name, read_expression = Variable.resolve, FilterExpression.resolve

    def name(self, context):
        try:
            return read_name(self, context)
        except VariableDoesNotExist as error:
            if error.params[1] not in (None, ''):
                last[:] = (self, f'no {error.params[0]!r} in {type(error.params[1]).__name__}',
                           isinstance(error.params[1], (BaseContext, dict, BaseForm, BaseFormSet)))
            raise

    def expression(self, context, ignore_failures=False):
        last[:] = None, None, False
        value = read_expression(self, context, ignore_failures)
        if last[0] is self.var and last[0] is not None and not (ignore_failures and last[2]) and not any(
                getattr(each, '__name__', '') in SAY_OTHERWISE for each, _arguments in self.filters):
            found.setdefault(str(self.var), last[1])
        last[:] = None, None, False
        return value

    with mock.patch.object(Variable, 'resolve', name), mock.patch.object(FilterExpression, 'resolve', expression):
        yield found
