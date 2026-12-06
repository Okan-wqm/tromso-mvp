"""A parameter's precision is said with its number's own grammar (behaviour catalogue 4-G3): "at most 1 decimal" for the
parameters kept to one decimal (temperature, oxygen saturation, CO₂, nitrate, TGP, salinity, turbidity), "at most 2
decimals" for the others, in English and Norwegian (Turkish has one form for both). The four places that say it: a water
limit's refusal and its tab's help (Setup › Reference data › Water limits), and a water sample's refusal of a value and of
a phosphate (farm/water/services.py)."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import translation

from farm.forms.water import WaterLimitForm
from farm.models import WaterLimit
from farm.water import services
from farm.water.parameters import AS_PO4, PHOSPHATE

from .helpers import make_species


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


class DecimalsSaidTests(TestCase):
    def setUp(self):
        self.salmon = make_species()

    def limit_error(self, parameter, value):
        limit = WaterLimit(species=self.salmon, parameter=parameter, warning_high=Decimal(value))
        with self.assertRaises(ValidationError) as caught:
            limit.full_clean()
        return caught.exception.message_dict['warning_high']

    def limit_help(self, parameter):
        return WaterLimitForm(data={'parameter': parameter}).tab_help['limit']

    def test_a_water_limit_says_one_decimal_and_two_decimals(self):
        for language, one, two in (
                ('en', 'At most 1 decimal for this parameter.', 'At most 2 decimals for this parameter.'),
                ('nb', 'Høyst 1 desimal for denne parameteren.', 'Høyst 2 desimaler for denne parameteren.'),
                ('tr', 'Bu parametre için en çok 1 ondalık.', 'Bu parametre için en çok 2 ondalık.')):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(self.limit_error('temperature_c', '16.25'), [one])
                self.assertEqual(self.limit_error('ph', '7.125'), [two])

    def test_the_limit_tabs_help_says_the_parameters_precision(self):
        with translation.override('en'):
            self.assertEqual(self.limit_help('temperature_c'),
                             'Temperature (°C): bounds from -3 to 40, at most 1 decimal.')
            self.assertEqual(self.limit_help('ph'), 'pH (NBS scale): bounds from 2 to 12, at most 2 decimals.')
        with translation.override('nb'):
            self.assertTrue(self.limit_help('temperature_c').endswith('høyst 1 desimal.'))
            self.assertTrue(self.limit_help('ph').endswith('høyst 2 desimaler.'))

    def test_a_water_samples_value_and_phosphate_say_their_precision(self):
        for language, one, two in (('en', 'At most 1 decimal.', 'At most 2 decimals.'),
                                   ('nb', 'Høyst 1 desimal.', 'Høyst 2 desimaler.')):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(services.value_errors({'temperature_c': Decimal('12.25'), 'ph': Decimal('7.125')}),
                                 {'temperature_c': one, 'ph': two})
                with self.assertRaises(ValidationError) as caught:
                    services.as_p({PHOSPHATE: Decimal('0.125')}, AS_PO4)
                self.assertEqual(caught.exception.message_dict[PHOSPHATE], [two])
