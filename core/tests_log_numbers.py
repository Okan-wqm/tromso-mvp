"""The activity log is stored in English with a point before the decimals and shown in the reader's language: a number of a
number field as that field's pages say it (12.000 kg read as twelve thousand in Turkish: FPG-1), the dates and
the amounts inside the sentences the product writes (FPG-23), the name of a value as its field is named (FPG-9). What is no
number field stays as it was typed, and the stored row stays as it was written."""
import copy
import re

from django.apps import apps
from django.db import models
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.functional import Promise
from django.utils.text import capfirst
from django.utils.translation import gettext

from core import audit, numbers
from core.models import AuditLog
from farm.equipment_types import TYPES
from farm.water.parameters import BY_CODE
from inventory.models import Unit

LANGUAGES = ('en', 'nb', 'tr')


def shown(language, entity_type, label, value):
    """(the name, the new value) an entry holding `value` under `label` says in `language`."""
    entry = AuditLog(user_name='kari', action='create', entity_type=entity_type, entity_id='1', entity_label='x',
                     changes={label: [None, copy.deepcopy(value)]})
    with translation.override(language):
        ((name, _old, new),) = entry.shown_changes()
    assert entry.changes == {label: [None, value]}, 'the stored entry is what was written'
    return name, new


class NumbersOfANumberFieldTests(SimpleTestCase):
    def said(self, entity_type, label, value):
        return tuple(shown(language, entity_type, label, value)[1] for language in LANGUAGES)

    def test_twelve_kilograms_are_not_twelve_thousand(self):
        for stored, expected in (('12.000', ('12', '12', '12')), ('12.500', ('12.5', '12,5', '12,5')),
                                 ('5000.000', ('5,000', '5\xa0000', '5.000')), ('0.400', ('0.4', '0,4', '0,4')),
                                 ('12.375', ('12.375', '12,375', '12,375')), ('-1.5', ('-1.5', '-1,5', '-1,5'))):
            with self.subTest(stored=stored):
                self.assertEqual(self.said('feeding record', 'Feed given (kg)', stored), expected)

    def test_no_decimal_field_of_any_record_is_shown_as_it_is_stored(self):
        """Every decimal field of every model, under the name the log keeps it by: 1234.5 is never read as stored."""
        tried = 0
        with audit.source_language():
            fields = [(str(model._meta.verbose_name), field) for model in apps.get_models() for field in model._meta.fields
                      if isinstance(getattr(field, 'output_field', field), (models.DecimalField, models.FloatField))]
            named = [(kind, field, capfirst(str(field.verbose_name))) for kind, field in fields]     # as audit.snapshot names it
        for kind, field, label in named:
            for language, expected in (('nb', r'1\xa0234,50*'), ('tr', r'1\.234,50*'), ('en', r'1,234\.50*')):
                with self.subTest(field=str(field), language=language):
                    self.assertRegex(shown(language, kind, label, '1234.5')[1], rf'^{expected}$')
                    tried += 1
        self.assertGreater(tried, 300)

    def test_what_is_no_number_field_stays_as_typed(self):
        for kind, label in (('equipment', 'Serial number'), ('equipment', 'Name'), ('inventory operation', 'Reference'),
                            ('batch', 'Code'), ('device', 'Firmware version')):
            with self.subTest(label=label):
                self.assertEqual(self.said(kind, label, '12.000'), ('12.000',) * 3)

    def test_a_whole_number_reads_as_on_the_records_page(self):
        self.assertEqual(self.said('site', 'Number of people', '1200'), ('1200',) * 3)

    def test_a_water_value_keeps_the_decimals_its_pages_say_it_with(self):
        self.assertEqual(self.said('water sample', 'PH (NBS scale)', '7.40'), ('7.40', '7,40', '7,40'))
        self.assertEqual(self.said('water sample', 'Temperature (°C)', '10.0'), ('10.0', '10,0', '10,0'))

    def test_a_field_gone_since_is_judged_by_its_label(self):
        self.assertEqual(self.said('feeding record', 'Given to the fish (kg)', '12.000'), ('12', '12', '12'))
        self.assertEqual(self.said('feeding record', 'Batch of the sack', '12.000'), ('12.000',) * 3)

    def test_a_list_of_values_is_said_value_by_value(self):
        self.assertEqual(self.said('feeding record', 'Feed given (kg)', ['12.000', '0.500']), ('12, 0.5', '12, 0,5', '12, 0,5'))


class SentencesOfTheLogTests(SimpleTestCase):
    def test_the_dates_and_the_amounts_in_what_the_product_wrote(self):
        for kind, label, stored, expected in (
                ('inventory operation', 'Lines',
                 'TS-01 · Test Grower 4 (TG-4) · lot TL-1 (expires 2026-12-13): delivered +1500.125 kg at 12.5 NOK',
                 'TS-01 · Test Grower 4 (TG-4) · lot TL-1 (expires 13.12.2026): delivered +1\xa0500,125 kg at 12,5 NOK'),
                ('channel', 'Calibrations', '2026-11-22 09:00 UTC: × 1.021 + -0.1 · Test calibration',
                 '22.11.2026 09:00 UTC: × 1,021 + -0,1 · Test calibration'),
                ('stock operation', 'Stock lines', 'TT-01 · B-2026-001: -100 fish, weighed 5.212 kg',
                 'TT-01 · B-2026-001: -100 fish, weighed 5,212 kg'),
                ('feeding protocol', 'Feeding table', '0–… g: TFE, 3 meals, FCR 1.05; 8 °C 1.125 %',
                 '0–… g: TFE, 3 meals, FCR 1,05; 8 °C 1,125 %'),
                ('equipment', 'Flow rate', '12.125 m³/h', '12,125 m³/h'),
                ('experiment', 'Places', 'TX-01 (2026-10-26 to 2026-11-02)', 'TX-01 (26.10.2026 to 02.11.2026)')):
            with self.subTest(label=label):
                self.assertEqual(shown('nb', kind, label, stored)[1], expected)

    def test_a_code_in_them_stays(self):
        for stored in ('TS-01 · Feed 1.2 (F-1.2) · lot 2026-11-01: counted 475 kg', 'B-2026-10-26: moved', 'v1.20, 12.000'):
            with self.subTest(stored=stored):
                self.assertEqual(shown('nb', 'inventory operation', 'Lines', stored)[1], stored)

    def test_a_persons_own_words_stay(self):
        self.assertEqual(shown('nb', 'feed', 'Description', 'Old system export 2026-11-01, bags of 12.500 kg')[1],
                         'Old system export 2026-11-01, bags of 12.500 kg')

    def test_the_amount_in_the_name_of_an_entry(self):
        entry = AuditLog(entity_label='Feeding · TT-01 · 2026-10-26 · 12.375 kg · TF-3')
        for language, expected in (('en', '12.375'), ('nb', '12,375'), ('tr', '12,375')):
            with translation.override(language):
                self.assertEqual(entry.shown_label(), f'Feeding · TT-01 · 26.10.2026 · {expected} kg · TF-3')
        self.assertEqual(AuditLog(entity_label='Starter 1.5 kg sack (S-1)').shown_label(), 'Starter 1.5 kg sack (S-1)')

    def test_every_unit_the_product_writes_after_a_number_is_known(self):
        units = {field['unit'] for kind in TYPES for field in kind['specification_schema']['fields'] if field.get('unit')}
        units |= {str(unit.label) for unit in Unit} | {'NOK', 'EUR'}
        self.assertEqual([unit for unit in sorted(units) if not re.fullmatch(numbers.UNIT, unit)], [])


class NamesOfTheFieldsTests(SimpleTestCase):
    def test_ph_keeps_its_small_p_and_is_translated(self):
        ph = BY_CODE['ph']
        for language in LANGUAGES:
            with self.subTest(language=language):
                with translation.override(language):
                    name = str(ph.label)
                self.assertEqual(shown(language, 'water sample', 'PH (NBS scale)', '7.40')[0], name)
                self.assertTrue(name.startswith('pH ('))
        self.assertNotIn('own scale', shown('nb', 'water sample', 'PH as measured, on its own scale', '7.40')[0])

    def test_the_name_of_every_field_is_said_as_the_field_is_named(self):
        """The label an entry keeps leads back to its field's own words in every language, for every field of every model."""
        for model in apps.get_models():
            with audit.source_language():
                kind = str(model._meta.verbose_name)
                labels = {field.name: capfirst(str(field.verbose_name)) for field in model._meta.fields}
            with translation.override('nb'):
                for field in model._meta.fields:
                    said = audit.label_in_words(kind, labels[field.name])
                    with self.subTest(field=str(field)):
                        name = field.verbose_name
                        self.assertEqual(said.lower(), (str(name) if isinstance(name, Promise) else gettext(name)).lower())
