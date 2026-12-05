"""The new look's one dialog mechanism (core/dialogs.py): every app's builders are found at start (CoreConfig.ready), each
classic dialog template has one builder and exists, a template is registered once, no module but core/dialogs.py makes
a dialog's props itself (the mechanism is not copied into an app), and no view renders a registered dialog's template
past the mechanism (its new look would never be drawn at that answer)."""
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
    'farm/treatment_void.html', 'farm/lice_form.html', 'farm/lice_void.html', 'farm/health_event_void.html',
    'tasks/task_action.html', 'hr/leave_approve.html', 'hr/leave_reject.html', 'experiments/experiment_start.html',
    'experiments/experiment_copy.html', 'experiments/experiment_amend.html',
    'inventory/dialog.html', 'inventory/void.html', 'messaging/start.html', 'messaging/channel_form.html',
    'messaging/confirm.html', 'reports/close_due.html', 'reports/duty_done.html', 'sensors/device_move.html',
}
MAKES_PROPS = re.compile(r'\bdialog_props\(')
# A template rendered by name (core.crud.render_page, Django's render): a registered dialog's never is.
RENDERED = re.compile(r"\b(?:render_page|render)\(\s*request\s*,\s*'([^']+)'")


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
        """A view that renders a registered dialog's template itself (on a GET, a refused save, a draft) draws the classic
        dialog in the new look at that answer: every answer of a dialog goes through core.dialogs.page."""
        base, past = Path(settings.BASE_DIR).resolve(), []
        for config in apps.get_app_configs():
            path = Path(config.path).resolve()
            if not path.is_relative_to(base):
                continue
            for source in path.rglob('*.py'):
                parts = source.relative_to(base).parts
                if 'tests' in parts or source.name.startswith('test'):
                    continue
                past += [f"{'/'.join(parts)}: {template}" for template in RENDERED.findall(source.read_text(encoding='utf-8'))
                         if template in dialogs.BUILDERS]
        self.assertEqual(past, [])
