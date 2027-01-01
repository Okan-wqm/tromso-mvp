"""A typed number is read the way the page's language writes it, or refused in words; never guessed (core/numbers.py;
audit STK-1, UI-1, UI-17: a Turkish page writes a thousand fish as 1.000, and 1.000 typed so was stored as 1 fish). Held
for every number field of every form of the project, found by a walk, so a new form cannot miss it: what is typed, what
the product itself writes into the box (which must read back to the same number in every language and both looks), and
that no other code reads a typed number."""
import ast
import copy
import importlib
import pkgutil
import re
from datetime import date
from decimal import Decimal as D
from html import unescape
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import QueryDict
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import translation

from .crud import Resource
from .formpayload import field_payload
from .modules import is_test_module
from .numbers import from_address, read_decimal, read_whole
from .query import starting
from .tests_date_inputs import all_subclasses
from .tests_forms_bounded import PROJECT_APPS

LANGUAGES = ('en', 'nb', 'tr')
NBSP, NARROW = '\u00a0', '\u202f'


def read(reader, text):
    """What `reader` makes of `text`: the number, or the refusal's code."""
    try:
        return reader(text)
    except ValidationError as error:
        return error.code


def said(reader, text):
    try:
        reader(text)
    except ValidationError as error:
        return error.messages[0]
    return None


class ReaderTests(SimpleTestCase):
    def check(self, reader, expected):
        for language, cases in expected.items():
            for text, number in cases.items():
                with self.subTest(language=language, text=text), translation.override(language):
                    self.assertEqual(read(reader, text), number)

    def test_a_whole_number_takes_the_languages_own_thousands_and_no_other_separator(self):
        everywhere = {'1000': 1000, ' 42 ': 42, '0': 0, '-3': -3, '+3': 3, '007': 7, '1.5': 'invalid', '1,5': 'invalid',
                      '10.00': 'invalid', '5.0': 'invalid', '1e3': 'invalid', '1_000': 'invalid', '٣': 'invalid', 'x': 'invalid',
                      '-': 'invalid', '- 3': 'invalid', '9' * 5000: 'invalid', "1'000": 'separator'}
        self.check(read_whole, {
            'tr': {**everywhere, '1.000': 1000, '12.345.678': 12345678, '-1.000': -1000, '1,000': 'separator',
                   '1 000': 'separator', '1.00.000': 'invalid', '1000.000': 'invalid', '0.500': 'separator',
                   '1.000,5': 'invalid', '1.000,0': 'invalid', '1.234,567': 'separator'},
            'nb': {**everywhere, '1 000': 1000, f'1{NBSP}000': 1000, f'12{NARROW}345 678': 12345678, '1.000': 'separator',
                   '1,000': 'separator', '10 00': 'invalid', '1  000': 'invalid'},
            'en': {**everywhere, '1,000': 1000, '12,345,678': 12345678, '1.000': 'separator', '1 000': 'separator',
                   '1,00': 'invalid', '1,000.0': 'invalid'}})

    def test_a_decimal_takes_the_languages_signs_and_refuses_what_reads_two_ways(self):
        everywhere = {'4200': D('4200'), '0': D(0), '12.5': D('12.5'), '-2.5': D('-2.5'), '.5': D('0.5'), '5.': D(5),
                      '0.500': D('0.500'), '0.001': D('0.001'), '4.25': D('4.25'), '4.2000': D('4.2'), '1234.500': D('1234.5'),
                      '1e3': D(1000), '2.5E-3': D('0.0025'), 'x': 'invalid', '-': 'invalid', ',': 'invalid', 'nan': 'invalid',
                      'Infinity': 'invalid', '1_000': 'invalid', '٤': 'invalid', '1.2.3': 'separator', '--1': 'invalid'}
        self.check(read_decimal, {
            'tr': {**everywhere, '4,2': D('4.2'), '4,200': D('4.2'), ',5': D('0.5'), '5,': D(5), '1.234,5': D('1234.5'),
                   '1.234.567': D('1234567'), '1.234.567,89': D('1234567.89'), '-1.234,5': D('-1234.5'), '4.200': 'ambiguous',
                   '-4.200': 'ambiguous', '225.000': 'ambiguous', '1,234.5': 'separator', '1 234,5': 'separator',
                   '1234.567,8': 'separator', '1.234,': 'separator', '0.123,4': 'separator'},
            'nb': {**everywhere, '4,2': D('4.2'), '4,200': D('4.2'), '1 234,5': D('1234.5'), f'1{NBSP}234,5': D('1234.5'),
                   f'1{NARROW}234,5': D('1234.5'), '1 234': D('1234'), '4.200': 'ambiguous', '1.234,5': 'separator',
                   '1.234.567': 'separator', '12 34,5': 'separator'},
            'en': {**everywhere, '4.200': D('4.2'), '1,234.5': D('1234.5'), '1,234,567': D('1234567'), '1,234': 'ambiguous',
                   '7,5': 'separator', '1.234,5': 'separator', '1 234.5': 'separator'}})

    def test_the_minus_the_pages_print_is_a_minus(self):
        """FBK-5: −5, copied from a page (U+2212), was "Enter a number."; the keyboard's - and it read the same everywhere."""
        from farm.templatetags.stock import signed
        for language, decimal in (('en', '−1.5'), ('nb', '−1,5'), ('tr', '−1,5')):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual((read(read_whole, '−5'), read(read_whole, ' −5 '), read(read_decimal, '−5'),
                                  read(read_decimal, decimal)), (-5, -5, -5, D('-1.5')))
                self.assertEqual(read(read_decimal, signed(-12)), -12)                  # as a page writes it
        for text in ('−', '−−5', '5−', '-−5', '5−3'):
            self.assertEqual((read(read_whole, text), read(read_decimal, text)), ('invalid', 'invalid'), text)

    def test_the_refusals_say_how_to_write_it(self):
        for language, reader, text, words in (
                ('en', read_decimal, '1,250', '“1,250” can be read two ways: write 1250 or 1.25.'),
                ('en', read_decimal, '-7,000', '“-7,000” can be read two ways: write -7000 or -7.'),
                ('en', read_decimal, '7,5', '“7,5” is not how this page writes a number: write it like 1234.5 or 1,234.5.'),
                ('en', read_whole, '1.000', '“1.000” is not how this page writes a number: write it like 1000 or 1,000.'),
                ('en', read_whole, '7.5', 'Enter a whole number.'), ('en', read_decimal, 'x', 'Enter a number.')):
            with self.subTest(text=text), translation.override(language):
                self.assertEqual(said(reader, text), words)
        with translation.override('tr'):                    # whatever the words, the numbers are the page's own
            self.assertRegex(said(read_decimal, '4.200'), r'“4\.200”.*\b4200\b.*\b4,2\b')
            self.assertRegex(said(read_whole, '1,000'), r'“1,000”.*\b1000\b.*\b1\.000\b')

    def test_a_long_text_is_refused_at_once(self):
        for text in ('1' * 200_000 + 'x', '., ' * 100_000, 'e1' * 100_000, '1.000' * 60_000):
            for reader in (read_whole, read_decimal):
                self.assertIn(read(reader, text), ('invalid', 'separator'))

    def test_an_addresss_number_is_a_machines(self):
        for language in LANGUAGES:
            with translation.override(language):
                self.assertEqual([from_address(text) for text in ('225.000', '1000', '-0.5', '1,5', '1 000', '1e3', '', 'x', None)],
                                 [D('225'), D(1000), D('-0.5'), None, None, None, None, None, None])

    def test_a_link_starts_a_form_with_the_numbers_and_the_days_it_names(self):
        class Form(forms.Form):
            count, kg = forms.IntegerField(), forms.DecimalField(decimal_places=3)
            day, note = forms.DateField(), forms.CharField()
        given = QueryDict('count=1200&kg=225.000&day=2026-11-06&note=1.000&other=1')
        self.assertEqual(starting(Form, given, ('count', 'kg', 'day', 'note')),
                         {'count': D(1200), 'kg': D(225), 'day': date(2026, 11, 6), 'note': '1.000'})
        self.assertEqual(starting(Form, QueryDict('count=x&kg=1,5&day=9999-99-99&note='), ('count', 'kg', 'day', 'note')), {})


def import_every_module():
    for app in PROJECT_APPS:                                   # a form may live in any module of any app
        package = importlib.import_module(app)
        for info in pkgutil.walk_packages(package.__path__, f'{app}.'):
            if not re.search(r'\.(tests?\w*|test_\w+|migrations|management)(\.|$)', info.name):
                importlib.import_module(info.name)


def whole(field):
    return not isinstance(field, (forms.DecimalField, forms.FloatField))


def declared_fields():
    """(where, field) of every number field the project's form classes declare."""
    import_every_module()
    for form in dict.fromkeys(all_subclasses(forms.BaseForm)):
        if form.__module__.split('.')[0] in PROJECT_APPS and not is_test_module(form.__module__.replace('.', '/') + '.py'):
            for name, field in getattr(form, 'base_fields', {}).items():
                if isinstance(field, forms.IntegerField):
                    yield f'{form.__module__}.{form.__qualname__}.{name}', field


def fields_made_at_run_time():
    """(where, field) of the number fields a form makes for itself: the calculator's doses, a water sample's values, a
    feeding table's columns, an experiment's factors, an equipment type's specifications."""
    from experiments.forms import GroupRowForm
    from experiments.models import FactorKind
    from farm.forms.feeding_protocol import BandRowForm
    from farm.forms.water import MEASURED, CalculatorForm, value_field

    from .schema import Schema
    schema = Schema({'fields': [{'name': 'flow', 'label': 'Flow', 'type': 'number'},
                                {'name': 'holes', 'label': 'Holes', 'type': 'number', 'integer': True}]})
    made = {'dose': CalculatorForm().fields, 'column': BandRowForm(columns=[D('12.0')]).fields,
            'factor': GroupRowForm(columns=[{'index': 1, 'name': 'Salt', 'kind': FactorKind.OTHER}]).fields,
            'specification': schema.form_fields(),
            'water value': {parameter.code: value_field(parameter) for parameter in MEASURED}}
    for where, fields in made.items():
        for name, field in fields.items():
            if isinstance(field, forms.IntegerField):
                yield f'{where} {name}', field


def form_of(field):
    """A form whose only box is `field`."""
    return type('One', (forms.Form,), {'box': copy.deepcopy(field)})


def shown(bound):
    """What a bound field's box shows in the classic markup and in the new look's payload."""
    found = re.search(r'\bvalue="([^"]*)"', str(bound))
    return {'classic': unescape(found[1]) if found else None, 'next': field_payload(bound)['widget']['value']}


# What a stored or worked-out number may be: a quantity over a thousand with its decimals, one kept with three (4.200, which
# a Turkish page must not show as it is stored), a whole thousand, nothing, the smallest step, a negative.
HELD = (D('1234.5'), D('4.2'), D('4.200'), D('1000'), D('1000.000'), D('0'), D('0.001'), D('-1234.567'), D('1234567.8901'),
        1000, 4.2, 1234.5, 0.001)


class EveryFormTests(TestCase):
    """Every number field of every form of the project."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser('typist', 'typist@example.com', 'x')

    def fields(self):
        return [*declared_fields(), *fields_made_at_run_time()]

    def test_each_reads_the_languages_own_way_and_refuses_what_reads_two_ways(self):
        typed = {'en': ('1,234', None, '1,234.5'), 'nb': ('1 234', '4.200', '1 234,5'), 'tr': ('1.234', '4.200', '1.234,5')}
        wholes = decimals = 0
        for where, field in self.fields():
            for language, (thousands, two_ways, with_decimals) in typed.items():
                with self.subTest(field=where, language=language), translation.override(language):
                    if whole(field):
                        self.assertEqual(field.to_python(thousands), 1234)
                        self.assertEqual(read(field.to_python, '1.000' if language != 'tr' else '1,000'), 'separator')
                        wholes += 1
                    else:
                        self.assertEqual(float(field.to_python(with_decimals)), 1234.5)
                        self.assertEqual(read(field.to_python, two_ways or '1,234'), 'ambiguous')
                        self.assertEqual(float(field.to_python('0.500')), 0.5)
                        decimals += 1
        self.assertGreater(wholes, 3 * 100)                    # the walk found them: 161 and 130 when this was written
        self.assertGreater(decimals, 3 * 120)

    def test_what_the_product_puts_into_a_box_reads_back_to_the_same_number(self):
        for where, field in self.fields():
            one = form_of(field)
            held = [value for value in HELD if not whole(field) or value == int(value)]
            for language in LANGUAGES:
                with translation.override(language):
                    for value in held:
                        for look, text in shown(one(initial={'box': value})['box']).items():
                            with self.subTest(field=where, value=value, language=language, look=look):
                                self.assertEqual(D(str(field.to_python(text))), D(str(value)), text)

    def test_what_was_typed_is_shown_again_as_it_was_typed(self):
        """A refused save and a draft: the text the person wrote, never reinterpreted."""
        for where, field in self.fields():
            one = form_of(field)
            for language, text in (('tr', '4.200'), ('nb', '1 000'), ('en', '1,250'), ('tr', 'x')):
                with self.subTest(field=where, text=text), translation.override(language):
                    self.assertEqual(shown(one({'box': text})['box']), {'classic': text, 'next': text})

    def test_no_box_is_the_browsers_own_number_box(self):
        """type="number" throws away a sign it does not know before the page sends it (1,5 is sent as 15)."""
        request = RequestFactory().get('/')
        request.user, request.session = self.user, {}
        found = [where for where, field in self.fields() if field.widget.input_type == 'number' or not field.widget.is_localized]
        for resource in Resource.registry:
            if resource.form_class is not None and resource.allows('add'):
                found += [f'{resource.__name__}.{name}' for name, field in resource.form(request).fields.items()
                          if isinstance(field, forms.IntegerField)
                          and (field.widget.input_type == 'number' or not field.widget.is_localized)]
        for path in sorted(Path(settings.BASE_DIR, 'templates').rglob('*.html')):
            if 'type="number"' in path.read_text(encoding='utf-8'):
                found.append(path.relative_to(settings.BASE_DIR).as_posix())
        self.assertEqual(found, [])


# Where the server turns a request's text into a number without core.numbers, and the rule each has: a machine wrote it (a
# formset's own count, a link's cursor, a hidden total) or it is a list of temperatures inside a bound of -3 to 40.
READS_ITSELF = {
    'experiments/forms.py _posted_total': 'a formset\'s own row count', 'inventory/views.py _posted_rows': 'the same',
    'farm/forms/feeding_protocol.py _drafted_rows': 'the same',
    'farm/forms/feeding_protocol.py parse_temperatures': '"4 8,5 12": a comma or a point, one decimal, inside -3 to 40',
    'sensors/views.py kept_loss_ack': 'the hidden total the page showed',
    'sensors/views.py deffeyes_frames': 'the replay\'s step and cursor, its script\'s own',
}


def reads_of_request_text(tree):
    """The functions in which int(), float() or Decimal() is given a request's text: `request.POST...`, `data.get(...)`."""
    found = set()
    for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
        for call in (node for node in ast.walk(function) if isinstance(node, ast.Call)):
            name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, 'attr', '')
            if name not in ('int', 'float', 'Decimal') or not call.args:
                continue
            text = ast.unparse(call.args[0])
            if re.search(r'\b(GET|POST)\b|\b(data|draft|query|params)\.get\(|\bword\b', text):
                found.add(function.name)
    return found


class OneReaderTests(SimpleTestCase):
    def test_no_other_code_reads_a_typed_number(self):
        found = {f'{path.relative_to(settings.BASE_DIR).as_posix()} {name}'
                 for app in (*PROJECT_APPS, 'config') for path in Path(settings.BASE_DIR, app).rglob('*.py')
                 if not is_test_module(path.relative_to(settings.BASE_DIR)) and 'migrations' not in path.parts
                 for name in reads_of_request_text(ast.parse(path.read_text(encoding='utf-8')))}
        self.assertEqual(found, set(READS_ITSELF))
