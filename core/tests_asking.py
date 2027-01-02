"""How a form asks (core/asking.py, core.formpayload.arrange and wrong, core.formprops): what stays in sight, what is folded, what
is said of a box. The guard over every form of the tabs: nothing that must be answered is ever folded away empty."""
import ast
from datetime import date

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.postgres.constraints import ExclusionConstraint
from django.db import models
from django.test import RequestFactory, SimpleTestCase, TestCase

from core import asking
from core.crud import Resource, checked_fields, constrained_fields
from core.formpayload import arrange, form_payload, wrong
from core.formprops import dialog_props


class Feeding(forms.Form):
    rare = ('at', 'method', 'notes')
    day = forms.DateField(label='Date', initial=date(2026, 5, 4))
    amount = forms.DecimalField(label='Feed given (kg)', help_text='As given.')
    fish = forms.IntegerField(label='Fish counted (pieces a day)', required=False)
    at = forms.TimeField(label='Time', required=False)
    method = forms.ChoiceField(label='Method', choices=[('hand', 'By hand'), ('machine', 'By machine')], initial='hand')
    notes = forms.CharField(label='Notes', required=False)


def fields_of(payload):
    return {field['name']: field for tab in payload['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}


class WordsTests(SimpleTestCase):
    def test_a_figures_unit_goes_into_its_box_and_only_a_unit_does(self):
        form = Feeding()
        self.assertEqual(asking.unit_of(form['amount']), ('Feed given', 'kg'))
        self.assertEqual(asking.unit_of(form['fish']), ('', ''), 'more than a word: it stays in the name')
        self.assertEqual(asking.unit_of(form['notes']), ('', ''), 'a text has no unit')
        self.assertEqual(fields_of(form_payload(form, action='/'))['amount']['label'], 'Feed given (kg)', 'a screen reader hears it whole')

    def test_a_long_help_gives_its_first_sentence_and_keeps_the_rest_behind_a_press(self):
        rest = 'It is asked when the day has a count; left empty, it is now on the day itself.'
        self.assertEqual(asking.parted(f'On the clock of the site. {rest}'), ('On the clock of the site.', rest))
        self.assertEqual(asking.parted('On the clock of the site. Left empty: now.'), ('On the clock of the site. Left empty: now.', ''))
        short = 'Your own code, e.g. FS-01, as it is painted on the door of the store and said on the telephone.'
        self.assertEqual(asking.parted(f'{short} {rest}'), (short, rest), 'a shortening ends no sentence')
        whole = 'One sentence that goes on ' * 6
        self.assertEqual(asking.parted(f'{whole}. {rest}')[1], '', 'nothing is hidden when its first words would not say what it is about')

    def test_what_a_tick_means_is_never_behind_a_press(self):
        class Ack(forms.Form):
            go_on = forms.BooleanField(help_text='Fish under a withdrawal may not be sold as food. ' * 5)
        self.assertEqual(asking.help_parts(Ack()['go_on'])[1], '')

    def test_nor_is_what_a_form_calls_whole(self):
        help_text = 'Why it was corrected, in a few words. ' + 'The person it is about reads it, and it is kept with the record. ' * 2

        class Corrected(forms.Form):
            whole = ('note',)
            note = forms.CharField(help_text=help_text)
            other = forms.CharField(help_text=help_text)
        form = Corrected()
        self.assertEqual(asking.help_parts(form['note']), (help_text, ''))
        self.assertEqual(asking.help_parts(form['other'])[0], 'Why it was corrected, in a few words.')

    def test_optional_is_said_of_a_box_that_may_stay_empty(self):
        form = Feeding()
        self.assertEqual([bound.name for bound in form if asking.may_be_empty(bound)], ['fish', 'at', 'notes'])

    def test_a_short_list_that_must_be_answered_is_buttons(self):
        class Kinds(forms.Form):
            kind = forms.ChoiceField(choices=[('', 'Choose'), ('a', 'Tank'), ('b', 'Cage')])
            maybe = forms.ChoiceField(choices=[('', 'Not stated'), ('a', 'Tank'), ('b', 'Cage')], required=False)
            many = forms.ChoiceField(choices=[(str(each), f'N-{each}') for each in range(5)])
            long = forms.ChoiceField(choices=[('a', 'A choice of so many words that no button holds it'), ('b', 'B')])
        found = fields_of(form_payload(Kinds(), action='/'))
        self.assertEqual({name for name, field in found.items() if field.get('buttons')}, {'kind'})


class FoldTests(SimpleTestCase):
    def tab(self, form):
        return arrange(form_payload(form, action='/')['tabs'])[0]

    def test_what_is_rare_is_folded_with_its_names_and_a_value_it_starts_with(self):
        more = self.tab(Feeding())['more']
        self.assertEqual((more['label'], more['holds'], more['open']), ('More', 'Time · Method: By hand · Notes', False))

    def test_it_opens_when_something_in_it_is_filled_in_or_wrong(self):
        self.assertTrue(self.tab(Feeding({'day': '04.05.2026', 'amount': '2', 'method': 'hand', 'notes': 'Slow'}))['more']['open'])
        self.assertFalse(self.tab(Feeding({'day': '04.05.2026', 'amount': '2', 'method': 'hand'}))['more']['open'], 'as it began')
        self.assertTrue(self.tab(Feeding({'day': '04.05.2026', 'amount': '2', 'method': 'hand', 'at': '99'}))['more']['open'])

    def test_what_is_wrong_is_counted_and_each_box_named(self):
        form = Feeding({'day': '', 'amount': 'x', 'method': 'hand'})
        fields = [(field, '') for field in fields_of(form_payload(form, action='/')).values()]
        self.assertEqual(wrong(fields), {'said': '2 things to put right:', 'boxes': [
            {'name': 'day', 'label': 'Date'}, {'name': 'amount', 'label': 'Feed given (kg)'}]})
        self.assertIsNone(wrong([(field, '') for field in fields_of(form_payload(Feeding(), action='/')).values()]))

    def test_a_dialogs_rows_are_named_in_what_is_wrong(self):
        class Line(forms.Form):
            lot = forms.CharField(label='Lot')
        rows = forms.formset_factory(Line, min_num=1, extra=0)({'form-TOTAL_FORMS': '2', 'form-INITIAL_FORMS': '0', 'form-0-lot': 'A', 'form-1-lot': ''})
        for form in rows.forms:
            form.empty_permitted = False
        from core.formpanels import grid
        drawn = grid(rows, ['Lot'], lambda row: [[row['lot']]], legend='Lines', empty_text='')
        props = dialog_props(RequestFactory().get('/'), Feeding(), action='/', submit='Save', cancel='/', grid=drawn)
        self.assertEqual(props['wrong']['boxes'], [{'name': 'form-1-lot', 'label': 'Row 2: Lot'}])


class SuggestTests(SimpleTestCase):
    def test_what_is_usual_is_filled_in_and_said(self):
        form = Feeding()
        asking.suggest(form, 'notes', 'As before')
        field = fields_of(form_payload(form, action='/'))['notes']
        self.assertEqual((field['widget']['value'], field['suggested']), ('As before', 'As last time'))

    def test_it_never_goes_over_what_was_said(self):
        for form in (Feeding(initial={'notes': 'Mine'}), Feeding({'notes': ''})):
            asking.suggest(form, 'notes', 'As before')
            field = fields_of(form_payload(form, action='/'))['notes']
            self.assertNotIn('suggested', field)
            self.assertNotEqual(field['widget']['value'], 'As before')


class RemarkTests(SimpleTestCase):
    def test_a_box_gets_all_its_remarks_in_one_call(self):
        """A second `remark` of a box says it anew: of a cage's salmon and its lumpfish, both fed that day, the dialog said the second
        alone. So no function says one of a field it names twice, nor in a loop."""
        twice, found = {}, 0
        for path in sorted(settings.BASE_DIR.glob('*/**/*.py')):
            relative = path.relative_to(settings.BASE_DIR).as_posix()
            if 'node_modules' in relative or 'tests' in relative or 'remark(' not in (text := path.read_text(encoding='utf-8')):
                continue
            for function in (node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.FunctionDef)):
                named = self.named(function)
                looped = [name for loop in ast.walk(function) if isinstance(loop, (ast.For, ast.While)) for name in self.named(loop)]
                found += len(named)
                if again := sorted({name for name in named if named.count(name) > 1} | set(looped)):
                    twice[f'{relative}:{function.name}'] = again
        self.assertEqual(twice, {})
        self.assertGreater(found, 5)

    @staticmethod
    def named(tree):
        return [node.args[1].value for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'remark' and len(node.args) == 3 and isinstance(node.args[1], ast.Constant)]

    def test_what_is_so_of_this_record_ends_the_help_and_is_never_behind_a_press(self):
        form = Feeding()
        form.fields['amount'].help_text = 'As given, in kilograms of what went into the water. ' + 'The store counts it from the same day. ' * 4
        asking.remark(form, 'amount', 'The fish here fast until 12.05.2026.')
        hint, rest = asking.help_parts(form['amount'])
        self.assertIn('The fish here fast until 12.05.2026.', hint)
        self.assertNotIn('fast', rest)
        asking.remark(form, 'amount', 'They eat again.')
        self.assertNotIn('fast', str(form.fields['amount'].help_text), 'a later one stands in its place')


class EveryFormTests(TestCase):
    def test_nothing_that_must_be_answered_is_folded_away_empty(self):
        """Over every tab's new form: a field its form calls rare, or that lies in a group it calls rare, may stay empty or
        starts with a value; and every name it says is a field of it."""
        request = RequestFactory().get('/')
        request.user = get_user_model().objects.create_superuser('asking-admin')
        request.session = {}
        said = 0
        for resource in Resource.registry:
            if resource.form_class is None or not resource.allows('add'):
                continue
            form = resource.form(request)
            rare = list(getattr(form, 'rare', ()))
            self.assertEqual([name for name in rare if name not in resource.form_class.base_fields], [], resource.__name__)
            for _key, _label, names in getattr(form, 'tabs', ()):
                rare += [name for item in names if getattr(item, 'rare', False) for name in item.names]
            for name in rare:
                said += 1
                if name in form.fields:
                    bound = form[name]
                    self.assertFalse(bound.field.required and bound.value() in (None, '', []), f'{resource.__name__}.{name}')
        self.assertGreater(said, 20)

    def test_buttons_with_none_pressed_are_asked_for_as_an_empty_list_is(self):
        """Buttons post nothing until one is pressed, a list posted its empty line: over every tab's new form the server says the
        same of both, and takes no default of the table for an answer nobody gave."""
        request = RequestFactory().get('/')
        request.user = get_user_model().objects.create_superuser('asking-admin')
        request.session = {}
        said = 0
        for resource in Resource.registry:
            if resource.form_class is None or not resource.allows('add'):
                continue
            form = resource.form(request)
            buttons = [name for name, field in fields_of(form_payload(form, action='/')).items() if field.get('buttons')
                       and form[name].value() in (None, '')]                    # one that starts pressed is always sent
            if not buttons:
                continue
            left, empty = (resource.form(request, data, {}).errors for data in ({}, dict.fromkeys(buttons, '')))
            for name in buttons:
                said += 1
                with self.subTest(form=resource.__name__, field=name):
                    self.assertEqual(left.get(name), empty.get(name))
                    self.assertEqual(name in left, form.fields[name].required)
        self.assertGreater(said, 5)

    def test_nor_in_a_form_that_is_no_tabs(self):
        """A dialog's form and its rows' (a feeding, a delivery's line): a name its class calls rare is its own field, and one
        that must be answered starts with a value."""
        def every(cls):
            for each in cls.__subclasses__():
                yield each
                yield from every(each)
        said = 0
        for form in {each for each in every(forms.BaseForm) if not each.__module__.startswith(('django.', 'core.tests'))}:
            if hasattr(form, '_meta') and form._meta.model is None:
                continue                            # a base its tables' own forms fill in
            self.assertEqual([name for name in getattr(form, 'whole', ()) if name not in form.base_fields], [], form.__qualname__)
            for name in getattr(form, 'rare', ()):
                said += 1
                field = form.base_fields.get(name)
                self.assertIsNotNone(field, f'{form.__qualname__}.{name}')
                if not hasattr(form, '_meta'):
                    self.assertFalse(field.required and field.initial in (None, ''), f'{form.__qualname__}.{name}')
        self.assertGreater(said, 40)


class PeriodEndsTests(SimpleTestCase):
    def test_every_period_that_may_not_overlap_has_a_rule_of_its_own_ends(self):
        """The form asks that rule first (core.crud.TabbedForm._broken_ends): the database refuses to compare a period whose end is
        before its start, which would be said as a clash with another row."""
        without, found = [], 0
        for model in apps.get_models():
            checks = [checked_fields(each) for each in model._meta.constraints if isinstance(each, models.CheckConstraint)]
            for constraint in model._meta.constraints:
                if isinstance(constraint, ExclusionConstraint):
                    found += 1
                    names = set(constrained_fields(constraint))
                    if not any(len(read) > 1 and read <= names for read in checks):
                        without.append(f'{model.__name__}: {constraint.name}')
        self.assertEqual(without, [])
        self.assertGreater(found, 5)
