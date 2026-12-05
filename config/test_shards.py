"""CI's shards of the whole suite (README, CI and dependency updates): `of` jobs on runners of their own, each with a
database server of its own (scripts/test.sh), each running the tests of its share of the test modules.

Every shard builds the whole suite as a run without labels does (Django's discovery, every test module imported, the
duplicates gone), then keeps the tests whose class is defined in one of its modules (`TEST_SHARD=<index>/<of>`, read by
config.test_runner before the tests are shared among the workers). A test's class is defined in exactly one module and
`plan` puts each module in exactly one shard, so no test runs twice or in no shard, and a module new to the suite lands
in a shard without anyone listing it. The modules are shared out by their measured time (config/test_times.json:
worker seconds per module, made by `times` below from a run's records), the longest first, each to the shard with the
least so far (a tie to the lower shard); a module the file does not know weighs the median of those it does. The plan
depends only on the modules found and the file, so every shard of a run computes the same one.

With TEST_RECORD (a folder) the run writes what it holds: `ids.txt`, the IDs of the tests it runs; `suite.json`, its
shard and how many tests the whole suite holds with their digest; and each parallel worker `times-<pid>.tsv`, the
seconds of every class (or one TransactionTestCase test) it ran, its set-up included. CI's aggregate jobs read them back
(`verify`): every shard reported and passed, all built the same suite, and their tests add up to it exactly, none twice.

Run by CI on the runner, outside the test runner's image (the standard library only):

    python3 -I config/test_shards.py verify DIR OF               the records of OF shards, one folder each under DIR
    python3 -I config/test_shards.py merge-pages DIR OF          their kept pages into .build/ for npm run test:pages
    python3 -I config/test_shards.py times MEASURED DIR... > config/test_times.json   the timing file from records

Its own tests are config.tests.ShardTests."""
import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

TIMES = Path(__file__).resolve().parent / 'test_times.json'
# The kept pages the browser tests read (core/island_props.py, monitoring/tests/test_next_pages.py), under .build/.
PAGES = ('island-props', 'monitor-pages')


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
    """{module: worker seconds} of the timing file."""
    return {module: float(seconds) for module, seconds in json.loads(path.read_text(encoding='utf-8'))['seconds'].items()}


def plan(modules, seconds, of):
    """The modules of each of `of` shards (sorted lists) and the seconds each holds: every module in exactly one."""
    modules = sorted(set(modules))
    known = [seconds[module] for module in modules if module in seconds]
    unknown = statistics.median(known) if known else 1.0
    weight = {module: seconds.get(module, unknown) for module in modules}
    shards, load = [[] for _ in range(of)], [0.0] * of
    for module in sorted(modules, key=lambda module: (-weight[module], module)):
        lightest = min(range(of), key=lambda shard: (load[shard], shard))
        shards[lightest].append(module)
        load[lightest] += weight[module]
    return [sorted(shard) for shard in shards], load


def select(tests, index, of, seconds):
    """The tests of shard `index` of `of` (in the order given) and the line that says so."""
    modules = {module_of(test) for test in tests}
    shards, load = plan(modules, seconds, of)
    mine = set(shards[index - 1])
    kept = [test for test in tests if module_of(test) in mine]
    return kept, (f'Shard {index} of {of}: {len(kept)} of {len(tests)} tests, {len(mine)} of {len(modules)} modules, '
                  f'{load[index - 1]:.0f} of {sum(load):.0f} worker seconds by config/test_times.json.')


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


def record_time(folder, tests, seconds):
    """Adds a worker's line to times-<pid>.tsv: module, class, tests and seconds of a subsuite it ran (its tests as
    they were before the run)."""
    tests = list(tests)
    if not tests or tests[0] is None:
        raise ValueError('the tests of a subsuite are taken before it runs: after, its suite holds None')
    with open(Path(folder) / f'times-{os.getpid()}.tsv', 'a', encoding='utf-8') as out:
        out.write(f'{module_of(tests[0])}\t{type(tests[0]).__qualname__}\t{len(tests)}\t{seconds:.3f}\n')


def worker_seconds(folder):
    """{module: seconds} of the times-*.tsv under `folder` (recursively)."""
    seconds = {}
    for path in sorted(Path(folder).rglob('times-*.tsv')):
        for line in path.read_text(encoding='utf-8').splitlines():
            module, _class, _tests, spent = line.split('\t')
            seconds[module] = seconds.get(module, 0.0) + float(spent)
    return seconds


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


def merge_pages(root, of, build=Path('.build')):
    """Copies the pages each shard's tests kept into build/island-props and build/monitor-pages. A shard missing, or
    two shards keeping the same page, is a problem (a page kept by two tests: one of them would silently win)."""
    found = shard_folders(root, of)
    problems = [f'shard {index} of {of} left no record' for index in range(1, of + 1) if index not in found]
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


def times(folders, measured):
    """The timing file's text from the records under `folders`."""
    seconds = {}
    for folder in folders:
        for module, spent in worker_seconds(folder).items():
            seconds[module] = seconds.get(module, 0.0) + spent
    if not seconds:
        raise SystemExit('no times-*.tsv found: give the folders of a run\'s test records')
    return json.dumps({'measured': measured, 'seconds': {module: round(spent, 1) for module, spent in
                                                         sorted(seconds.items())}}, indent=1) + '\n'


USAGE = '''usage: python3 -I config/test_shards.py verify DIR OF
       python3 -I config/test_shards.py merge-pages DIR OF
       python3 -I config/test_shards.py times MEASURED DIR...   (MEASURED: the run, as "CI run 47..., 8 shards")'''


def main(argv):
    command, *args = argv or ['']
    if command in ('verify', 'merge-pages') and len(args) == 2:
        problems = (verify if command == 'verify' else merge_pages)(Path(args[0]), int(args[1]))
        for problem in problems:
            print(f'::error::{problem}')
        return 1 if problems else 0
    if command == 'times' and len(args) >= 2:
        sys.stdout.write(times([Path(folder) for folder in args[1:]], args[0]))
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
