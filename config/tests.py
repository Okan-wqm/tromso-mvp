import contextlib
import io
import json
import random
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.utils.deprecation import RemovedAfterNextVersionWarning, RemovedInNextVersionWarning

from config import test_runner, test_shards

NAIVE = ('DateTimeField AttendanceRecord.clock_in received a naive datetime (2026-03-02 06:00:00) while time zone '
         'support is active.')


class NothingKeptTests(SimpleTestCase):
    """What a test put in the cache is gone before the next one's set-up (config.test_runner.nothing_kept): whichever of the
    two runs second would find the first one's."""

    def setUp(self):
        self.found = cache.get('nothing-kept')
        cache.set('nothing-kept', self.id())

    def test_one_finds_nothing(self):
        self.assertIsNone(self.found)

    def test_nor_does_the_other(self):
        self.assertIsNone(self.found)


class StrictWarningsTests(SimpleTestCase):
    """Deprecations and naive datetimes fail the tests (config.test_runner.strict_warnings; README, CI and dependency
    updates)."""

    def test_the_running_suite_turns_a_deprecation_into_an_error(self):
        # the runner's filters, in whichever worker runs this test
        with self.assertRaises(DeprecationWarning):
            warnings.warn('old', DeprecationWarning)
        with self.assertRaises(RuntimeWarning):
            warnings.warn(NAIVE, RuntimeWarning)

    def test_deprecations_of_every_kind_are_errors_wherever_they_are_raised(self):
        with warnings.catch_warnings():
            warnings.resetwarnings()
            test_runner.strict_warnings()
            for category in (DeprecationWarning, PendingDeprecationWarning, RemovedInNextVersionWarning,
                             RemovedAfterNextVersionWarning):
                for module in ('farm.models', 'django.db.models.query', 'pypdf._reader'):
                    with self.subTest(category=category.__name__, module=module), self.assertRaises(category):
                        warnings.warn_explicit('old', category, 'x.py', 1, module=module)

    def test_a_naive_datetime_is_an_error_and_another_runtime_warning_is_not(self):
        with warnings.catch_warnings(record=True) as shown:
            warnings.resetwarnings()
            test_runner.strict_warnings()
            with self.assertRaises(RuntimeWarning):
                warnings.warn_explicit(NAIVE, RuntimeWarning, 'fields.py', 1, module='django.db.models.fields')
            warnings.warn_explicit('overflow', RuntimeWarning, 'x.py', 1, module='farm.water.chemistry')
        self.assertEqual([str(w.message) for w in shown], ['overflow'])

    def test_a_listed_third_party_warning_is_reported_not_raised(self):
        listed = [(DeprecationWarning, r'somelib\.', r'old api', 'its own use, fixed in the next release')]
        with mock.patch.object(test_runner, 'THIRD_PARTY_WARNINGS', listed), \
                warnings.catch_warnings(record=True) as shown:
            warnings.resetwarnings()
            test_runner.strict_warnings()
            warnings.warn_explicit('old api is going', DeprecationWarning, 'lib.py', 1, module='somelib.core')
            with self.assertRaises(DeprecationWarning):            # the same text from our code still fails
                warnings.warn_explicit('old api is going', DeprecationWarning, 'x.py', 1, module='farm.views')
        self.assertEqual([str(w.message) for w in shown], ['old api is going'])

    def test_every_listed_third_party_warning_names_a_library_and_a_reason(self):
        ours = ('config', 'core', 'farm', 'hr', 'sensors', 'monitoring', 'reports', 'tasks', 'inventory',
                'experiments', 'knowledge', 'messaging')
        for category, module, message, reason in test_runner.THIRD_PARTY_WARNINGS:
            with self.subTest(module=module):
                self.assertTrue(issubclass(category, Warning))
                self.assertTrue(module and not module.lstrip('^').startswith(ours), 'a library, never our code')
                self.assertTrue(reason.strip())

    def test_a_spawned_worker_installs_them_too(self):
        self.assertIs(test_runner.TestByTestParallelSuite.process_setup, test_runner.strict_warnings_in_worker)
        with warnings.catch_warnings():
            warnings.resetwarnings()
            test_runner.strict_warnings_in_worker()
            with self.assertRaises(PendingDeprecationWarning):
                warnings.warn('old', PendingDeprecationWarning)


class TestRunnerImageNameTests(SimpleTestCase):
    """The test runner's image has one name, scripts/testrunner/image.sh's (a tag hashed from what it is built from):
    scripts/test.sh, CI and every script of sensors-ingest/ that migrates a database ask that script. A script that
    wrote a name of its own (`balik-testrunner:latest`, built by nothing) failed at its migrate step."""

    def test_no_script_or_workflow_names_the_image_itself(self):
        from pathlib import Path

        from django.conf import settings
        root = Path(settings.BASE_DIR)
        named = []
        for pattern in ('scripts/**/*.sh', 'sensors-ingest/**/*.sh', 'chemcore/scripts/*.sh', '.github/**/*.yml',
                        'docker-compose.yml'):
            for path in root.glob(pattern):
                relative = path.relative_to(root).as_posix()
                if relative != 'scripts/testrunner/image.sh' and 'node_modules' not in relative \
                        and '/target/' not in relative and 'balik-testrunner' in path.read_text(encoding='utf-8'):
                    named.append(relative)
        self.assertEqual(named, [])
        self.assertIn('tag=balik-testrunner-chemcore:req-$hash',
                      (root / 'scripts' / 'testrunner' / 'image.sh').read_text(encoding='utf-8'))


class Samples:
    """Test cases run by the tests below, not by the suite (the loader collects a module's own TestCases only)."""

    class KeepsALambda(SimpleTestCase):
        def setUp(self):
            self.version = lambda: 1                          # something on the test that cannot be pickled

        def test_a_subtest_fails(self):
            with self.subTest(case='one'):
                self.fail('the failure the run must see')


class WorkerResultTests(SimpleTestCase):
    """A worker's failed subtests reach the run whatever the test kept (config.test_runner.SubtestsKeptResult)."""

    def results(self, kind):
        import pickle
        import unittest

        from django.test.runner import RemoteTestResult
        result = getattr(test_runner, kind, RemoteTestResult)()
        unittest.defaultTestLoader.loadTestsFromTestCase(Samples.KeepsALambda).run(result)
        return result, pickle

    def test_a_failed_subtest_of_a_test_that_kept_a_lambda_is_sent(self):
        result, pickle = self.results('SubtestsKeptResult')
        events = pickle.loads(pickle.dumps(result.events))          # what the worker sends the run
        [failed] = [event for event in events if event[0] == 'addSubTest']
        self.assertIn('the failure the run must see', str(failed[3][1]))
        self.assertIn("case='one'", str(failed[2]))
        self.assertIs(test_runner.TestByTestParallelSuite.runner_class, test_runner.SubtestsKeptRunner)

    def test_djangos_own_result_could_not_send_it(self):
        result, pickle = self.results('DjangosOwn')
        with self.assertRaises((AttributeError, pickle.PicklingError)):
            pickle.dumps(result.events)


class ShardTests(SimpleTestCase):
    """CI's shards add up to the whole suite: each test module in exactly one shard, a new one in some shard, the same
    plan whatever the order the modules are found in, and the records read back (config.test_shards; README, CI and
    dependency updates)."""

    def setUp(self):
        self.times = test_shards.load_times()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    @staticmethod
    def cases_in(modules):
        """Two tests of one class in each module (a class defined there, as the loader finds it)."""
        tests = []
        for module in modules:
            case = type('Case', (unittest.TestCase,), {'__module__': module, 'test_a': lambda self: None,
                                                        'test_b': lambda self: None})
            tests += [case('test_a'), case('test_b')]
        return tests

    def test_every_module_lands_in_exactly_one_shard_whatever_their_number(self):
        modules = sorted(self.times) + ['x.tests.test_not_timed_yet', 'y.tests']
        heaviest = max(test_shards.shard_seconds(cost) for cost in self.times.values())
        for of in range(1, 17):
            with self.subTest(of=of):
                shards, seconds = test_shards.plan(modules, self.times, of)
                self.assertEqual((len(shards), len(seconds)), (of, of))
                self.assertEqual(sorted(module for shard in shards for module in shard), modules, 'each module once')
                self.assertGreaterEqual(max(seconds), heaviest, 'no shard reads shorter than a module it holds')

    def test_a_long_transaction_test_gets_a_shard_where_it_starts_early(self):
        # CI run 47520067726: balanced by seconds alone, a 946 s TransactionTestCase test waited behind its shard's
        # TestCases (Django runs them first) and its shard took 28 minutes against the others' 15
        cost = test_shards.Cost
        costs = {'a.tests': cost(1000.0, 0.0, 50.0, 0.0), 'b.tests': cost(600.0, 0.0, 50.0, 0.0),
                 'c.tests': cost(600.0, 0.0, 50.0, 0.0), 'slow.tests': cost(10.0, 900.0, 10.0, 900.0)}
        shards, seconds = test_shards.plan(costs, costs, 2)
        self.assertEqual(shards, [['a.tests', 'b.tests', 'c.tests'], ['slow.tests']])
        self.assertEqual(seconds, [550.0, 902.5])
        self.assertEqual(test_shards.shard_seconds(cost(610.0, 900.0, 50.0, 900.0)), 1052.5, 'behind 610 s of TestCases')

    def test_a_module_the_timing_file_does_not_know_still_lands_in_a_shard(self):
        shards, _load = test_shards.plan([*self.times, 'farm.tests.test_brand_new'], self.times, 8)
        self.assertEqual(sum(shard.count('farm.tests.test_brand_new') for shard in shards), 1)

    def test_a_run_with_labels_takes_the_shards_its_modules_need(self):
        """REVIEW-1 L8: a run with labels was one shard under the 45-minute limit, and the label `farm` (half the suite)
        was cancelled at it twice (CI runs 48847520312, 48847642443). Its modules are now planned as the whole suite's
        are, in as few shards as keep the longest within LABELS_SECONDS by the timing file, never more than SHARDS nor
        than its modules."""
        cost = test_shards.Cost
        costs = {'farm.tests.test_a': cost(2400.0, 0.0, 600.0, 0.0), 'farm.tests.test_b': cost(2400.0, 0.0, 600.0, 0.0),
                 'farm.tests.test_c': cost(40.0, 0.0, 40.0, 0.0), 'core.tests_x': cost(100.0, 0.0, 100.0, 0.0),
                 'alarms.tests.test_slow': cost(10.0, 950.0, 10.0, 950.0)}
        named = test_shards.named
        self.assertEqual(named(['farm'], costs), {'farm.tests.test_a', 'farm.tests.test_b', 'farm.tests.test_c'})
        self.assertEqual(named(['farm.tests.test_a.Case.test_one', 'core.tests_x', 'farm.tests'], costs),
                         {'farm.tests.test_a', 'farm.tests.test_b', 'farm.tests.test_c', 'core.tests_x'})
        self.assertEqual(named(['fa', 'farm.tests.test_brand_new'], costs), {'fa', 'farm.tests.test_brand_new'})
        shards = test_shards.labelled_shards
        self.assertEqual(shards(['core.tests_x'], costs, 7), 1)
        self.assertEqual(shards(['farm'], costs, 7), 2)                          # 1,210 s in one, 610 s in two
        self.assertEqual(shards(['farm'], costs, 1), 1)
        # one module longer than LABELS_SECONDS is never split: a shard of its own is as short as the run can be
        self.assertEqual(shards(['alarms.tests.test_slow'], costs, 7), 1)
        self.assertEqual(shards(['farm', 'core', 'alarms'], costs, 7), 3)       # the slow one alone, 952.5 s
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(test_shards.main(['shards', '7', 'config.tests']), 0)
        self.assertEqual(out.getvalue().splitlines(), ['1'])

    def test_the_plan_depends_on_the_modules_not_their_order(self):
        modules = list(self.times)
        first = test_shards.plan(modules, self.times, 8)
        random.Random(7).shuffle(modules)
        self.assertEqual(test_shards.plan(modules, self.times, 8), first)

    def test_the_shards_of_a_suite_add_up_to_it_each_in_its_order(self):
        tests = self.cases_in(['a.tests', 'b.tests.test_x', 'c.tests.test_y', 'd.tests', 'e.tests'])
        for of in (1, 2, 3, 8):
            with self.subTest(of=of):
                costs = {'a.tests': test_shards.Cost(50.0, 0.0, 50.0, 0.0)}
                kept = [test_shards.select(tests, index, of, costs)[0] for index in range(1, of + 1)]
                self.assertCountEqual([test for shard in kept for test in shard], tests)
                where = {}
                for index, shard in enumerate(kept):
                    self.assertEqual(shard, [test for test in tests if test in shard], "in the suite's order")
                    for test in shard:
                        where.setdefault(test_shards.module_of(test), set()).add(index)
                self.assertEqual({module: len(shards) for module, shards in where.items()},
                                 dict.fromkeys(where, 1), 'a module wholly in one shard')

    def test_test_shard_is_an_index_and_a_count(self):
        self.assertEqual(test_shards.parse('3/8'), (3, 8))
        self.assertIsNone(test_shards.from_environ({}))
        for wrong in ('0/8', '9/8', '3', 'a/b', '3/8/1'):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                test_shards.parse(wrong)

    def test_the_runner_keeps_its_shard_and_writes_it_down(self):
        labels = ['config.tests', 'core.test_datamap']
        with mock.patch.dict('os.environ', {'TEST_SHARD': '', 'TEST_RECORD': ''}):
            whole = [test.id() for test in test_runner.FastPasswordRunner(verbosity=0).build_suite(labels)]
        ran = []
        for index in (1, 2):
            record = self.tmp / str(index)
            with mock.patch.dict('os.environ', {'TEST_SHARD': f'{index}/2', 'TEST_RECORD': str(record)}):
                tests = list(test_runner.FastPasswordRunner(verbosity=0).build_suite(labels))
            self.assertEqual(len({test_shards.module_of(test) for test in tests}), 1, 'one module each')
            ids = [test.id() for test in tests]
            self.assertEqual((record / 'ids.txt').read_text(encoding='utf-8').split(), ids)
            suite = json.loads((record / 'suite.json').read_text(encoding='utf-8'))
            self.assertEqual((suite['shard'], suite['kept'], suite['tests']), (f'{index}/2', len(ids), len(whole)))
            self.assertEqual(suite['digest'], test_shards.digest(whole))
            ran += ids
        self.assertCountEqual(ran, whole)

    def test_each_worker_writes_the_seconds_of_what_it_ran(self):
        self.assertIs(test_runner.TestByTestParallelSuite.run_subsuite, test_runner.run_subsuite_timed)
        test_shards.record_time(self.tmp, self.cases_in(['a.tests']), 1.5)
        test_shards.record_time(self.tmp, self.cases_in(['a.tests']), 2.0)
        self.assertEqual(test_shards.worker_seconds(self.tmp), {'a.tests': 3.5})

    def test_the_log_ends_with_the_same_seconds_and_the_timing_file_is_made_from_it_as_from_the_records(self):
        for spent, module in ((1.5, 'a.tests'), (300.0, 'b.tests')):
            test_shards.record_time(self.tmp, self.cases_in([module]), spent)
        lines, made = list(test_shards.time_lines(self.tmp)), test_shards.times([self.tmp], 'run 1')
        logs = self.tmp / 'logs'
        logs.mkdir()
        # as GitHub's log of a job says them: its own clock before each line, others' lines between
        said = ['Ran 4 tests in 301.5s', 'OK', *test_shards.log_times(self.tmp).splitlines()]
        (logs / 'shard-1.log').write_text('\n'.join(f'2026-12-31T22:00:00.0000000Z {line}' for line in said), encoding='utf-8')
        self.assertEqual(list(test_shards.time_lines(logs)), lines)
        self.assertEqual(test_shards.times([logs], 'run 1'), made)

    def test_a_subsuite_run_as_a_worker_runs_it_is_written_under_its_own_module(self):
        # CI run 47512501678: read after the run, the suite held None for each test, and every class was "NoneType"
        suite = unittest.TestSuite(self.cases_in(['b.tests.test_timed']))
        with mock.patch.dict('os.environ', {'TEST_RECORD': str(self.tmp)}):
            index, events = test_runner.run_subsuite_timed((test_runner.SubtestsKeptRunner, 4, suite, False, False))
        self.assertEqual((index, [event[0] for event in events].count('addSuccess')), (4, 2))
        [line] = list(test_shards.time_lines(self.tmp))
        self.assertEqual((line[:3], line[4]), (('b.tests.test_timed', 'Case', 2), 'case'))
        with self.assertRaises(ValueError):
            test_shards.record_time(self.tmp, [None, None], 1.0)

    def test_a_class_that_stands_still_is_said_with_its_line_and_goes_on(self):
        """Said by a thread of Python: the interpreter's own watchdog read the frames of a running test and took the worker with
        it, twice of two, and the run waited for that worker's results for good (1 January 2027)."""
        said, standing = io.StringIO(), threading.active_count()                     # (this test's own worker has one too)

        def waits_long(test):
            # until it has been said twice, however slow the machine is; a minute at most
            end = time.monotonic() + 60
            while said.getvalue().count('Slow (c.tests)') < 2 and time.monotonic() < end:
                sum(range(1000))
        slow = type('Slow', (unittest.TestCase,), {'__module__': 'c.tests', 'test_it': waits_long})
        with mock.patch.object(test_runner, 'STALLED_SECONDS', 0.05), mock.patch.object(sys, '__stderr__', said):
            _index, events = test_runner.run_subsuite_timed(
                (test_runner.SubtestsKeptRunner, 0, unittest.TestSuite([slow('test_it')]), False, False))
        self.assertIn('addSuccess', [event[0] for event in events])
        self.assertGreater(said.getvalue().count('Slow (c.tests)'), 1, 'again and again')
        self.assertIn('in waits_long', said.getvalue())
        self.assertEqual(threading.active_count(), standing, 'the thread ends with the class')

    def test_a_slow_class_is_handed_to_the_workers_in_parts(self):
        slow_class = type('Slow', (unittest.TestCase,), {'__module__': 'c.tests', **{
            f'test_{name}': lambda self: None for name in 'abcd'}})
        slow = [slow_class(f'test_{name}') for name in 'abcd']
        subsuites = [unittest.TestSuite(slow), unittest.TestSuite(self.cases_in(['c.tests.test_quick']))]
        handed = test_runner.TestByTestParallelSuite.split(subsuites, {'c.tests.Slow': 3})
        self.assertEqual([len(list(suite)) for suite in handed], [1, 1, 2, 2])
        self.assertEqual([test for suite in handed[:3] for test in suite], slow, 'in order, each test once')
        self.assertIs(handed[3], subsuites[1], 'a class not listed stays whole')
        self.assertEqual(test_shards.parts_of(list(range(5)), 9), [[0], [1], [2], [3], [4]])

    def test_the_workers_are_counted_on_the_runs_handed_out_not_on_the_classes(self):
        """REVIEW-1 of core-fixes-6a, CI M5: the walks' module, 3 classes handed out in 12 runs, ran on 3 workers of 4
        (Django counts its classes) and was planned on 4. Both now count the runs."""
        classes = [type(name, (unittest.TestCase,), {'__module__': 'w.tests', **{
            f'test_{index}': lambda self: None for index in range(4)}}) for name in ('One', 'Two', 'Three')]
        subsuites = [unittest.TestSuite(cls(f'test_{index}') for index in range(4)) for cls in classes]
        parts = {f'w.tests.{name}': 4 for name in ('One', 'Two', 'Three')}
        with mock.patch.object(test_shards, 'load_parts', return_value=parts):
            self.assertEqual(len(test_runner.TestByTestParallelSuite.split(subsuites)), 12)
            self.assertEqual(test_runner.processes_for(4, subsuites), 4, 'not min(4, 3 classes)')
        self.assertEqual(test_runner.processes_for(4, subsuites[:1]), 1, 'a class not in parts is one run')
        cost = test_shards.Cost
        self.assertEqual(test_shards.workers(cost(1200.0, 0.0, 400.0, 0.0, 12.0)), 4)
        self.assertEqual(test_shards.workers(cost(1200.0, 0.0, 400.0, 0.0, 3.0)), 3)
        self.assertEqual(test_shards.shard_seconds(cost(1200.0, 0.0, 100.0, 0.0, 3.0)), 400.0, 'on 3 workers')
        self.assertEqual(test_shards.shard_seconds(cost(1200.0, 0.0, 100.0, 0.0)), 300.0, 'four figures: 4 workers')

    def test_the_timing_file_lists_the_parts_of_classes_slower_than_a_part(self):
        record = self.tmp / 'record'
        record.mkdir()
        lines = [('d.tests', 'Slow', 9, test_shards.PART_SECONDS * 2.5, 'case'),
                 ('d.tests', 'Quick', 9, 10.0, 'case'),
                 ('d.tests', 'Lone', 1, test_shards.PART_SECONDS * 3, 'case'),
                 ('d.tests', 'Migration', 1, test_shards.PART_SECONDS, 'transaction'),
                 ('d.tests', 'Migration', 1, test_shards.PART_SECONDS, 'transaction')]
        (record / 'times-1.tsv').write_text(''.join('\t'.join(map(str, line)) + '\n' for line in lines),
                                            encoding='utf-8')
        made = json.loads(test_shards.times([record], 'a test'))
        self.assertEqual(made['parts'], {'d.tests.Slow': 3})
        part = test_shards.PART_SECONDS
        self.assertEqual(made['modules']['d.tests'], [part * 5.5 + 10.0, part * 2.0, part * 3.0, part * 1.0, 5.0])
        (self.tmp / 'made.json').write_text(test_shards.times([record], 'a test'), encoding='utf-8')
        self.assertEqual(test_shards.load_times(self.tmp / 'made.json'),
                         {'d.tests': test_shards.Cost(part * 5.5 + 10.0, part * 2.0, part * 3.0, part * 1.0, 5.0)})

    def test_the_timing_file_is_the_mean_of_the_runs_given(self):
        for run, seconds in (('slow', 300.0), ('fast', 100.0)):
            (self.tmp / run).mkdir()
            (self.tmp / run / 'times-1.tsv').write_text(f'e.tests\tWalks\t2\t{seconds}\tcase\n', encoding='utf-8')
        made = json.loads(test_shards.times([self.tmp / 'slow', self.tmp / 'fast'], 'two runs'))
        self.assertEqual((made['modules'], made['parts']), ({'e.tests': [200.0, 0.0, 200.0, 0.0, 1.0]}, {}))

    def write_record(self, name, shard, ids, whole, outcome='success'):
        record = self.tmp / name / 'test-record'
        record.mkdir(parents=True)
        (record / 'ids.txt').write_text(''.join(f'{test}\n' for test in ids), encoding='utf-8')
        (record / 'suite.json').write_text(json.dumps({'shard': shard, 'kept': len(ids), 'tests': len(whole),
                                                       'digest': test_shards.digest(whole)}), encoding='utf-8')
        (record / 'outcome').write_text(outcome + '\n', encoding='utf-8')
        return record.parent

    def quietly(self, check, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return check(*args)

    def test_verify_accepts_shards_that_add_up_to_the_suite(self):
        whole = ['a.tests.T.test_1', 'a.tests.T.test_2', 'b.tests.U.test_1']
        self.write_record('shard-1', '1/2', whole[:2], whole)
        self.write_record('shard-2', '2/2', whole[2:], whole)
        self.assertEqual(self.quietly(test_shards.verify, self.tmp, 2), [])

    def test_verify_refuses_a_missing_failed_doubled_or_other_shard(self):
        whole = ['a.tests.T.test_1', 'a.tests.T.test_2', 'b.tests.U.test_1']
        self.write_record('shard-1', '1/3', whole[:2], whole)
        self.write_record('shard-2', '2/3', whole[1:], whole, outcome='failure')
        problems = '\n'.join(self.quietly(test_shards.verify, self.tmp, 3))
        self.assertIn('shard 3 of 3 left no record', problems)
        self.assertIn('shard 2 of 3: its tests ended failure', problems)
        self.assertIn('a.tests.T.test_2 ran in shard 1 and in shard 2', problems)
        self.write_record('shard-3', '3/3', [], whole[:2])
        self.assertIn('the shards built different suites', '\n'.join(self.quietly(test_shards.verify, self.tmp, 3)))

    def test_verify_reads_a_lone_artifact_downloaded_into_the_folder_itself(self):
        whole = ['a.tests.T.test_1', 'b.tests.U.test_1']
        self.write_record('', '1/1', whole, whole)                   # the folder itself holds test-record/
        self.assertEqual(self.quietly(test_shards.verify, self.tmp, 1), [])

    def test_verify_refuses_shards_that_leave_a_test_out(self):
        whole = ['a.tests.T.test_1', 'b.tests.U.test_1']
        self.write_record('shard-1', '1/1', whole[:1], whole)
        self.assertIn('the shards ran 1 different tests; the whole suite holds 2',
                      '\n'.join(self.quietly(test_shards.verify, self.tmp, 1)))

    def test_the_pages_merge_from_every_shard_and_a_page_kept_twice_fails(self):
        for index, page in ((1, 'water-en.json'), (2, 'feeding-nb.json')):
            folder = self.write_record(f'shard-{index}', f'{index}/2', [], [])
            (folder / 'island-props').mkdir()
            (folder / 'island-props' / page).write_text('{}', encoding='utf-8')
        build = self.tmp / 'build'
        self.assertEqual(self.quietly(test_shards.merge_pages, self.tmp, 2, build), [])
        self.assertEqual(sorted(path.name for path in (build / 'island-props').iterdir()),
                         ['feeding-nb.json', 'water-en.json'])
        (self.tmp / 'shard-2' / 'island-props' / 'water-en.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self.quietly(test_shards.merge_pages, self.tmp, 2, self.tmp / 'again'),
                         ['island-props/water-en.json: kept by shard 1 and shard 2'])

    def test_a_kept_page_names_the_module_of_the_test_that_kept_it_through_a_helper(self):
        record = self.tmp / 'record'

        def helper():                                   # as core.testing's assert_dialog_says_all keeps for its caller
            test_shards.record_producer({'TEST_RECORD': str(record)})

        def keeps(case):                                # a test returns None (another value is deprecated)
            helper()

        keeper = type('Keeper', (unittest.TestCase,), {'__module__': 'f.tests.test_pages', 'test_keeps': keeps})
        result = unittest.TestResult()
        unittest.TestSuite([keeper('test_keeps')]).run(result)
        self.assertEqual((result.errors, result.failures), ([], []))
        self.assertEqual([path.read_text(encoding='utf-8') for path in record.glob('producers-*.txt')],
                         ['f.tests.test_pages\n'])
        self.assertIsNone(test_shards.record_producer({}), 'nothing written without TEST_RECORD')
        # a thread of its own, started with a function that holds no test (a closure over `self` would put the test case
        # in the thread's frames: CI run 47705610948)
        raised = []
        thread = threading.Thread(target=keep_outside_a_test, args=(record, raised))
        thread.start()
        thread.join()
        self.assertEqual(raised, ['refused'], 'a page kept where no test case is on the stack is refused')

    def test_the_merge_refuses_a_module_keeping_pages_off_the_list_and_a_listed_one_keeping_none(self):
        for index, keepers in ((1, 'a.tests.test_pages\na.tests.test_pages\n'), (2, 'b.tests.test_dialogs\n')):
            folder = self.write_record(f'shard-{index}', f'{index}/2', [], [])
            (folder / 'test-record' / 'producers-7.txt').write_text(keepers, encoding='utf-8')
        listed = {'a.tests.test_pages': ['prodrest.pages.ts'], 'c.tests.test_gone': ['prodrest.pages.ts']}
        off_the_list = ('b.tests.test_dialogs keeps pages for the browser tests but is not in '
                        'frontend/test/page-producers.json: a run with labels would leave its pages out')
        self.assertEqual(self.quietly(test_shards.merge_pages, self.tmp, 2, self.tmp / 'build', False, listed),
                         [off_the_list])
        self.assertEqual(self.quietly(test_shards.merge_pages, self.tmp, 2, self.tmp / 'again', True, listed),
                         [off_the_list, 'c.tests.test_gone is in frontend/test/page-producers.json but kept no page '
                                        'in this whole-suite run'])

    def test_the_list_of_page_keepers_names_test_modules_and_the_browser_tests_that_read_them(self):
        pages = {path.name for path in test_shards.PRODUCERS.parent.glob('*.pages.ts')}
        for module, readers in test_shards.load_producers().items():
            self.assertRegex(module, r'^[a-z_]+(\.[a-z_0-9]+)+$')
            self.assertTrue(readers and set(readers) <= pages, (module, readers))

    def test_the_timing_file_names_modules_with_their_costs(self):
        self.assertTrue(self.times)
        for module, cost in self.times.items():
            self.assertRegex(module, r'^[a-z_]+(\.[a-z_0-9]+)+$')
            self.assertTrue(0 <= cost.longest_case <= cost.case and 0 <= cost.longest_transaction <= cost.transaction,
                            module)
        for name, parts in test_shards.load_parts().items():
            self.assertIn(name.rsplit('.', 1)[0], self.times, name)
            self.assertGreater(parts, 1, name)


def keep_outside_a_test(record, raised):
    """Keeps a page with no test case on the stack (ShardTests, in a thread of its own)."""
    try:
        test_shards.record_producer({'TEST_RECORD': str(record)})
    except RuntimeError:
        raised.append('refused')
    else:
        raised.append('written')
