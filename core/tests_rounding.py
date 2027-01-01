"""Django's `number_format(value, decimals)` cuts a number off, it does not round it: the company's page said 177.8 days of feed
beside the 177.9 of Storage. A worked-out number is rounded first, by `farm.templatetags.stock.number`; who writes one with
`number_format` itself is named here with why nothing is cut off, or why it is cut on purpose."""
import ast
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.test import SimpleTestCase

from .tests_forms_bounded import PROJECT_APPS

ROUNDED = 'rounded to those decimals first'
STORED = 'a stored value, which its column keeps with no more decimals'
ON_PURPOSE = {
    'core/durations.py:hours_said': ROUNDED,
    'core/numbers.py:said': 'a stored number with every decimal it has',
    'farm/forms/water.py:OxygenInputs._offer': 'the reading of a parameter, which its reader rounds to the parameter’s step',
    'farm/forms/water.py:CalculatorForm._phosphate': 'typed or loaded, with the field’s two decimals at most',
    'farm/forms/water.py:CalculatorForm._ph_scale': 'typed or loaded, with the field’s two decimals at most',
    'farm/handling/fasting.py:hours_text': 'hours without food, cut: 71.96 h is not yet the 72 h of the rule',
    'farm/health/withdrawal.py:_plain': STORED,
    'farm/templatetags/stock.py:number': ROUNDED,
    'farm/water/days_page.py:row_of': 'hours covered, cut: 19.96 h is not yet the 20 h a day asks for',
    'farm/water/deffeyes.py:_ph': ROUNDED,
    'farm/water/deffeyes.py:render': ROUNDED,
    'farm/water/degree_days.py:_plain': STORED,
    'farm/water/degree_days.py:degree_days_text': 'degree-days, cut: 55.96 is not yet a withdrawal of 56',
    'farm/water/messages.py:ph_measured': STORED,
    'farm/water/messages.py:ph_stored': STORED,
    'farm/water/messages.py:phosphate_measured': STORED,
    'farm/water/messages.py:phosphate_measured_short': STORED,
    'farm/water/messages.py:rounded': ROUNDED,
    'farm/water/read.py:said_value': 'the reading of a parameter, which its reader rounds to the parameter’s step',
    'farm/water/unusual.py:Far.__call__': STORED,
    'monitoring/models.py:MonitorBoard.clean': 'the farthest distance that works, cut: never one that does not',
    'monitoring/resources.py:MonitorBoardResource.after_commit': STORED,
    'reports/labels.py:shown': 'a figure of a stored report with every decimal it has',
}


def _cutting(node, inside=''):
    """The functions of a file that write a number with decimals by Django's own `number_format`."""
    for child in ast.iter_child_nodes(node):
        name = child.name if isinstance(child, (ast.FunctionDef, ast.ClassDef)) else ''
        if isinstance(child, ast.Call) and getattr(child.func, 'attr', getattr(child.func, 'id', '')) == 'number_format':
            places = child.args[1] if len(child.args) > 1 else next(
                (word.value for word in child.keywords if word.arg == 'decimal_pos'), None)
            if places is not None and not (isinstance(places, ast.Constant) and places.value == 0):
                yield inside
        yield from _cutting(child, '.'.join(filter(None, (inside, name))))


class RoundedNotCutTests(SimpleTestCase):
    def test_a_worked_out_number_is_rounded_before_it_is_written(self):
        root = Path(settings.BASE_DIR)
        paths = [path for app in (*PROJECT_APPS, 'config') for path in (root / app).rglob('*.py')
                 if 'test' not in path.relative_to(root).as_posix() and 'migrations' not in path.parts]
        found = {f'{path.relative_to(root).as_posix()}:{name}' for path in paths for name in _cutting(ast.parse(path.read_text()))}
        self.assertEqual(sorted(found - set(ON_PURPOSE)), [], 'cut off, not rounded: farm.templatetags.stock.number rounds')
        self.assertEqual(sorted(set(ON_PURPOSE) - found), [], 'named here, and no longer there')

    def test_the_companys_page_says_the_days_of_feed_as_storage_does(self):
        from config.company_props import _feed
        from inventory.templatetags.inventory import days
        held = SimpleNamespace(site=SimpleNamespace(pk=uuid4(), name='Nordvik'), item=SimpleNamespace(pk=uuid4()), fed_days=7,
                               on_hand=Decimal('1988.818'), cover_days=Decimal('177.8589'))
        [row] = _feed({'rows': [held], 'low': []})['rows']
        self.assertEqual(row['cover'], '177.9')
        self.assertIn(row['cover'], days(held.cover_days))
