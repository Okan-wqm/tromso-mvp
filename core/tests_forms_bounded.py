"""Review 5, R5-6: every model form's number inputs take their bounds from the model (core.crud.BoundedModelForm,
`bounded_inputs`), applied once by the base every model form of the project derives from; no form sets them by hand."""
import copy
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import translation

from .modules import is_test_module

PROJECT_APPS = ('alarms', 'core', 'experiments', 'farm', 'hr', 'inventory', 'knowledge', 'messaging', 'monitoring',
                'reports', 'sensors', 'tasks')


def bounds(form, name):
    attrs = form.fields[name].widget.attrs
    return (attrs.get('min'), attrs.get('max'))


class BoundedFormsTests(SimpleTestCase):
    def test_every_model_form_of_the_project_derives_from_the_bounded_base(self):
        from core.crud import BoundedModelForm
        from core.datamap import all_model_forms
        found = sorted(f'{form.__module__}.{form.__qualname__}' for form in all_model_forms()
                       if form.__module__.split('.')[0] in PROJECT_APPS
                       and not is_test_module(form.__module__.replace('.', '/') + '.py')
                       and issubclass(form, forms.ModelForm) and not issubclass(form, BoundedModelForm))
        self.assertEqual(found, [], 'A model form of the project derives from core.crud.BoundedModelForm (or TabbedForm).')

    def test_the_inputs_say_the_models_bounds(self):
        from farm.forms.health import MedicineWithdrawalForm
        from farm.models.health import MAX_WITHDRAWAL_DAYS
        from farm.forms.site import SiteForm
        from monitoring.forms import MonitorBoardForm
        withdrawal = MedicineWithdrawalForm()
        self.assertEqual(bounds(withdrawal, 'days'), (0, MAX_WITHDRAWAL_DAYS))
        self.assertEqual(bounds(withdrawal, 'degree_days'), (None, None))      # a localised decimal typed as text
        board = MonitorBoardForm()
        self.assertEqual(bounds(board, 'refresh_seconds'), (10, 600))
        self.assertEqual(bounds(board, 'screen_inches'), ('10', '150'))         # a decimal's bounds as text
        self.assertEqual(bounds(board, 'distance_m'), ('0.5', '20'))
        self.assertEqual(board.fields['distance_m'].widget.attrs.get('step'), '0.1')
        self.assertEqual(bounds(SiteForm(), 'lokalitetsnummer'), (10000, 99999))

    def test_a_figure_its_column_refuses_never_reaches_a_forms_own_rules(self):
        """A draft trial of thirty digits' days: the last day was worked out before the record was checked."""
        from monitoring.forms import MonitorBoardForm
        for form, name, most in ((MonitorBoardForm(), 'refresh_seconds', 600), (MonitorBoardForm(), 'screen_inches', 150)):
            with self.subTest(field=name):
                self.assertRaises(ValidationError, form.fields[name].clean, str(most + 1))
                form.fields[name].clean(str(most))


def below_nought(model, name):
    """Whether the column may hold a value below 0: its lowest value is, or it has none and no check of the table refuses one
    (a CheckConstraint read condition by condition: one that says the column is at least, or over, a number from 0 on)."""
    from django.core.validators import MinValueValidator
    from django.db import connection
    from django.db.models import CheckConstraint, Q
    column = model._meta.get_field(name)
    if column.get_internal_type().startswith('Positive'):
        return False
    storable = connection.ops.integer_field_ranges.get(column.get_internal_type(), ())
    lowest = [validator.limit_value for validator in column.validators
              if isinstance(validator, MinValueValidator) and not callable(validator.limit_value) and validator.limit_value not in storable]
    if lowest:
        return max(lowest) < 0

    def says(part):
        """Whether a condition lets no value below 0 through: any of its parts joined by AND, each of those joined by OR."""
        if isinstance(part, Q):
            return not part.negated and (all if part.connector == Q.OR else any)(says(each) for each in part.children)
        if not isinstance(part, tuple):
            return False
        lookup, value = part
        return (lookup, value) == (f'{name}__isnull', True) or (
            lookup in (f'{name}__gte', f'{name}__gt') and not hasattr(value, 'resolve_expression') and value >= 0)
    return not any(isinstance(item, CheckConstraint) and isinstance(item.condition, Q) and says(item.condition)
                   for item in model._meta.constraints)


class SignKeyTests(SimpleTestCase):
    """A box that takes a value below 0 has the ± button (core.numbers.SIGN, FBK-4: the decimal keypad of a telephone may have
    no minus), and no box that refuses one has it."""

    # a limit's bounds are marked by the parameter chosen (the test below)
    BY_CHOICE = {('WaterLimitForm', bound) for bound in ('critical_low', 'warning_low', 'warning_high', 'critical_high')}

    # refused by the record's own clean, or by a check against another column (a pH window's end over its start)
    REFUSED_IN_CLEAN = {('SiteForm', 'area_m2'), ('SiteForm', 'water_capacity_m3'), ('SiteForm', 'max_biomass_kg'),
                        ('PhWindowScaleForm', 'ph_high')}

    def test_every_box_of_a_record_that_may_be_below_nought_has_it_and_no_other(self):
        from core.crud import bounded_inputs
        from core.datamap import all_model_forms
        wrong, marked = [], []
        for form in all_model_forms():
            if form.__module__.split('.')[0] not in PROJECT_APPS or is_test_module(form.__module__.replace('.', '/') + '.py'):
                continue
            made = form.__new__(form)                       # its boxes as it is made, whatever its own __init__ asks for
            made.fields = copy.deepcopy(form.base_fields)
            bounded_inputs(made)
            for name, field in made.fields.items():
                if not isinstance(field, forms.IntegerField) or name in form.declared_fields or field.widget.is_hidden \
                        or (form.__name__, name) in self.BY_CHOICE | self.REFUSED_IN_CLEAN:
                    continue
                signed = 'data-sign' in field.widget.attrs
                marked += [name] if signed else []
                if signed != below_nought(form._meta.model, name):
                    wrong.append(f'{form.__module__}.{form.__name__}.{name}: {"a" if signed else "no"} button')
        self.assertEqual(wrong, [], 'forms.TextInput(attrs={"inputmode": "decimal", **core.numbers.SIGN}) on a box whose record '
                                    'may hold a value below 0; none on one that refuses it.')
        self.assertLessEqual({'latitude', 'longitude', 'days', 'temperature_c', 'unit_offset', 'range_min', 'threshold', 'offset'},
                             set(marked))

    def test_a_field_with_a_lowest_value_below_nought_has_it_by_itself(self):
        from core.schema import Schema
        from farm.forms.water import value_field
        from farm.water import parameters
        for lowest, marked in ((-3, True), (Decimal('-0.5'), True), (0, False), (None, False)):
            for box in (forms.TextInput, forms.NumberInput):
                field = forms.DecimalField(min_value=lowest, widget=box(attrs={'inputmode': 'decimal'}))
                self.assertEqual('data-sign' in field.widget.attrs, marked, (lowest, box))
        self.assertNotIn('data-sign', forms.DecimalField(min_value=-3, widget=forms.HiddenInput).widget.attrs)
        self.assertEqual({code for code in parameters.BY_CODE if 'data-sign' in value_field(parameters.get(code)).widget.attrs},
                         {'temperature_c'})
        made = Schema({'fields': [{'name': 'coldest', 'label': 'Name', 'type': 'number'},
                                  {'name': 'power', 'label': 'Name', 'type': 'number', 'min': 0}]}).form_fields()
        self.assertEqual(['data-sign' in made[name].widget.attrs for name in ('coldest', 'power')], [True, False])

    def test_its_spoken_name_is_read_in_the_pages_language(self):
        """The name is translated when the box is drawn, not once when the form was made (core.test_catalogs holds the words)."""
        from unittest import mock
        field = forms.DecimalField(min_value=-3)
        with mock.patch.object(translation._trans, 'gettext', lambda text: f'{translation.get_language()}: {text}'), \
                translation.override('tr'):
            self.assertIn('data-sign="tr: Change the sign (+/−)"', field.widget.render('t', None))
