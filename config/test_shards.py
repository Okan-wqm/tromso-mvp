"""CI's shards of the whole suite (README, CI and dependency updates): `of` jobs on runners of their own, each with a
database server of its own (scripts/test.sh), each running the tests of its share of the test modules.

Every shard builds the whole suite as a run without labels does (Django's discovery, every test module imported, the
duplicates gone), then keeps the tests whose class is defined in one of its modules (`TEST_SHARD=<index>/<of>`, read by
config.test_runner before the tests are shared among the workers). A test's class is defined in exactly one module and
`plan` puts each module in exactly one shard, so no test runs twice or in no shard, and a module new to the suite lands
in a shard without anyone listing it. The modules are shared out by their measured cost (config/test_times.json, made
by `times` below from a run's records): the seconds of their TestCase classes and of their TransactionTestCase tests,
and the longest of each. The heaviest first, each goes to the shard it would finish soonest on (a tie to the lower
shard), a shard's time read as its WORKERS workers would take: never less than its seconds over the workers, nor than
its longest class, nor than its TestCase classes over the workers and then its longest TransactionTestCase test, as
those come after every TestCase (Django's order) and so start late: plain balancing by seconds put a 946 s migration
test behind a full shard's TestCases (CI run 47520067726, 28 minutes against 15). A module the file does not know
costs the median of those it does, as TestCase seconds. The plan depends only on the modules found and the file, so
every shard of a run computes the same one. A run with labels is shared out the same way, each shard building the
labelled tests: in as many shards as its modules need (`labelled_shards`, CI's plan job).

Inside a shard the workers take a class at a time (config.test_runner.TestByTestParallelSuite): a TransactionTestCase's
tests one by one, and a class the timing file lists under `parts` (one that took longer than PART_SECONDS) in that many
runs of its tests, each with a set-up of its own, as a TestCase's tests share nothing but the class's data anyway.

With TEST_RECORD (a folder) the run writes what it holds: `ids.txt`, the IDs of the tests it runs; `suite.json`, its
shard and how many tests the whole suite holds with their digest; and each parallel worker `times-<pid>.tsv`, the
seconds of every class (or part of one, or one TransactionTestCase test) it ran, its set-up included; the run's log ends
with the same lines. CI's aggregate jobs read them back (`verify`): every shard reported and passed, all built the same
suite, and their tests add up to it exactly, none twice.

Run by CI on the runner, outside the test runner's image (the standard library only):

    python3 -I config/test_shards.py verify DIR OF               the records of OF shards, one folder each under DIR
    python3 -I config/test_shards.py merge-pages DIR OF [--whole] their kept pages into .build/ for npm run test:pages
    python3 -I config/test_shards.py producers                   the modules of frontend/test/page-producers.json
    python3 -I config/test_shards.py shards OF LABEL...          the shards of a run with labels (at most OF)
    python3 -I config/test_shards.py times MEASURED RUN... > config/test_times.json   the timing file, runs' mean

Its own tests are config.tests.ShardTests."""
import hashlib
import json
import math
import os
import shutil
import statistics
import sys
import unittest
from collections import namedtuple
from pathlib import Path

TIMES = Path(__file__).resolve().parent / 'test_times.json'
# A class (a TestCase's, a SimpleTestCase's) that took longer than this, its set-up included, is handed to the workers
# in parts of about this long, each part with a set-up of its own, so one class does not keep a worker busy long after
# the rest of its shard: experiments.tests.test_confidential's walks of every route took 1360 s in one worker (CI run
# 47512501678) and kept their shard 8 minutes after every other class (`times` writes the parts into the timing file).
PART_SECONDS = 240
# The kept pages the browser tests read (core/island_props.py, monitoring/tests/test_next_pages.py), under .build/.
PAGES = ('island-props', 'monitor-pages')
# The test modules that keep those pages, the one list of them: a run with labels adds them (ci.yml), and a
# whole-suite run checks it against the modules that kept pages (merge_pages).
PRODUCERS = Path(__file__).resolve().parent.parent / 'frontend' / 'test' / 'page-producers.json'
# Before each line of a run's times in its log (`log_times`).
TIME_MARK = 'test-seconds: '
# The workers of each CI shard (WORKERS in .github/workflows/ci.yml): the plan reads a shard's time on as many.
WORKERS = 4
# A module's cost, in worker seconds: its TestCase classes (and SimpleTestCase ones, kind `case`), its
# TransactionTestCase tests (kind `transaction`), the longest class (or part) and the longest TransactionTestCase test;
# and `runs`, how many runs the workers are handed (config.test_runner.TestByTestParallelSuite.split: a class, a part of
# one, a TransactionTestCase test), which caps the workers a shard of it gets (`workers`). A line of four figures (a
# timing file from before it was counted) reads as enough runs for every worker, as it was planned before.
Cost = namedtuple('Cost', 'case transaction longest_case longest_transaction runs', defaults=(float(WORKERS),))
NOTHING = Cost(0.0, 0.0, 0.0, 0.0, 0.0)


def module_of(test):
    """The module a test belongs to: where its class is defined (a class imported elsewhere still belongs here)."""
    return type(test).__module__


def parse(text):
    """(index, of) of TEST_SHARD's '<index>/<of>', 1 <= index <= of; ValueError otherwise."""
    try:
        index, of = (int(part) for part in text.split('/'))
    except ValueError:
        raise ValueError(f'TEST_SHARD={text!r}: give <index>/<of>, as 3/8') from None
    if not 1 <= index <= of:
        raise ValueError(f'TEST_SHARD={text!r}: the index runs from 1 to {of}')
    return index, of


def from_environ(environ=os.environ):
    """(index, of) of TEST_SHARD, or None when the run is not a shard."""
    text = environ.get('TEST_SHARD', '').strip()
    return parse(text) if text else None


def load_times(path=TIMES):
    """{module: Cost} of the timing file."""
    found = json.loads(path.read_text(encoding='utf-8'))['modules']
    return {module: Cost(*(float(seconds) for seconds in cost)) for module, cost in found.items()}


def together(a, b):
    """The cost of two sets of modules in one shard."""
    return Cost(a.case + b.case, a.transaction + b.transaction, max(a.longest_case, b.longest_case),
                max(a.longest_transaction, b.longest_transaction), a.runs + b.runs)


def workers(cost):
    """The workers a shard of this cost runs on: WORKERS, or fewer when it hands out fewer runs, as the runner counts
    them (config.test_runner.FastPasswordRunner.build_suite; REVIEW-1 of core-fixes-6a, CI M5: a shard of one module of
    three classes, the walks, ran on 3 workers and was planned on 4)."""
    return max(1, min(WORKERS, round(cost.runs)))


def shard_seconds(cost):
    """The seconds a shard of this cost takes on its workers (`workers`), at the least (the module's docstring)."""
    count = workers(cost)
    return max((cost.case + cost.transaction) / count, cost.case / count + cost.longest_transaction,
               cost.longest_case)


def plan(modules, costs, of):
    """The modules of each of `of` shards (sorted lists) and the seconds each is read to take: every module in exactly
    one."""
    modules = sorted(set(modules))
    known = [costs[module].case + costs[module].transaction for module in modules if module in costs]
    unknown = Cost(statistics.median(known) if known else 1.0, 0.0, 0.0, 0.0, float(WORKERS))
    cost = {module: costs.get(module, unknown) for module in modules}
    shards, held = [[] for _ in range(of)], [NOTHING] * of
    for module in sorted(modules, key=lambda module: (-(cost[module].case + cost[module].transaction), module)):
        soonest = min(range(of), key=lambda shard: (shard_seconds(together(held[shard], cost[module])), shard))
        shards[soonest].append(module)
        held[soonest] = together(held[soonest], cost[module])
    return [sorted(shard) for shard in shards], [shard_seconds(cost) for cost in held]


# A run with labels (a red proof, a module's tests) is planned as the whole suite is, in as few shards as keep the
# longest within this many seconds by the timing file (REVIEW-1 L8): one shard took `farm` (half the suite) past the
# Django job's 45-minute limit twice (CI runs 48847520312, 48847642443). As long as a whole-suite shard (about 730 s by
# the file, whose jobs take up to 30 minutes with the browser build, the image and the database): within the limit.
LABELS_SECONDS = 750


def named(labels, known):
    """The test modules `labels` (Django test labels: an app, a package, a module, a class, a test) name among `known`
    (the timing file's), each label that names none of them as a module of its own (a module new to the suite)."""
    found = set()
    for label in labels:
        hits = {module for module in known
                if module == label or module.startswith(f'{label}.') or label.startswith(f'{module}.')}
        found |= hits or {label}
    return found


def labelled_shards(labels, costs, of):
    """How many shards a run with `labels` takes: the fewest, from 1 to `of` and never more than its modules, whose
    longest shard reads within LABELS_SECONDS, or within its heaviest module's own time where that is longer (a module is
    never split: a shard of its own is as short as the run can be)."""
    modules = named(labels, costs)
    most = min(of, len(modules))
    alone = max(shard_seconds(costs.get(module, NOTHING)) for module in modules)
    for count in range(1, most + 1):
        if max(plan(modules, costs, count)[1]) <= max(LABELS_SECONDS, alone):
            return count
    return most


def select(tests, index, of, costs):
    """The tests of shard `index` of `of` (in the order given) and the line that says so."""
    modules = {module_of(test) for test in tests}
    shards, seconds = plan(modules, costs, of)
    mine = set(shards[index - 1])
    kept = [test for test in tests if module_of(test) in mine]
    held = NOTHING
    for module in mine:
        held = together(held, costs.get(module, Cost(0.0, 0.0, 0.0, 0.0, float(WORKERS))))
    return kept, (f'Shard {index} of {of}: {len(kept)} of {len(tests)} tests, {len(mine)} of {len(modules)} modules, '
                  f'about {seconds[index - 1]:.0f} s on {workers(held)} workers by config/test_times.json (the longest '
                  f'shard {max(seconds):.0f} s).')


def digest(ids):
    return hashlib.sha256('\n'.join(sorted(ids)).encode()).hexdigest()


def record(folder, kept, tests, shard):
    """Writes ids.txt (the run's tests) and suite.json (its shard, the whole suite's count and digest) into `folder`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'ids.txt').write_text(''.join(f'{test.id()}\n' for test in kept), encoding='utf-8')
    ids = [test.id() for test in tests]
    (folder / 'suite.json').write_text(json.dumps({
        'shard': f'{shard[0]}/{shard[1]}' if shard else '1/1', 'kept': len(kept), 'tests': len(ids),
        'digest': digest(ids)}), encoding='utf-8')


def record_time(folder, tests, seconds, kind='case'):
    """Adds a worker's line to times-<pid>.tsv: module, class, tests, seconds and kind of a subsuite it ran (its tests
    as they were before the run; kind `transaction` for a TransactionTestCase's test, handed out alone anyway, `case`
    for a class that may be handed out in parts)."""
    tests = list(tests)
    if not tests or tests[0] is None:
        raise ValueError('the tests of a subsuite are taken before it runs: after, its suite holds None')
    with open(Path(folder) / f'times-{os.getpid()}.tsv', 'a', encoding='utf-8') as out:
        out.write(f'{module_of(tests[0])}\t{type(tests[0]).__qualname__}\t{len(tests)}\t{seconds:.3f}\t{kind}\n')


def time_lines(folder):
    """(module, class, tests, seconds, kind) of the times-*.tsv under `folder` (recursively); of the runs' logs there
    (*.log, `log_times`) where there is none, for whoever can read a job's log and not fetch its records."""
    folder = Path(folder)
    lines = [line for path in sorted(folder.rglob('times-*.tsv')) for line in path.read_text(encoding='utf-8').splitlines()]
    if not lines:
        lines = [line.partition(TIME_MARK)[2] for path in sorted(folder.rglob('*.log'))
                 for line in path.read_text(encoding='utf-8', errors='replace').splitlines() if TIME_MARK in line]
    for line in lines:
        module, name, tests, spent, kind = line.split('\t')
        yield module, name, int(tests), float(spent), kind


def log_times(folder):
    """What a run says of its times at the end of its log, folded away in GitHub's: every line of its records."""
    lines = [TIME_MARK + '\t'.join((module, name, str(tests), f'{spent:.3f}', kind))
             for module, name, tests, spent, kind in time_lines(folder)]
    return '\n'.join(['::group::The seconds of every test class', *lines, '::endgroup::'])


def worker_seconds(folder):
    """{module: seconds} of the times-*.tsv under `folder` (recursively)."""
    seconds = {}
    for module, _name, _tests, spent, _kind in time_lines(folder):
        seconds[module] = seconds.get(module, 0.0) + spent
    return seconds


def class_of(test):
    """A test's class as the timing file names it: <module>.<qualified name>."""
    return f'{module_of(test)}.{type(test).__qualname__}'


def load_parts(path=TIMES):
    """{class: parts} of the timing file: the classes handed to the workers in that many parts (config.test_runner)."""
    return {name: int(parts) for name, parts in json.loads(path.read_text(encoding='utf-8')).get('parts', {}).items()}


def parts_of(tests, parts):
    """`tests` (one class's, in order) cut into `parts` runs of near-equal length, at most one test each."""
    parts = max(1, min(parts, len(tests)))
    return [tests[part * len(tests) // parts:(part + 1) * len(tests) // parts] for part in range(parts)]


def shard_folders(root, of):
    """{index: (folder, record)} of the shards' artifacts under `root`, a folder each (or `root` itself, holding the
    only one): the record (suite.json and the rest) is the folder itself or its test-record/, beside the pages the
    shard kept."""
    if of < 1:
        raise SystemExit(f'{of} shards: the plan gave none')
    root, found = Path(root), {}
    for pattern in ('suite.json', '*/suite.json', 'test-record/suite.json', '*/test-record/suite.json'):
        for suite in sorted(root.glob(pattern)):
            record = suite.parent
            folder = record.parent if record.name == 'test-record' else record
            if any(folder == known for known, _record in found.values()):
                continue                                    # test-record/suite.json matched twice
            index, total = parse(json.loads(suite.read_text(encoding='utf-8'))['shard'])
            if total != of:
                raise SystemExit(f'{suite}: a shard of {total}, this run has {of}')
            if index in found:
                raise SystemExit(f'{suite}: shard {index} reported twice')
            found[index] = (folder, record)
    return found


def verify(root, of):
    """The shards' records add up to the whole suite: every shard reported and passed, all built the same suite, each
    test ran in exactly one. Returns the problems found (none: the run is whole)."""
    found = shard_folders(root, of)
    problems = [f'shard {index} of {of} left no record (it did not run its tests)'
                for index in range(1, of + 1) if index not in found]
    seen, suites = {}, set()
    print(f'{"shard":>8} {"tests":>6} {"worker s":>9}  outcome')
    for index, (_folder, kept) in sorted(found.items()):
        suite = json.loads((kept / 'suite.json').read_text(encoding='utf-8'))
        suites.add((suite['tests'], suite['digest']))
        outcome = (kept / 'outcome').read_text(encoding='utf-8').strip() if (kept / 'outcome').exists() else 'none'
        if outcome != 'success':
            problems.append(f'shard {index} of {of}: its tests ended {outcome}')
        ids = (kept / 'ids.txt').read_text(encoding='utf-8').split()
        if len(ids) != suite['kept']:
            problems.append(f'shard {index} of {of}: {len(ids)} IDs recorded, {suite["kept"]} kept')
        for test in ids:
            if test in seen:
                problems.append(f'{test} ran in shard {seen[test]} and in shard {index}')
            seen.setdefault(test, index)
        print(f'{index:>5}/{of:<2} {len(ids):>6} {sum(worker_seconds(kept).values()):>9.0f}  {outcome}')
    if len(suites) > 1:
        problems.append(f'the shards built different suites (tests, digest): {sorted(suites)}')
    elif suites and len(found) == of:
        [(tests, whole)] = suites
        if len(seen) != tests or digest(seen) != whole:
            problems.append(f'the shards ran {len(seen)} different tests; the whole suite holds {tests}, '
                            f'{"the same number but not the same tests" if len(seen) == tests else "not one each"}')
        else:
            print(f'The {of} shards ran {tests} tests, each exactly once: the whole suite (digest {whole[:12]}).')
    return problems


def record_producer(environ=os.environ):
    """With TEST_RECORD, writes down the test module whose test keeps a page for the browser tests (core/island_props.py,
    monitoring/tests/test_next_pages.py call it): the module of the test case on the stack, the nearest `self` or `cls`
    that is a unittest TestCase, so a page a helper keeps (core.testing's assert_dialog_says_all) is its caller's."""
    folder = environ.get('TEST_RECORD')
    if not folder:
        return None
    frame = sys._getframe(1)
    while frame is not None:
        owner = frame.f_locals.get('self', frame.f_locals.get('cls'))
        case = owner if isinstance(owner, type) else type(owner)
        if issubclass(case, unittest.TestCase):
            Path(folder).mkdir(parents=True, exist_ok=True)
            with open(Path(folder) / f'producers-{os.getpid()}.txt', 'a', encoding='utf-8') as out:
                out.write(f'{case.__module__}\n')
            return case.__module__
        frame = frame.f_back
    raise RuntimeError('a page for the browser tests was kept outside a test case: its module cannot be named')


def load_producers(path=PRODUCERS):
    """{module: the browser tests that read its pages} of frontend/test/page-producers.json."""
    return json.loads(path.read_text(encoding='utf-8'))['producers']


def merge_pages(root, of, build=Path('.build'), whole=False, producers=None):
    """Copies the pages each shard's tests kept into build/island-props and build/monitor-pages. A shard missing, or
    two shards keeping the same page, is a problem (a page kept by two tests: one of them would silently win). So is a
    test module that kept pages but is not in frontend/test/page-producers.json (a run with labels makes the pages of
    those modules only, ci.yml), and, in a whole-suite run (`whole`), a module listed there that kept none."""
    found = shard_folders(root, of)
    problems = [f'shard {index} of {of} left no record' for index in range(1, of + 1) if index not in found]
    listed = set(load_producers() if producers is None else producers)
    kept = {line for _folder, record in found.values() for path in sorted(record.glob('producers-*.txt'))
            for line in path.read_text(encoding='utf-8').split()}
    problems += [f'{module} keeps pages for the browser tests but is not in frontend/test/page-producers.json: a run '
                 f'with labels would leave its pages out' for module in sorted(kept - listed)]
    if whole:
        problems += [f'{module} is in frontend/test/page-producers.json but kept no page in this whole-suite run'
                     for module in sorted(listed - kept)]
    origin = {}
    for index, (folder, _record) in sorted(found.items()):
        for kind in PAGES:
            for path in sorted((folder / kind).rglob('*')) if (folder / kind).is_dir() else []:
                if path.is_dir():
                    continue
                relative = Path(kind) / path.relative_to(folder / kind)
                if relative in origin:
                    problems.append(f'{relative.as_posix()}: kept by shard {origin[relative]} and shard {index}')
                    continue
                origin[relative] = index
                (build / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, build / relative)
    for kind in PAGES:
        count = sum(1 for relative in origin if relative.parts[0] == kind)
        print(f'{kind}: {count} files from {len({origin[r] for r in origin if r.parts[0] == kind})} shards')
    return problems


def times(runs, measured):
    """The timing file's text from the records of `runs` (a folder each, its shards' records anywhere under it), each
    figure the mean over the runs that hold it, as runners differ (one class took 1.7 times as long on one as on
    another): each module's Cost, and the parts of every class that may be handed out in parts (kind `case`, more than
    one test) and took longer than PART_SECONDS, set-ups included. One line per module: [case, transaction, longest
    case, longest transaction] seconds, and the runs its tests were handed out in."""
    costs, classes = {}, {}
    for run in runs:
        held, timed = {}, {}
        for module, name, tests, spent, kind in time_lines(run):
            line = Cost(spent, 0.0, spent, 0.0, 1.0) if kind == 'case' else Cost(0.0, spent, 0.0, spent, 1.0)
            held[module] = together(held.get(module, NOTHING), line)
            if kind == 'case':
                found = timed.setdefault(f'{module}.{name}', [0.0, 0])
                found[0] += spent
                found[1] += tests
        for module, cost in held.items():
            costs.setdefault(module, []).append(cost)
        for name, (spent, tests) in timed.items():
            classes.setdefault(name, []).append((spent, tests))
    if not costs:
        raise SystemExit("no times-*.tsv found, and no log with them: give the folders of a run's test records")
    costs = {module: Cost(*(statistics.fmean(figures) for figures in zip(*found))) for module, found in costs.items()}
    classes = {name: (statistics.fmean(spent for spent, _tests in found), max(tests for _spent, tests in found))
               for name, found in classes.items()}
    parts = {name: min(tests, math.ceil(spent / PART_SECONDS)) for name, (spent, tests) in sorted(classes.items())
             if tests > 1 and spent > PART_SECONDS}
    head = json.dumps({'measured': measured, 'part_seconds': PART_SECONDS, 'parts': parts}, indent=1)[:-2]
    rows = ',\n'.join(f'  {json.dumps(module)}: [{", ".join(f"{seconds:.1f}" for seconds in cost)}]'
                      for module, cost in sorted(costs.items()))
    return f'{head},\n "modules": {{\n{rows}\n }}\n}}\n'


USAGE = '''usage: python3 -I config/test_shards.py verify DIR OF
       python3 -I config/test_shards.py merge-pages DIR OF [--whole]
       python3 -I config/test_shards.py producers
       python3 -I config/test_shards.py shards OF LABEL...      (how many shards a run with these labels takes)
       python3 -I config/test_shards.py times MEASURED RUN...   (a folder per run; MEASURED: which, as "CI runs 47...")'''


def main(argv):
    command, *args = argv or ['']
    if command == 'verify' and len(args) == 2 or command == 'merge-pages' and len(args) in (2, 3) and args[2:] in (
            [], ['--whole']):
        problems = verify(Path(args[0]), int(args[1])) if command == 'verify' else merge_pages(
            Path(args[0]), int(args[1]), whole=args[2:] == ['--whole'])
        for problem in problems:
            print(f'::error::{problem}')
        return 1 if problems else 0
    if command == 'producers' and not args:
        print(' '.join(sorted(load_producers())))
        return 0
    if command == 'shards' and len(args) >= 2 and args[0].isdigit() and int(args[0]) >= 1:
        print(labelled_shards(args[1:], load_times(), int(args[0])))
        return 0
    if command == 'times' and len(args) >= 2:
        sys.stdout.write(times([Path(folder) for folder in args[1:]], args[0]))
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
