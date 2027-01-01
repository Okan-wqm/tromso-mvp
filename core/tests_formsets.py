"""Every list of rows goes through core.formsets: the count a form sends never decides how many rows the server builds
(each reads its choices, is checked and is drawn again, so a thousand of them hold a server thread for half a minute)."""
import ast

from django.conf import settings
from django.forms import BaseFormSet, BaseModelFormSet, CharField, Form
from django.test import SimpleTestCase

from core import formsets

from .modules import is_test_module
from .tests_forms_bounded import PROJECT_APPS

MAKERS = {'formset_factory', 'inlineformset_factory', 'modelformset_factory', 'generic_inlineformset_factory'}


def django_makers(tree):
    """The lines of a module that take one of Django's own formset makers: imported from Django, or reached through one of
    its modules (`forms.formset_factory`)."""
    shared = {name.asname or name.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
              for name in node.names if (node.module, name.name) == ('core', 'formsets')}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or '').startswith('django') \
                and MAKERS & {name.name for name in node.names}:
            yield node.lineno
        elif isinstance(node, ast.Attribute) and node.attr in MAKERS \
                and not (isinstance(node.value, ast.Name) and node.value.id in shared):
            yield node.lineno


def is_the_projects(kind):
    """Whether a form (or one of its bases: Django makes the form of a model's rows itself) is code of the project's own."""
    return any(base.__module__.split('.')[0] in PROJECT_APPS and not is_test_module(base.__module__.replace('.', '/') + '.py')
               for base in kind.__mro__)


def every_formset():
    """The formset classes made for a form of the project (Django gives a made class its `form`)."""
    from core.crud import Resource
    assert Resource.registry                    # every app's forms are read
    todo, found = [BaseFormSet], set()
    while todo:
        made = todo.pop()
        todo += made.__subclasses__()
        if 'form' in vars(made) and is_the_projects(made.form):
            found.add(made)
    return found


def fields_of_a_row(made):
    """How many fields one row sends: its form's, and the two a list of stored rows adds (its key and its parent)."""
    own = sum(len(getattr(field.widget, 'widgets', [field])) for field in made.form.base_fields.values())
    return own + (2 if issubclass(made, BaseModelFormSet) else 0)


class OneFactoryTests(SimpleTestCase):
    def test_no_module_makes_a_list_past_the_shared_factory(self):
        found = []
        for app in PROJECT_APPS:
            for path in sorted((settings.BASE_DIR / app).rglob('*.py')):
                name = path.relative_to(settings.BASE_DIR)
                if is_test_module(name) or name.as_posix() == 'core/formsets.py' or 'migrations' in name.parts:
                    continue
                found += [f'{name.as_posix()}:{line}' for line in django_makers(ast.parse(path.read_text(encoding='utf-8')))]
        self.assertEqual(found, [], 'A list of rows is made by core.formsets (formset_factory, inlineformset_factory).')

    def test_every_list_has_its_limit_and_the_ceiling_that_follows_from_it(self):
        made = every_formset()
        self.assertGreaterEqual(len(made), 24)
        self.assertEqual(sorted(f'{each.form.__module__}.{each.form.__name__}' for each in made
                                if each.absolute_max != each.max_num + formsets.SPARE or not each.validate_max), [])

    def test_a_list_at_its_limit_fits_in_one_request(self):
        """Every row at the limit, the spare ones too, with all of its fields and room for the form around it."""
        room = settings.DATA_UPLOAD_MAX_NUMBER_FIELDS - 100
        self.assertEqual({each.form.__name__: size for each in every_formset()
                          if (size := each.absolute_max * fields_of_a_row(each)) > room}, {})

    def test_the_scan_sees_each_way_in(self):
        for text in ('from django.forms import formset_factory', 'from django.forms.models import inlineformset_factory as f',
                     'from django import forms\nX = forms.modelformset_factory(M)'):
            self.assertEqual(len(list(django_makers(ast.parse(text)))), 1, text)
        self.assertEqual(list(django_makers(ast.parse('from core import formsets\nX = formsets.formset_factory(F, max_num=3)'))), [])


class Line(Form):
    word = CharField()


class CeilingTests(SimpleTestCase):
    Lines = formsets.formset_factory(Line, max_num=3)
    Removable = formsets.formset_factory(Line, max_num=3, can_delete=True)

    def bound(self, made, rows, total=None):
        data = {'form-TOTAL_FORMS': str(len(rows) if total is None else total), 'form-INITIAL_FORMS': '0'}
        for index, row in enumerate(rows):
            data |= {f'form-{index}-{name}': value for name, value in row.items()}
        return made(data)

    def test_a_count_over_the_ceiling_builds_no_more_rows_and_is_refused(self):
        lines = self.bound(self.Lines, [{'word': 'a'}], total=5000)
        self.assertEqual(len(lines.forms), 3 + formsets.SPARE)
        self.assertFalse(lines.is_valid())
        self.assertEqual(lines.non_form_errors(), ['This list has at most 3 rows.'])

    def test_a_count_below_zero_is_refused_and_never_read_as_an_emptied_list(self):
        for counts in ({'form-TOTAL_FORMS': '-1'}, {'form-INITIAL_FORMS': '-1'}):
            with self.subTest(counts=counts):
                lines = self.Lines({'form-TOTAL_FORMS': '1', 'form-INITIAL_FORMS': '0', 'form-0-word': 'a', **counts})
                self.assertFalse(lines.is_valid())
                self.assertIn(next(iter(counts)), lines.non_form_errors()[0])

    def test_a_list_a_little_over_its_limit_is_refused_with_every_row_still_there(self):
        lines = self.bound(self.Lines, [{'word': f'w{n}'} for n in range(5)])
        self.assertFalse(lines.is_valid())
        self.assertEqual([form['word'].value() for form in lines.forms], ['w0', 'w1', 'w2', 'w3', 'w4'])

    def test_rows_added_and_taken_out_again_do_not_count(self):
        rows = [{'word': f'w{n}'} for n in range(3)] + [{'word': '', 'DELETE': 'on'}] * formsets.SPARE
        self.assertTrue(self.bound(self.Removable, rows).is_valid())

    def test_a_list_cannot_name_a_ceiling_of_its_own_or_leave_the_limit_out(self):
        with self.assertRaises(TypeError):
            formsets.formset_factory(Line, max_num=3, absolute_max=5000)
        with self.assertRaises(TypeError):
            formsets.formset_factory(Line)
