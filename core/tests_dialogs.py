"""The new look's one dialog mechanism (core/dialogs.py): every app's builders are found at start (CoreConfig.ready), each
classic dialog template has one builder and exists, a template is registered once, no module but core/dialogs.py makes
a dialog's props itself (the mechanism is not copied into an app), and no view renders a registered dialog's template
past the mechanism (its new look would never be drawn at that answer)."""
import ast
import re
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import get_template
from django.test import SimpleTestCase

from core import dialogs

# The classic dialogs the new look draws with the island, by app (farm/dialogs.py, tasks/, hr/, experiments/, and the
# store's, Messages', Regulatory reports' and Sensors' dialogs.py).
DRAWN = {
    'farm/stock_operation.html', 'farm/stock_input.html', 'farm/stock_batch.html', 'farm/stock_void.html',
    'farm/feeding_form.html', 'farm/feeding_void.html', 'farm/treatment_form.html', 'farm/treatment_last_day.html',
    'farm/treatment_void.html', 'farm/treatment_paperwork.html', 'farm/lice_form.html', 'farm/lice_void.html',
    'farm/treatment_effect.html', 'farm/treatment_copy.html', 'farm/withdrawal_case.html',
    'farm/health_event_void.html', 'farm/temperature_day_again.html', 'farm/floor_lift.html', 'farm/water_record.html', 'farm/water_void.html',
    'messaging/rename.html', 'tasks/task_action.html', 'hr/holiday_norway.html', 'hr/leave_approve.html', 'hr/leave_reject.html', 'hr/leave_cancel.html',
    'hr/roster_copy.html', 'hr/clock_out_given.html',
    'experiments/experiment_start.html', 'experiments/experiment_copy.html', 'experiments/experiment_amend.html', 'experiments/experiment_end.html',
    'inventory/dialog.html', 'inventory/void.html', 'messaging/start.html', 'messaging/channel_form.html',
    'messaging/confirm.html', 'reports/close_due.html', 'reports/duty_done.html', 'sensors/device_move.html',
}
MAKES_PROPS = re.compile(r'\bdialog_props\(')
# A registered dialog's template named on purpose where it is drawn classic whatever the look, with why.
ON_PURPOSE = {
    ('core/layout_pages.py', 'hr/leave_approve.html'): "the classic dialog's layout fixture (frontend/test/pages/approve.html)",
}


def _name(func):
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''


def _hands_to_page(node, names):
    """Whether `node` calls core.dialogs.page with one of `names` (a parameter, `self.template`) among its arguments."""
    return any(isinstance(call, ast.Call) and _name(call.func) == 'page'
               and any(ast.unparse(arg) in names for arg in [*call.args, *(each.value for each in call.keywords)])
               for call in ast.walk(node))


def past_the_mechanism(path, source):
    """The registered dialogs' templates `source` names anywhere but where core.dialogs draws them: as page's or
    register's argument, as the argument of a function of the module that hands it to page (messaging's _refused, HR's
    _decision), or as a class's attribute its own code hands to page (`self.template`). Any other use (render_page,
    render, a wrapper of another module such as farm.stock.views._refused, a constant) draws the classic dialog in the
    new look at that answer."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in dialogs.BUILDERS):
            continue
        parent = parents.get(node)
        call = parents.get(parent) if isinstance(parent, ast.keyword) else parent
        if isinstance(call, ast.Call) and node is not call.func:
            name = _name(call.func)
            own = functions.get(name)
            if name in ('page', 'register') or (own is not None and _hands_to_page(own, {arg.arg for arg in own.args.args})):
                continue
        elif isinstance(parent, ast.Assign) and isinstance(parents.get(parent), ast.ClassDef):
            if _hands_to_page(parents[parent], {f'self.{target.id}' for target in parent.targets
                                                if isinstance(target, ast.Name)}):
                continue
        if (path, node.value) not in ON_PURPOSE:
            found.append(f'{path}:{node.lineno}: {node.value}')
    return found


class DialogMechanismTests(SimpleTestCase):
    def test_every_apps_builders_are_found_at_start_and_their_templates_exist(self):
        self.assertEqual(set(dialogs.BUILDERS), DRAWN)
        for template in dialogs.BUILDERS:
            get_template(template)

    def test_a_template_has_one_builder(self):
        with self.assertRaises(ImproperlyConfigured):
            dialogs.register('tasks/task_action.html')(lambda request, context: None)

    def test_a_form_with_a_widget_the_island_does_not_draw_keeps_the_classic_dialog_before_any_builder(self):
        from unittest import mock

        from django import forms
        from django.http import HttpResponse
        from django.test import RequestFactory

        class Odd(forms.Widget):
            template_name = 'django/forms/widgets/text.html'

        class OddForm(forms.Form):
            note = forms.CharField(widget=Odd)
        asked = []
        request = RequestFactory().get('/dialog/')
        request.COOKIES['ui'] = 'next'
        with mock.patch.dict(dialogs.BUILDERS, {'test/odd.html': lambda request, context: asked.append(1) or {}}), \
                mock.patch.object(dialogs, 'render_page', side_effect=lambda request, template, context: HttpResponse(template)):
            answer = dialogs.page(request, 'test/odd.html', {'form': OddForm()})
        self.assertEqual((answer.content.decode(), asked), ('test/odd.html', []))

    def test_no_module_but_core_dialogs_makes_a_dialogs_props(self):
        base, made = Path(settings.BASE_DIR).resolve(), []
        for config in apps.get_app_configs():
            path = Path(config.path).resolve()
            if not path.is_relative_to(base):
                continue
            for source in path.rglob('*.py'):
                parts = source.relative_to(base).parts
                if 'tests' in parts or source.name.startswith('test'):
                    continue
                if MAKES_PROPS.search(source.read_text(encoding='utf-8')):
                    made.append('/'.join(parts))
        self.assertEqual(sorted(made), ['core/dialogs.py', 'core/formprops.py'])

    def test_no_view_renders_a_dialogs_template_past_the_mechanism(self):
        """A view that renders a registered dialog's template itself (on a GET, a refused save, a draft), by any call or
        wrapper but core.dialogs.page's own, draws the classic dialog in the new look at that answer: every answer of a
        dialog goes through core.dialogs.page (review L1: the `_refused(request, '…')` pattern this branch took away)."""
        base, past = Path(settings.BASE_DIR).resolve(), []
        for config in apps.get_app_configs():
            path = Path(config.path).resolve()
            if not path.is_relative_to(base):
                continue
            for source in path.rglob('*.py'):
                parts = source.relative_to(base).parts
                if 'tests' in parts or source.name.startswith('test') or 'migrations' in parts:
                    continue
                past += past_the_mechanism('/'.join(parts), source.read_text(encoding='utf-8'))
        self.assertEqual(past, [])
        for (module, template), why in ON_PURPOSE.items():
            self.assertIn(template, (Path(settings.BASE_DIR) / module).read_text(encoding='utf-8'), why)

    def test_the_guard_sees_each_way_past_the_mechanism(self):
        """What the guard counts (each case a registered template): a wrapper of another module, render_page, Django's
        render with double quotes, a constant; and what it lets be: page, register, a function or a class of the module
        that hands the template to page."""
        template = 'tasks/task_action.html'
        past = [
            "from farm.stock.views import _refused\n"
            f"def view(request):\n    return _refused(request, '{template}', {{}})\n",
            f"def view(request):\n    return render_page(request, '{template}', {{}})\n",
            f'def view(self):\n    return render(self.request, "{template}", {{}})\n',
            f"TEMPLATE = '{template}'\n",
        ]
        drawn = [
            f"def view(request):\n    return dialogs.page(request, '{template}', {{}}, refused=True)\n",
            f"@register('{template}')\ndef build(request, context):\n    return None\n",
            "def _refused(request, template, context):\n    return dialogs.page(request, template, context, refused=True)\n"
            f"def view(request):\n    return _refused(request, '{template}', {{}})\n",
            f"class View:\n    template = '{template}'\n\n    def get(self):\n"
            "        return dialogs.page(self.request, self.template, {})\n",
        ]
        for source in past:
            with self.subTest(past=source):
                self.assertEqual(len(past_the_mechanism('x.py', source)), 1)
        for source in drawn:
            with self.subTest(drawn=source):
                self.assertEqual(past_the_mechanism('x.py', source), [])
