"""Every test that is written is a test that runs. The runner says nothing of one it does not find: a decorator that made a
function of its class (two classes of the sea sites' rules had never run, here or on GitHub, 28.12.2026), or a second class or
method of the same name, which takes the first one's place."""
import ast
from collections import Counter
from importlib import import_module

from django.test import SimpleTestCase

from .tests_simple_db import test_classes


def _methods(node):
    return [item.name for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
            and item.name.startswith('test')]


def names_twice(classes):
    """{(module, name)} of the test classes and methods a later one of the same name hides."""
    found = {(module, f'{node.name}.{name}') for module, node in classes
             for name, count in Counter(_methods(node)).items() if count > 1}
    of_the_module = Counter((module, node.name) for module, node in classes if _methods(node) and not node.col_offset)
    return found | {place for place, count in of_the_module.items() if count > 1}


class EveryTestIsFoundTests(SimpleTestCase):
    def test_a_decorated_class_of_tests_is_still_a_class(self):
        lost = [f'{module}: {node.name}' for module, node in test_classes()
                if node.decorator_list and _methods(node) and not node.col_offset
                and not isinstance(getattr(import_module(module[:-3].replace('/', '.')), node.name, None), type)]
        self.assertEqual(lost, [], 'The runner finds no test in these: their decorator does not give the class back.')

    def test_no_test_hides_another_of_its_name(self):
        self.assertEqual(names_twice(list(test_classes())), set())

    def test_one_that_does_is_seen(self):
        tree = ast.parse('\n'.join(('class A(TestCase):', '    def test_x(self): pass', '    def test_x(self): pass',
                                    'class B(TestCase):', '    def test_y(self): pass',
                                    'class B(TestCase):', '    def test_z(self): pass')))
        classes = [('x/tests.py', node) for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
        self.assertEqual(names_twice(classes), {('x/tests.py', 'A.test_x'), ('x/tests.py', 'B')})
