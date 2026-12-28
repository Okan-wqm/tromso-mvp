"""COR-12: the id of a system check names one check. `core.E007` and `core.W006` named two each, so what a refused start or
a release printed led to the wrong paragraph of the README and of docs/ops."""
import ast
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

LEVELS = {'Critical', 'Debug', 'Error', 'Info', 'Warning'}


def ids():
    """{check id: the functions that answer it} over the project's own Python files."""
    found = defaultdict(set)
    for path in Path(settings.BASE_DIR).glob('[a-z]*/**/*.py'):
        relative = path.relative_to(settings.BASE_DIR)
        if 'node_modules' in relative.parts or 'tests' in relative.parts or path.name.startswith('test'):
            continue
        source = path.read_text(encoding='utf-8')
        if 'id=' not in source or 'checks' not in source:
            continue
        for function in ast.walk(ast.parse(source)):
            if not isinstance(function, ast.FunctionDef):
                continue
            for call in ast.walk(function):
                name = getattr(call, 'func', None)
                if isinstance(call, ast.Call) and getattr(name, 'id', getattr(name, 'attr', None)) in LEVELS:
                    for word in call.keywords:
                        if word.arg == 'id' and isinstance(word.value, ast.Constant):
                            found[word.value.value].add(f'{relative}:{function.name}')
    return found


class OneIdOneCheckTests(SimpleTestCase):
    def test_no_id_names_two_checks(self):
        found = ids()
        self.assertGreater(len(found), 25)                 # it does find them: core, sealing, alarms, farm, sensors
        self.assertEqual({name: sorted(checks) for name, checks in found.items() if len(checks) > 1}, {})
