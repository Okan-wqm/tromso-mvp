"""Every write of a fish record asks the seal of its own day before it reads anything of that day (core-fixes-6 A1;
core-fixes-5's fix round, HIGH): a write dated inside a past confidential cell, on a unit open today, answered from the
system's book of that day before any guard ("Only 95 fish of …" from a harvest, "N fish stay …" from a grading, the fast
and the withdrawal box, "… holds no fish on …" from a feeding or a health record, the fast's "Record the time of the
last meal"). The guard is farm.stock.services.refuse_withheld with the write's day (`dated=`, core.sealing.hidden_places)
or the rows it is about to void (`written`); a write may also hand its rows to one that asks it first (`_commit`).

This test enumerates them: every function of the farm's modules that asks a write right (`access.require`) is one of
the write modules' (WRITE_MODULES) or a module named with why it writes no fish record of a day (OTHER_MODULES); in the
write modules, every such function (and the helpers they hand their rows to) calls the guard before its first read of
the book (BOOK_READS), or is named in EXEMPT with why. A new write path fails here until it does one or the other. The
behaviour itself is walked in PastCellStayTests' world (experiments.tests.test_write_paths_sealed).

The crud tabs (core/crud.py) write their records past the write modules: every tab whose record is sealed by its unit and
its day asks the guard of its day in its form's `clean`, handed the person writing by the tab (`Resource.form`,
`editor=`), or is named in CRUD_EXEMPT with why (core-fixes-6a-2 B3: a health event or a plan written into a past cell's
days by a person outside it; experiments.tests.test_crud_writes_sealed walks them). What this cannot see (REVIEW-1 of
core-fixes-6a, L2): the order of reads across functions, a book read by a name not listed below, whether the `dated` day
is the write's own, and how the guard's inputs were read (the guard takes unit ids and reads them as stored itself)."""
import ast
import inspect
import textwrap
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
# The modules that write the fish's own records: the stock, the feeding, the health records, the feeding assignments,
# the water samples.
WRITE_MODULES = ('farm/stock/services.py', 'farm/feeding/services.py', 'farm/health/services.py',
                 'farm/feeding/assignments.py', 'farm/water/services.py')
# The farm's other modules that ask a write right, and why they write no fish record of a day.
OTHER_MODULES = {
    'farm/feeding/protocols.py': 'a feeding table and its rows: reference data, no unit and no day',
    'farm/feeding/profiles.py': 'a temperature profile and its points: reference data, no unit and no day',
    'farm/water/points.py': 'a sampling point of a unit or a system: a place, no day',
    'farm/health/cases.py': 'who was told of a harvest inside a withdrawal and what became of it: about a harvest, no unit and no day',
    'farm/health/effect.py': 'the effect of a treatment as it was judged: about a treatment already recorded, no record of a day',
    'farm/health/prescriptions.py': 'the copy of a prescription, kept with its treatment: a file, no record of a day',
}
# The helpers a write hands its rows to, checked as the writes are: each asks the guard first itself.
HELPERS = {'farm/stock/services.py': ('_commit', '_input')}
# Calls that read the book of a day, or what a day of it holds: the stock's, the feeding's and the health records' reads,
# the fast and the handling check, the locks that read the fish in the units from a day.
BOOK_OWNERS = ('read', 'stock_read', 'feeding_read', 'health_read', 'fasting', 'check')
BOOK_NAMES = ('_has_fish', 'share_on', 'book_on', 'lock_fish', '_lock_fish', '_locked_for', '_treatment_fish', 'locked',
              '_validate', 'handling', 'time_needed')
# Delegations that count as the guard: they ask it first (HELPERS).
DELEGATES = ('_commit', '_input')
EXEMPT = {
    'farm/stock/services.py:correct_batch': 'what a batch says of itself (its supplier, strain, year class): no day, no unit; it is '
                                            'asked of its sealed manager after its lock (a batch with no line the '
                                            'person reads does not exist for them)',
    'farm/health/services.py:_void_for': 'the void half of a treatment entered again corrected: `record_treatment` has asked '
                                         'the guard of the record it voids before (`_in_place_of`, which locks it), and '
                                         'nobody else calls it',
    'farm/health/services.py:lift_floor': 'a withdrawal floor read through its sealed manager first (one the person '
                                          'may not read does not exist for them); it writes no record of a day',
    'farm/health/services.py:acknowledge_inside': 'harvests found inside a withdrawal, read through their sealed manager '
                                                  '(withdrawal.unacknowledged: one the person may not read is not theirs to '
                                                  'answer); it says that they were looked at and writes no record of a day',
    'farm/feeding/assignments.py:save': 'an assignment\'s days span a cell\'s with its batch\'s rows too (a `via` '
                                        'seal, which hidden_places does not answer): today\'s withheld units are '
                                        'refused first (`_refuse_withheld`), and nothing of a day is read before it; '
                                        'the days of a past cell: core-fixes-6 plan S11 (6b; W1 is water only)',
    'farm/water/services.py:record': 'a water sample: part water, a point\'s or a system\'s, dated by a moment on the '
                                     'cell\'s clock; core-fixes-6 plan W1 (the primitive\'s moment form)',
    'farm/water/services.py:record_round': 'water samples of a round: as `record` (plan W1)',
    'farm/water/services.py:void': 'a water sample\'s void: as `record` (plan W1)',
    'farm/water/services.py:backfill_probe_days': 'probe days closed again: part water, as `record` (plan W1)',
    'farm/water/services.py:correct_probe_day': 'a probe day corrected: part water, as `record` (plan W1)',
}


# Crud tabs of records sealed by their unit and their day that write through a service of their own, with why.
ASSIGNMENTS = ('written through farm/feeding/assignments.py `save` (EXEMPT above): today’s withheld units refused '
               'first; the days of a past cell, core-fixes-6 plan S11 (6b)')
# A task or a series lies on a unit or a system (core.sealing.hidden_places answers a unit alone) and is planned work, its
# day ahead as often as not; given to someone who may not see its place is plan W2.
TASKS = ('a task or a series on a unit or a system, dated by its due day or its days: core-fixes-6 plan W2 (6b), with the '
         'primitive’s system form of plan W1')
CRUD_EXEMPT = {
    'farm.resources.feeding_protocol.ProtocolAssignmentResource': ASSIGNMENTS,
    'farm.resources.temperature_profile.ProfileAssignmentResource': ASSIGNMENTS,
    'tasks.resources.TaskResource': TASKS,
    'tasks.resources.TaskSeriesResource': TASKS,
    'sensors.resources.BindingResource': 'a channel bound to a point of a unit or a system from a moment: part water, '
                                         'core-fixes-6 plan W1 (the primitive’s moment and system form)',
}


def _calls(function):
    """[(line, column, owner, name, call)] of every call in `function`, in source order."""
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                owner = func.value.id if isinstance(func.value, ast.Name) else '<expr>'
                found.append((node.lineno, node.col_offset, owner, func.attr, node))
            elif isinstance(func, ast.Name):
                found.append((node.lineno, node.col_offset, '', func.id, node))
    return sorted(found, key=lambda item: item[:2])


def _guards(call, owner, name):
    if owner == '' and name in DELEGATES:
        return True
    if owner == '' and name == 'refuse_withheld':
        keywords = {keyword.arg for keyword in call.keywords}
        return 'dated' in keywords or 'written' in keywords or len(call.args) >= 3
    return False


def _reads_the_book(owner, name):
    return owner in BOOK_OWNERS or (owner == '' and name in BOOK_NAMES)


def _functions(path):
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
    return [node for node in tree.body if isinstance(node, ast.FunctionDef)]


def _asks_a_write_right(function):
    return any(owner == 'access' and name == 'require' for _line, _column, owner, name, _call in _calls(function))


class WriteGuardTests(SimpleTestCase):
    def test_every_farm_module_that_asks_a_write_right_is_named(self):
        named = set(WRITE_MODULES) | set(OTHER_MODULES)
        found = {path.relative_to(ROOT).as_posix() for path in (ROOT / 'farm').rglob('*.py')
                 if 'tests' not in path.parts and 'migrations' not in path.parts
                 and 'access.require(' in path.read_text(encoding='utf-8')}
        self.assertEqual(sorted(found - named), [], 'a farm module that asks a write right: in WRITE_MODULES, or in '
                                                    'OTHER_MODULES with why it writes no fish record of a day')
        self.assertEqual(sorted(named - found), [], 'a module named here asks no write right')

    def test_every_write_asks_the_guard_of_its_day_before_it_reads_the_book(self):
        seen = set()
        for path in WRITE_MODULES:
            for function in _functions(path):
                key = f'{path}:{function.name}'
                if not (_asks_a_write_right(function) or function.name in HELPERS.get(path, ())):
                    continue
                seen.add(key)
                if key in EXEMPT:
                    continue
                with self.subTest(write=key):
                    calls = _calls(function)
                    guards = [line for line, _column, owner, name, call in calls if _guards(call, owner, name)]
                    reads = [line for line, _column, owner, name, _call in calls if _reads_the_book(owner, name)]
                    self.assertTrue(guards, f'{key} never asks the guard of its day (refuse_withheld(..., dated=...))')
                    if reads:
                        self.assertLess(min(guards), min(reads), f'{key} reads the book (line {min(reads)}) before '
                                                                 f'it asks the guard (line {min(guards)})')
        self.assertEqual(sorted(set(EXEMPT) - seen), [], 'an exemption names no write')
        self.assertGreaterEqual(len(seen), 25)

    def test_the_guard_finds_a_read_before_it(self):
        """The test's own teeth: a write that reads the book first, and one that never asks, are caught."""
        early = ast.parse('def record(user, unit, day):\n    access.require(user, RECORD)\n'
                          '    book = read.share_on(unit, day)\n    refuse_withheld(user, [unit], dated=(M, day))\n').body[0]
        never = ast.parse('def record(user, unit, day):\n    access.require(user, RECORD)\n'
                          '    refuse_withheld(user, [unit])\n    return book_on(unit, day)\n').body[0]
        for function, guarded in ((early, True), (never, False)):
            calls = _calls(function)
            guards = [line for line, _column, owner, name, call in calls if _guards(call, owner, name)]
            reads = [line for line, _column, owner, name, _call in calls if _reads_the_book(owner, name)]
            self.assertEqual(bool(guards), guarded)
            self.assertTrue(reads)
            if guards:
                self.assertGreater(min(guards), min(reads))

    def test_every_crud_tab_of_a_record_sealed_by_its_unit_and_day_asks_the_guard(self):
        from core import sealing
        from core.crud import Resource
        seen = set()
        for tab in Resource.registry:
            seal = sealing.seal_of(tab.model)
            if seal is None or not seal.filters or not seal.unit or seal.day is None:
                continue
            key = f'{tab.__module__}.{tab.__name__}'
            seen.add(key)
            if key in CRUD_EXEMPT:
                continue
            with self.subTest(tab=key):
                clean = tab.form_class.__dict__.get('clean')
                self.assertIsNotNone(clean, f'{key}: its form has no clean of its own to ask the guard in')
                function = ast.parse(textwrap.dedent(inspect.getsource(clean))).body[0]
                asked = [call for _line, _column, owner, name, call in _calls(function)
                         if name == 'refuse_withheld' and 'dated' in {keyword.arg for keyword in call.keywords}]
                self.assertTrue(asked, f'{key}: its form never asks the guard of its day (refuse_withheld(..., dated=...))')
                self.assertIn('editor=request.user', inspect.getsource(tab.form),
                              f'{key}: the tab does not hand its form the person writing')
        self.assertEqual(sorted(set(CRUD_EXEMPT) - seen), [], 'an exemption names no such tab')
        self.assertGreaterEqual(len(seen), 4)
