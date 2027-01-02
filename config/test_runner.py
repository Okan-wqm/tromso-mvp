import contextlib
import os
import pickle
import sys
import threading
import time
import traceback
import unittest
import warnings
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.test import TestCase, TransactionTestCase
from django.test.runner import (DiscoverRunner, ParallelTestSuite, RemoteTestResult, RemoteTestRunner,
                                partition_suite_by_case)
from django.test.utils import override_settings
from django.utils import timezone

from config import test_shards
from core import sealing
from core.logwords import Undecided
from core.testing import midnight_between, run_clock

# Third-party code's own warnings that the strict filters below would otherwise turn into errors: reported (once per
# place) but not failing the run. Each is (category, module regex, message regex, reason). Only a warning raised inside
# the library for its own use belongs here; one our call causes is fixed in our code (README, CI and dependency
# updates). Empty: the whole suite runs without one.
THIRD_PARTY_WARNINGS = []


def strict_warnings():
    """Deprecations become errors: DeprecationWarning and PendingDeprecationWarning, so also every Django
    RemovedInDjango*Warning (RemovedInNextVersionWarning is a DeprecationWarning, RemovedInDjango2028Warning a
    PendingDeprecationWarning), wherever they are raised, so a warning a library attributes to its own frame while our
    call caused it fails too. So does Django's "received a naive datetime" RuntimeWarning: a naive datetime stored with
    time zone support on is read as the default time zone's, a silent shift. So does an entry of the activity log under a
    label nobody has said who writes (core.logwords). The listed third-party ones stay warnings.
    """
    warnings.simplefilter('error', DeprecationWarning)
    warnings.simplefilter('error', PendingDeprecationWarning)
    warnings.filterwarnings('error', r'.*received a naive datetime', RuntimeWarning)
    warnings.simplefilter('error', Undecided)
    for category, module, message, _reason in THIRD_PARTY_WARNINGS:
        warnings.filterwarnings('default', message, category, module)


def _drop_rights_read(sender, instance, action, **kwargs):
    if action.startswith('post_'):
        for cached in ('_perm_cache', '_user_perm_cache', '_group_perm_cache'):
            instance.__dict__.pop(cached, None)


def fresh_rights():
    """A test person's rights are what their roles and rights are now: Django keeps a user object's rights once it has
    read them, so a test that gives a role after a first check (a fixture recorded something, then a test adds a role)
    would go on with the old ones; a page request reads the person again, but a service called with that object does
    not. Since the services ask who may themselves (the data-layering audit, L-6), a role given in a test counts at
    once: the object it was given on forgets what it had read. Connected for every many-to-many change (a worker may
    run this before the apps are loaded, so no model is named here): only a user object holds these caches."""
    from django.db.models.signals import m2m_changed
    m2m_changed.connect(_drop_rights_read, dispatch_uid='fresh-rights')


def nothing_kept():
    """Every test starts with an empty cache. The database is as it was after each test and the cache of a worker was not: the
    attention is kept 15 seconds (alarms.read.snapshot, one copy for everyone who reads the same), so a page could say the
    counts of the test before, and say others once that copy ran out, in the middle of a test that compares two pages
    (CI run 53203356880, farm.tests.test_company_overview). Wraps what calls a test's `setUp`, once a process."""
    from django.core.cache import cache
    original = unittest.TestCase._callSetUp
    if getattr(original, 'nothing_kept', False):
        return

    def call(test):
        cache.clear()
        original(test)
    call.nothing_kept = True
    unittest.TestCase._callSetUp = call


def strict_warnings_in_worker(*args):
    """A parallel worker started by spawn or forkserver gets the filters too (a forked one inherits them), and the run's
    clock when the run was given one (core.testing.run_clock, or midnight_between's midnight inside every test: a forked
    worker inherits the parent's, started once); it reads as the system, as the run does (core.sealing)."""
    strict_warnings()
    sealing.enter_process_system('tests')
    fresh_rights()
    nothing_kept()
    if (os.environ.get('TEST_CLOCK') or os.environ.get('TEST_MIDNIGHT')) \
            and not isinstance(timezone.now, mock.NonCallableMock):
        run_clock()
        midnight_between()


def runs_the_scheduler(connection):
    """Whether the database server runs TimescaleDB's job scheduler, which keeps a connection open to every database
    with the extension (it does unless timescaledb.max_background_workers is 0)."""
    if connection.vendor != 'postgresql':
        return False
    with connection._nodb_cursor() as cursor:
        cursor.execute("SELECT current_setting('timescaledb.max_background_workers', true)")
        value = cursor.fetchone()[0]
    return value not in (None, '0')


class SubtestsKeptResult(RemoteTestResult):
    """A worker's result whose failed subtests always reach the run. A subtest holds its test, and Django pickles a test
    leaving out what cannot be pickled only while the test runs (SimpleTestCase.__getstate__ asks `_outcome`); the
    worker's results are pickled after its tests have ended, so a test that kept something that cannot be (a lambda on
    `self`) made the whole worker's results unsendable and the run ended with MaybeEncodingError instead of the failures
    (the midnight check of CI run 46418507969, experiments.tests.test_amend). Each failed subtest is copied as it is
    checked, while its test still runs: the copy holds what can be sent."""

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            kind, index, _subtest, error = self.events[-1]
            self.events[-1] = (kind, index, pickle.loads(pickle.dumps(subtest)), error)


class SubtestsKeptRunner(RemoteTestRunner):
    resultclass = SubtestsKeptResult


# A class (or a part of one) still running after this many seconds is said where it stands, and again after as many: CI ends a
# job at 45 minutes with nothing in its log of the test that kept it (run 53046318263). The longest takes about 12 minutes.
STALLED_SECONDS = 15 * 60


@contextlib.contextmanager
def said_when_stalled(tests):
    """Says, again and again after STALLED_SECONDS, which test of `tests` the thread stands in and where. A thread of Python, which
    reads the other's frames under the interpreter's lock: faulthandler's own watchdog reads them while they run, and that took the
    worker down with it, after which the run waited for its results for good."""
    over, runs = threading.Event(), threading.get_ident()

    def watch():
        while not over.wait(STALLED_SECONDS):
            frame = sys._current_frames().get(runs)
            where = ''.join(traceback.format_stack(frame)[-25:]) if frame is not None else ''
            print(f'\nStill running after {STALLED_SECONDS} seconds: {type(tests[0]).__qualname__} ({tests[0].__module__})\n{where}',
                  file=sys.__stderr__, flush=True)

    watcher = threading.Thread(target=watch, daemon=True, name='stalled tests')
    watcher.start()
    try:
        yield
    finally:
        over.set()
        watcher.join()


def run_subsuite_timed(args):
    """Django's own run of a subsuite in a worker, timed with its class set-up when the run keeps a record (TEST_RECORD:
    config.test_shards, the timing file CI's shards are planned by). Its tests are taken before the run: a suite lets go
    of each test once it has run (unittest's TestSuite puts None in its place), which named every class NoneType in
    CI run 47512501678. A run that stands still says where (STALLED_SECONDS), and goes on."""
    tests = list(args[2])
    started = time.monotonic()
    with said_when_stalled(tests):
        done = ParallelTestSuite.run_subsuite(args)
    if os.environ.get('TEST_RECORD'):
        test_shards.record_time(os.environ['TEST_RECORD'], tests, time.monotonic() - started,
                                'transaction' if one_by_one(tests[0]) else 'case')
    return done


def one_by_one(test):
    """Whether a test is a TransactionTestCase's (and no TestCase's): handed to the workers alone."""
    return isinstance(test, TransactionTestCase) and not isinstance(test, TestCase)


class TestByTestParallelSuite(ParallelTestSuite):
    """The parallel run hands its workers a class at a time (a TestCase's tests share its class's data). A
    TransactionTestCase's tests share nothing: each starts from the database emptied (and, with serialized_rollback,
    restored) after the one before. So they are handed out one by one, and a class of migration tests of minutes each no
    longer keeps one worker busy long after the others are done. They still come after every TestCase, as Django orders
    them, so no TestCase meets a database one of them has emptied. A class the timing file lists under `parts` (one that
    took longer than config.test_shards.PART_SECONDS, its set-up included: the walks of every route took 1360 s in one
    worker) is handed out in that many runs of its tests, each with its class's set-up: a TestCase's tests share nothing
    but that data, which each test gets afresh anyway."""
    process_setup = strict_warnings_in_worker
    runner_class = SubtestsKeptRunner
    run_subsuite = run_subsuite_timed

    def __init__(self, subsuites, *args, **kwargs):
        super().__init__(self.split(subsuites), *args, **kwargs)

    @staticmethod
    def split(subsuites, parts=None):
        parts = test_shards.load_parts() if parts is None else parts
        handed_out = []
        for subsuite in subsuites:
            tests = list(subsuite)
            if len(tests) > 1 and one_by_one(tests[0]):
                handed_out += [type(subsuite)([test]) for test in tests]
            elif len(tests) > 1 and parts.get(test_shards.class_of(tests[0]), 1) > 1:
                runs = test_shards.parts_of(tests, parts[test_shards.class_of(tests[0])])
                handed_out += [type(subsuite)(run) for run in runs]
            else:
                handed_out.append(subsuite)
        return handed_out


def processes_for(parallel, subsuites):
    """The workers a parallel run of these subsuites (a class each) gets: no more than the runs the split hands out
    (TestByTestParallelSuite.split), never Django's count of the classes (FastPasswordRunner.build_suite)."""
    return min(parallel, len(TestByTestParallelSuite.split(subsuites)))


class FastPasswordRunner(DiscoverRunner):
    """Password hashing is made deliberately slow; tests create many users and do not need that. A test reads as the
    system (core.sealing), and its requests as their person: a test that reads as someone says so (`sealing.as_viewer`)."""
    parallel_test_suite = TestByTestParallelSuite

    def build_suite(self, *args, **kwargs):
        """Django's suite, with its workers counted on the runs the split hands out (TestByTestParallelSuite.split),
        not on the classes: Django takes `min(parallel, classes)` before the split cuts a class in parts, so a shard of
        one module of three classes cut in twelve runs ran on 3 workers of 4, as the timing file was planned on 4
        (REVIEW-1 of core-fixes-6a, CI M5; config.test_shards.workers counts the same). As many test databases are made
        (`parallel`)."""
        parallel, self.parallel = self.parallel, 1          # Django's own count is on classes: made here instead
        try:
            suite = super().build_suite(*args, **kwargs)
        finally:
            self.parallel = parallel
        if self.parallel > 1:
            subsuites = partition_suite_by_case(suite)
            self.parallel = processes = processes_for(self.parallel, subsuites)
            if processes > 1:
                suite = self.parallel_test_suite(subsuites, processes, self.failfast, self.debug_mode, self.buffer)
        return suite

    def test_suite(self, tests):
        """The suite of the tests build_suite found (deduplicated, in Django's order), before it shares them among the
        workers: in one of CI's shards (TEST_SHARD) only that shard's (config.test_shards), and with TEST_RECORD what
        the run holds is written down for CI to add up."""
        tests = kept = list(tests)
        shard = test_shards.from_environ()
        if shard is not None:
            kept, said = test_shards.select(tests, *shard, test_shards.load_times())
            self.log(said)
        if os.environ.get('TEST_RECORD'):
            test_shards.record(os.environ['TEST_RECORD'], kept, tests, shard)
        return unittest.TestSuite(kept)

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        strict_warnings()
        sealing.enter_process_system('tests')
        fresh_rights()
        nothing_kept()
        # TEST_CLOCK: the whole run's clock starts at that moment (core.testing.run_clock; README, Tests).
        self._clock = run_clock()
        # TEST_MIDNIGHT: a midnight inside every test, between its set-up and its body (core.testing.midnight_between).
        self._midnight = midnight_between()
        # The account e-mails' jobs run in the request, not on the worker thread (core.accountmail.background): a
        # TestCase's rows are never committed, so no other thread could read them. core.tests_account_mail_worker runs
        # the worker itself.
        self._fast_hasher = override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
                                              MAIL_IN_BACKGROUND=False)
        self._fast_hasher.enable()

    def teardown_test_environment(self, **kwargs):
        self._fast_hasher.disable()
        sealing.leave_process_system()
        if self._midnight is not None:
            self._midnight()
        if self._clock is not None:
            self._clock.stop()
        super().teardown_test_environment(**kwargs)
        if os.environ.get('TEST_RECORD'):
            print(test_shards.log_times(os.environ['TEST_RECORD']))

    def setup_databases(self, **kwargs):
        # The parallel workers each get a copy of the test database, and PostgreSQL copies a database only while
        # nobody is connected to it: on a server running TimescaleDB's scheduler the copy would fail half-way.
        if self.parallel > 1 and any(runs_the_scheduler(connections[alias]) for alias in connections):
            raise ImproperlyConfigured(
                'manage.py test --parallel needs a database server without TimescaleDB\'s job scheduler '
                '(timescaledb.max_background_workers=0), since it copies the test database for each worker: run '
                'scripts/test.sh, which starts one, or leave out --parallel (README, Tests).')
        return super().setup_databases(**kwargs)
