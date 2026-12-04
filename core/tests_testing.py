"""The tests' clock (core/testing.py): FrozenClock holds `timezone.now()` at the class's NOW while its data is made and
in each of its tests, and gives the real clock back afterwards, also when the class's set-up fails. And `reads`: what
each statement of a block read and handed back, counted by the database."""
import threading
import unittest
from datetime import datetime, timedelta, timezone as utc

from django.contrib.auth.models import Group
from django.db import IntegrityError, connection, connections, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.testing import FrozenClock, Unmeasured, assert_reads_do_not_grow, reads

THEN = datetime(2026, 10, 17, tzinfo=utc.utc)
GIVEN = timezone.now            # the clock as the run gave it, the same function object a test must leave behind


def run(case):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    return result


class FrozenClockTests(SimpleTestCase):
    def test_the_clock_stands_at_now_for_the_class_data_and_each_test_and_runs_again_afterwards(self):
        seen = {}

        class Held(FrozenClock, unittest.TestCase):
            NOW = THEN

            @classmethod
            def setUpClass(cls):
                super().setUpClass()
                seen['class data'] = timezone.now()

            def test_one(self):
                seen['test'] = (timezone.now(), timezone.localdate(timezone=utc.utc))

            def test_two(self):
                seen['later test'] = timezone.now()

        result = run(Held)
        self.assertEqual((result.testsRun, result.errors, result.failures), (2, [], []))
        self.assertEqual(seen, {'class data': THEN, 'test': (THEN, THEN.date()), 'later test': THEN})
        self.assertIs(timezone.now, GIVEN)                                 # the clock given back

    def test_a_started_clock_starts_at_now_runs_on_and_is_given_back(self):
        import time

        from core.testing import StartedClock
        seen = []

        class Running(StartedClock, unittest.TestCase):
            NOW = THEN

            def test_one(self):
                seen.append(timezone.now())
                time.sleep(0.02)
                seen.append(timezone.now())

        result = run(Running)
        self.assertEqual((result.testsRun, result.errors, result.failures), (1, [], []))
        first, second = seen
        self.assertLessEqual(THEN, first)
        self.assertLess(first, second)                                   # two records are told apart by their time
        self.assertLess(second - THEN, timedelta(seconds=30))            # and the day is still NOW's
        self.assertIs(timezone.now, GIVEN)                                 # the clock given back

    def test_a_failing_set_up_gives_the_real_clock_back(self):
        class Broken(FrozenClock, unittest.TestCase):
            NOW = THEN

            @classmethod
            def setUpClass(cls):
                super().setUpClass()
                raise RuntimeError('the class data could not be made')

            def test_one(self):
                raise AssertionError('never run')

        result = run(Broken)
        self.assertEqual((result.testsRun, len(result.errors)), (0, 1))
        self.assertIs(timezone.now, GIVEN)                                 # the clock given back

    def test_a_class_without_an_aware_now_is_refused(self):
        for moment in (None, datetime(2026, 10, 17)):
            class Unset(FrozenClock, unittest.TestCase):
                NOW = moment

                def test_one(self):
                    raise AssertionError('never run')

            with self.subTest(moment=moment):
                result = run(Unset)
                self.assertEqual((result.testsRun, len(result.errors)), (0, 1))
                self.assertIn('an aware datetime', result.errors[0][1])


class BadHoursTests(SimpleTestCase):
    """core.testing.at_bad_hours: a test class run again with the clock held at each moment when the server's day (UTC)
    is not the company's (core/tests_day_boundary.py)."""

    def test_every_bad_hour_but_the_one_just_before_midnight_is_another_day_in_oslo_than_on_the_server(self):
        from zoneinfo import ZoneInfo

        from core.testing import BAD_HOURS
        oslo = ZoneInfo('Europe/Oslo')
        ahead = {name: (moment.astimezone(oslo).date() - moment.date()).days for name, moment in BAD_HOURS.items()}
        self.assertEqual(ahead, {'WinterNight': 1, 'SummerNight': 1, 'JustBeforeOslosMidnight': 0,
                                 'JustAfterOslosMidnight': 1, 'NewYearsEve': 1})
        self.assertEqual(BAD_HOURS['NewYearsEve'].astimezone(oslo).year, BAD_HOURS['NewYearsEve'].year + 1)

    def test_a_class_is_made_for_each_moment_with_its_clock_held_there(self):
        from core.testing import at_bad_hours
        seen = {}

        class Counted(unittest.TestCase):
            def test_one(self):
                seen[type(self).__name__] = timezone.now()

        later = THEN + timedelta(days=1)
        module = {'__name__': 'somewhere.tests'}
        at_bad_hours(module, Counted, moments={'Then': THEN, 'Later': later})
        self.assertEqual(sorted(name for name in module if name != '__name__'), ['CountedAtLater', 'CountedAtThen'])
        for made in (module['CountedAtThen'], module['CountedAtLater']):
            self.assertEqual((made.__module__, issubclass(made, Counted), issubclass(made, FrozenClock)),
                             ('somewhere.tests', True, True))
            result = run(made)
            self.assertEqual((result.testsRun, result.errors, result.failures), (1, [], []))
        self.assertEqual(seen, {'CountedAtThen': THEN, 'CountedAtLater': later})       # the original was not run here


class RunClockTests(SimpleTestCase):
    """core.testing.run_clock: a whole run's clock started at a moment (TEST_CLOCK) and running on from there."""

    def test_without_a_moment_there_is_no_clock_and_a_moment_without_its_offset_is_refused(self):
        from unittest import mock

        from core.testing import run_clock
        with mock.patch.dict('os.environ', {'TEST_CLOCK': ''}):
            self.assertIsNone(run_clock())
        with self.assertRaisesMessage(ValueError, 'give its offset'):
            run_clock('2026-11-10T23:30:00')
        self.assertIs(timezone.now, GIVEN)                                 # the clock given back

    def test_the_clock_starts_at_the_moment_runs_on_and_is_given_back(self):
        import time
        from unittest import mock

        from core.testing import run_clock
        real = timezone.now
        with mock.patch.dict('os.environ', {'TEST_CLOCK': '2026-11-10T23:30:00+00:00'}):
            clock = run_clock()
        try:
            first = timezone.now()
            time.sleep(0.02)
            second = timezone.now()
        finally:
            clock.stop()
        start = datetime(2026, 11, 10, 23, 30, tzinfo=utc.utc)
        self.assertLessEqual(start, first)
        self.assertLess(first, second)                                   # it runs on: time passes in a run
        self.assertLess(second - start, timedelta(seconds=30))
        self.assertIs(timezone.now, real)


class ReadsTests(TestCase):
    """core.testing.reads: what a block read of each table and what each statement handed back, counted by PostgreSQL;
    nothing left out on its connection, and what it cannot see (another thread's statements, a server-side cursor's
    rows) refused, never a silent zero."""

    @classmethod
    def setUpTestData(cls):
        Group.objects.bulk_create(Group(name=f'reads {number:04d}') for number in range(2000))
        with connection.cursor() as cursor:
            cursor.execute('ANALYZE auth_group')
        cls.total = Group.objects.count()

    def test_a_lookup_by_key_reads_its_entry_and_a_filter_without_an_index_reads_the_table(self):
        keys = list(Group.objects.filter(name__startswith='reads').values_list('pk', flat=True)[:3])
        with reads() as by_key:
            list(Group.objects.filter(pk__in=keys))
        with reads() as by_text:
            list(Group.objects.filter(name__endswith='7'))
        self.assertEqual(by_key.read('auth_group'), 3, by_key.reads())                  # exactly: no rounding
        self.assertEqual(by_text.read('auth_group'), self.total, by_text.reads())
        self.assertEqual(by_text.most_returned('auth_group'), Group.objects.filter(name__endswith='7').count())
        self.assertEqual(by_text.most_returned('auth_permission'), 0)
        self.assertRegex(by_text.described('auth_group'), rf'^{self.total:,} rows: SELECT .*"auth_group"')

    def test_every_statement_of_the_connection_is_counted_however_it_is_written(self):
        with reads() as union:                                          # Django writes "(SELECT ...) UNION (SELECT ...)"
            list(Group.objects.filter(name__endswith='1').union(Group.objects.filter(name__endswith='2')))
        with reads() as many, connection.cursor() as cursor:
            cursor.executemany('SELECT count(*) FROM auth_group WHERE name LIKE %s', [['%3'], ['%4']])
        with reads() as numbered, connection.cursor() as cursor:
            cursor.execute("SELECT count(*), nextval('auth_group_id_seq') FROM auth_group WHERE name LIKE '%%5'")
        self.assertEqual(union.read('auth_group'), 2 * self.total, union.reads())
        self.assertEqual(many.read('auth_group'), 2 * self.total, many.reads())
        self.assertEqual(numbered.read('auth_group'), self.total, numbered.reads())

    def test_a_write_is_done_once_and_a_failing_one_fails_as_it_would(self):
        with reads() as found:
            Group.objects.create(name='once')
        self.assertEqual(Group.objects.filter(name='once').count(), 1)
        self.assertEqual([statement.returned for statement in found], [1])          # (its id, RETURNING)
        with reads(), self.assertRaises(IntegrityError), transaction.atomic():
            Group.objects.create(name='once')
        self.assertEqual(Group.objects.filter(name='once').count(), 1)

    def test_what_it_cannot_see_is_refused_never_a_silent_zero(self):
        def elsewhere():
            try:
                list(Group.objects.filter(name__endswith='9'))       # another thread: its own connection
            finally:
                connections.close_all()
        with reads() as found:
            thread = threading.Thread(target=elsewhere)
            thread.start()
            thread.join(60)
        with self.assertRaisesMessage(Unmeasured, 'another thread'):
            found.read('auth_group')
        with self.assertRaisesMessage(Unmeasured, 'another thread'):
            found.most_returned('auth_group')
        self.assertEqual(found.read('auth_permission'), 0)              # a table none of them names: answered
        with transaction.atomic(), reads() as fetched:
            for _group in Group.objects.filter(name__endswith='8').iterator(chunk_size=10):   # a server-side cursor
                pass
        with self.assertRaisesMessage(Unmeasured, 'server-side cursor'):
            fetched.most_returned('auth_group')
        self.assertEqual(fetched.read('auth_group'), self.total)         # its rows are counted all the same

    def test_parallel_workers_are_off_in_the_block_and_given_back(self):
        """A parallel plan's workers read in processes whose counters are not the transaction's: none in the block."""
        def workers():
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_setting('max_parallel_workers_per_gather')")
                return cursor.fetchone()[0]
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('max_parallel_workers_per_gather', '3', true)")
        with reads():
            self.assertEqual(workers(), '0')
        self.assertEqual(workers(), '3')

    def test_a_read_that_grows_with_the_history_or_shrinks_from_a_first_scan_is_refused(self):
        import contextlib
        added, looks = [], []

        class Recorder:                       # the assertions as a test makes them, recorded
            def __init__(self):
                self.failed = []

            def subTest(self, **kwargs):
                return contextlib.nullcontext()

            def assertLessEqual(self, first, second, msg=None):
                if first > second:
                    self.failed.append(msg)

            def assertLess(self, first, second, msg=None):
                if first >= second:
                    self.failed.append(msg)

        def grow():
            Group.objects.bulk_create(Group(name=f'grown {len(added)} {number}') for number in range(1000))
            added.append(1000)
            return 1000

        def measured(rows):
            def measure():
                looks.append(1)
                with reads() as found:
                    list(rows())
                return found
            return measure
        key = Group.objects.order_by('pk').values_list('pk', flat=True)[0]
        by_key, by_text, shrinking = Recorder(), Recorder(), Recorder()
        assert_reads_do_not_grow(by_key, grow, measured(lambda: Group.objects.filter(pk=key)), ['auth_group'], 'key')
        assert_reads_do_not_grow(by_text, grow, measured(lambda: Group.objects.filter(name__endswith='x')),
                                 ['auth_group'], 'text')
        looks.clear()                         # a scan in the first counted look only (the second of four)
        assert_reads_do_not_grow(shrinking, grow, measured(lambda: Group.objects.filter(
            name__endswith='x') if len(looks) == 2 else Group.objects.filter(pk=key)), ['auth_group'], 'shrinking')
        self.assertEqual(by_key.failed, [])
        self.assertEqual(len(by_text.failed), 2)               # it grew, and its first count is a scan already
        self.assertIn('rows of auth_group, then', by_text.failed[0])
        self.assertEqual(len(shrinking.failed), 2)             # it fell by a scan, and the first count is one


class OneMomentTests(SimpleTestCase):
    def test_the_clock_stands_for_the_block_and_is_given_back(self):
        import time

        from core.testing import held, one_moment
        self.assertFalse(held())
        with one_moment() as moment:
            first = timezone.now()
            time.sleep(0.002)
            self.assertEqual((first, timezone.now()), (moment, moment))
            self.assertTrue(held())
        self.assertIs(timezone.now, GIVEN)
        self.assertFalse(held())


class HeldByAFrozenClockTests(FrozenClock, SimpleTestCase):
    NOW = datetime(2026, 11, 28, 7, 58, tzinfo=utc.utc)

    def test_a_frozen_clock_holds_the_moment(self):
        from core.testing import held
        self.assertTrue(held())


class MidnightTests(SimpleTestCase):
    """TEST_MIDNIGHT (core.testing.midnight_between): a midnight between every test's set-up and its body."""

    def test_the_clock_crawls_before_the_midnight_and_runs_after_it_and_back(self):
        from zoneinfo import ZoneInfo

        from core.testing import MidnightClock
        real = [datetime(2026, 11, 30, 21, 15, tzinfo=utc.utc)]
        clock = MidnightClock(ZoneInfo('Europe/Oslo'), real=lambda: real[0])
        self.assertEqual(clock.midnight, datetime(2026, 12, 1, tzinfo=ZoneInfo('Europe/Oslo')))
        first = clock.now()
        real[0] += timedelta(seconds=30)                        # half a minute of set-up: 30 ms on the clock
        second = clock.now()
        self.assertEqual((clock.midnight - first, second - first), (timedelta(seconds=60), timedelta(milliseconds=30)))
        clock.body()
        real[0] += timedelta(seconds=2)
        self.assertEqual(clock.now(), clock.midnight + timedelta(seconds=3))
        self.assertIs(clock.now().tzinfo, utc.utc)                  # in UTC, as Django's own clock gives it
        clock.outside()
        self.assertEqual(clock.now(), second)                   # back before it, where it had crawled to
        self.assertEqual((second.astimezone(ZoneInfo('Europe/Oslo')).date(),
                          (clock.midnight + timedelta(seconds=1)).astimezone(ZoneInfo('Europe/Oslo')).date()),
                         (datetime(2026, 11, 30).date(), datetime(2026, 12, 1).date()))

    def test_every_test_sees_its_set_up_on_one_day_and_its_body_on_the_next_unless_it_holds_a_clock(self):
        from unittest import mock

        from core import testing
        seen = {}

        class Plain(unittest.TestCase):
            def setUp(self):
                seen['set-up'] = timezone.localdate(timezone=utc.utc)

            def test_one(self):
                seen['body'] = timezone.localdate(timezone=utc.utc)

        class Held(FrozenClock, unittest.TestCase):
            NOW = THEN

            def setUp(self):
                seen['held set-up'] = timezone.now()

            def test_one(self):
                seen['held body'] = timezone.now()

        class Left(unittest.TestCase):
            def test_one(self):
                seen['left'] = True

        left = f'{Left.__module__}.{Left.__qualname__}'
        with mock.patch.dict('os.environ', {'TEST_CLOCK': ''}), \
                mock.patch.dict(testing.MIDNIGHT_EXEMPT, {left: 'a test of the exemption'}):
            stop = testing.midnight_between('utc', again=True)
            try:
                results = [run(Plain), run(Held), run(Left)]
            finally:
                stop()
        self.assertEqual([(result.errors, result.failures) for result in results], [([], [])] * 3)
        self.assertEqual(seen['body'] - seen['set-up'], timedelta(days=1))
        self.assertEqual((seen['held set-up'], seen['held body']), (THEN, THEN))
        self.assertEqual(([reason for _test, reason in results[2].skipped], 'left' in seen),
                         (['TEST_MIDNIGHT: a test of the exemption'], False))
        self.assertIs(unittest.TestCase._callTestMethod, ORIGINAL_CALL)

    def test_a_midnight_is_one_of_the_two_and_not_beside_a_run_clock(self):
        from unittest import mock

        from core.testing import midnight_between
        self.assertIsNone(midnight_between(''))
        with self.assertRaises(ValueError):
            midnight_between('tokyo')
        with mock.patch.dict('os.environ', {'TEST_CLOCK': '2026-11-10T23:30:00+00:00'}), self.assertRaises(ValueError):
            midnight_between('utc')

    def test_the_tests_left_out_are_named_exactly_with_why_and_only_fewer(self):
        import importlib

        from core.testing import MIDNIGHT_EXEMPT, MIDNIGHT_EXEMPT_MOST
        self.assertLessEqual(len(MIDNIGHT_EXEMPT), MIDNIGHT_EXEMPT_MOST)
        for name, reason in MIDNIGHT_EXEMPT.items():
            with self.subTest(name=name):
                self.assertTrue(reason.strip())
                parts = name.split('.')
                for cut in range(len(parts) - 1, 0, -1):         # the module, then the class and the test in it
                    try:
                        found = importlib.import_module('.'.join(parts[:cut]))
                    except ImportError:
                        continue
                    for part in parts[cut:]:
                        found = getattr(found, part)            # an AttributeError: the name is not a test any more
                    break
                else:
                    self.fail(f'{name} is no module')


ORIGINAL_CALL = unittest.TestCase._callTestMethod


class NoMidnightInsideTests(SimpleTestCase):
    """core.testing.NoMidnightInside: a class's clock is the run's, moved past a midnight that comes within an hour."""

    def test_a_class_starts_past_a_midnight_that_is_near_and_on_the_run_clock_otherwise(self):
        from core.testing import NoMidnightInside
        clear = NoMidnightInside.clear_of_midnight
        noon = datetime(2026, 11, 30, 12, 0, tzinfo=utc.utc)
        self.assertEqual(clear(noon), noon)
        # 22:30 UTC in winter: Oslo's midnight in half an hour; from just after it, UTC's within the hour: past both
        self.assertEqual(clear(datetime(2026, 11, 30, 22, 30, tzinfo=utc.utc)),
                         datetime(2026, 12, 1, 0, 0, 1, tzinfo=utc.utc))
        # a third zone's (REVIEW-1 T1-4): Los Angeles' midnight is 08:00 UTC in winter, in the nightly's hours
        self.assertEqual(clear(datetime(2026, 11, 30, 7, 30, tzinfo=utc.utc)),
                         datetime(2026, 11, 30, 8, 0, 1, tzinfo=utc.utc))
        self.assertEqual(clear(datetime(2026, 11, 30, 23, 40, tzinfo=utc.utc)),
                         datetime(2026, 12, 1, 0, 0, 1, tzinfo=utc.utc))
        self.assertEqual(clear(datetime(2026, 11, 30, 21, 59, tzinfo=utc.utc)),
                         datetime(2026, 11, 30, 21, 59, tzinfo=utc.utc))

    def test_its_classes_see_one_day_under_the_midnight_check_and_a_held_one_keeps_its_own(self):
        from unittest import mock

        from core import testing
        seen = {}

        class Own(testing.NoMidnightInside, unittest.TestCase):
            def setUp(self):
                seen['set-up'] = timezone.localdate(timezone=utc.utc)

            def test_one(self):
                seen['body'] = timezone.localdate(timezone=utc.utc)

        class Held(FrozenClock, Own):
            NOW = THEN

            def test_one(self):
                seen['held'] = timezone.now()

        with mock.patch.dict('os.environ', {'TEST_CLOCK': ''}):
            stop = testing.midnight_between('utc', again=True)
            try:
                results = [run(Held), run(Own)]                   # Own last: its set-up is the one kept
            finally:
                stop()
        self.assertEqual([(result.errors, result.failures) for result in results], [([], [])] * 2)
        self.assertEqual(seen['set-up'], seen['body'])
        self.assertEqual(seen['held'], THEN)

    def test_every_zone_a_test_names_is_one_whose_midnight_it_keeps_clear_of(self):
        """A test that puts a site on a zone of its own makes that zone's midnight one a class can straddle: TEST_ZONES
        names every zone a test module names (UTC's and the company's are always cleared)."""
        import ast
        import re

        from django.conf import settings
        from zoneinfo import ZoneInfo, available_timezones

        from core.testing import TEST_ZONES
        from core.tests_company_clock import modules
        zones = available_timezones()
        named = {node.value for _relative, tree in modules(tests=True) for node in ast.walk(tree)
                 if isinstance(node, ast.Constant) and isinstance(node.value, str)
                 and re.fullmatch(r'[A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+', node.value) and node.value in zones}
        self.assertEqual(sorted(named - set(TEST_ZONES) - {settings.COMPANY_TIME_ZONE}), [])
        self.assertTrue(all(ZoneInfo(name) for name in TEST_ZONES))
