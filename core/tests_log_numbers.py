"""The activity log is stored in English with a point before the decimals and shown in the reader's language: a number of a
number field as that field's pages say it (12.000 kg read as twelve thousand in Turkish: FPG-1), the dates and
the amounts inside the lines the product writes (FPG-23), the name of a value as its field is named (FPG-9). What a person typed
stays as they typed it, wherever it stands and whatever it looks like (CI run 53120157912: an erasure's instruction "of
2026-11-11" was shown as another text), and the stored row stays as it was written."""
import ast
import copy
import re
import warnings

from django.apps import apps
from django.conf import settings
from django.db import models
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.functional import Promise
from django.utils.text import capfirst
from django.utils.translation import gettext

from core import audit, logwords
from core.crud import Resource
from core.models import AuditLog
from farm.models import Site
from farm.water.messages import RESULT_SAID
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

    def test_a_time_of_the_day_says_no_seconds_it_does_not_have(self):
        for stored, expected in (('08:00:00', '08:00'), ('08:00:30', '08:00:30'), ('08:00', '08:00')):
            self.assertEqual(self.said('feeding record', 'Time', stored), (expected,) * 3)
        self.assertEqual(self.said('feeding record', 'Notes', '08:00:00'), ('08:00:00',) * 3)       # typed by a person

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


TYPED = '1.250 kg, 2026-11-11'          # one thousand two hundred and fifty, in Turkish and in Norwegian


class APersonsWordsTests(SimpleTestCase):
    """As typed, always, in every language."""

    def assertAsTyped(self, kind, label, stored):
        for language in LANGUAGES:
            with self.subTest(kind=kind, label=label, language=language, stored=stored):
                self.assertEqual(shown(language, kind, label, stored)[1], stored)

    def test_a_reason_is_as_typed(self):
        for kind, label, stored in (
                ('water sample', 'Reason for voiding', TYPED), ('stock operation', 'Reason for voiding', TYPED),
                ('probe day', 'Reason for voiding', TYPED), ('probe day', 'Reason', TYPED), ('treatment', 'Reason', TYPED),
                ('withdrawal floor', 'Reason', TYPED), ('withdrawal floor', 'Reason for lifting', TYPED),
                ('user', 'Instruction', f'DPO instruction of 2026-11-11, {TYPED}'), ('user', 'Carried out by', TYPED),
                ('experiment', 'Reason it ended', TYPED), ('experiment', 'Reason it left', f'T-01: {TYPED}'),
                ('experiment', 'Allocation', f'Placed by hand: {TYPED}'),
                ('stock operation', 'Mattilsynet’s permission', TYPED), ('closed report', 'Why it is closed', TYPED),
                ('duty done', 'Receipt or reference', TYPED), ('alarm snooze', 'Why', TYPED),
                ('alarm', 'Why it is switched off', TYPED), ('task', 'Checklist', f'☐ {TYPED}; ☑ 12.500 kg of it'),
                ('recurring task', 'Checklist', TYPED), ('channel', 'Channel name', TYPED),
                ('site', 'Contacts', f'Kari ({TYPED})')):
            self.assertAsTyped(kind, label, stored)

    def test_every_label_of_a_persons_words_and_every_text_field_is_as_typed(self):
        """A date or an amount alone too: a reference "2026-11-11" is a reference."""
        with audit.source_language():
            fields = {(str(model._meta.verbose_name), capfirst(str(field.verbose_name))) for model in apps.get_models()
                      for field in model._meta.fields if type(field) in (models.CharField, models.TextField)}
        self.assertGreater(len(fields), 150)
        for kind, label in sorted(fields | {('record', label) for label in logwords.TYPED}):
            if kind != 'record' and not isinstance(audit._logged_fields()[kind, label][1], (models.CharField, models.TextField)):
                continue                    # two fields of one name: the entry's is the first
            for stored in (TYPED, '2026-11-11', '1.250 kg', '12.000'):
                self.assertAsTyped(kind, label, stored)

    def test_inside_the_products_own_lines(self):
        """The product's date and number of the line are turned, the feed's name, the lot, the note and the reason not."""
        for kind, label, stored, expected in (
                ('inventory operation', 'Lines',
                 'TS-01 · Starter 1.250 kg bag (F-1) · lot 2026-11-11 (expires 2026-12-13): taken out -12.500 kg, prescription '
                 '1.250 kg 2026-11-11, ordered for Kari 1.250 kg; TS-02 · 1.250 kg (F-2) · lot -: counted 7.25 kg',
                 'TS-01 · Starter 1.250 kg bag (F-1) · parti 2026-11-11 (utløper 13.12.2026): tatt ut -12,500 kg, resept '
                 '1.250 kg 2026-11-11, bestilt til Kari 1.250 kg; TS-02 · 1.250 kg (F-2) · parti -: telt 7,25 kg'),
                ('channel', 'Calibrations', f'2026-11-22 09:00 UTC: × 1.021 + 0.5 (1.250 kg) · {TYPED}',
                 f'22.11.2026 09:00 UTC: × 1,021 + 0,5 (1.250 kg) · {TYPED}'),
                ('equipment', 'Feed calibrations', f'3.50 mm 1.250 kg bag: 25.50 g per shot, silo 250.00 kg ({TYPED})',
                 f'3,50 mm 1.250 kg bag: 25,50 g per skudd, silo 250,00 kg ({TYPED})'),
                ('medicine', 'Withdrawal', f'Every species: 12.5 degree-days + 2.5 % safety margin = 13 degree-days ({TYPED})',
                 f'Alle arter: 12,5 døgngrader + 2,5 % sikkerhetsmargin = 13 døgngrader ({TYPED})'),
                ('feed', 'Suitable for', f'Salmon (SAL): Smolt, 0.5–1.5 g ({TYPED})', f'Salmon (SAL): Smolt, 0,5–1,5 g ({TYPED})'),
                ('experiment', 'Shares', f'kari: water until 2027-03-31 ({TYPED})', f'kari: water until 31.03.2027 ({TYPED})'),
                ('experiment', 'Team', f'kari (lead), taken over: {TYPED}', f'kari (lead), taken over: {TYPED}'),
                ('experiment', 'Places', 'Feed 1.250 kg R1: T-01 (2026-10-26 to 2026-11-02)',
                 'Feed 1.250 kg R1: T-01 (26.10.2026 til 02.11.2026)'),
                ('stock operation', 'Stock lines', 'T-01 · B-1: weighed, average 12.5 g (30 fish, 0.375 kg), by Scale 1.250 kg',
                 'T-01 · B-1: veid, snitt 12,5 g (30 fisk, 0,375 kg), med Scale 1.250 kg')):
            with self.subTest(label=label):
                self.assertEqual(shown('nb', kind, label, stored)[1], expected)

    def test_inside_a_warning_gone_past(self):
        """Every sentence of the product: its amounts are turned, the names and the days in it not."""
        for sentence, amounts in logwords.ASKED.items():
            places = set(re.findall(r'%\((\w+)\)', sentence))
            self.assertLessEqual(set(amounts.split()), places)
            said = re.sub(r'(%\(\w+\))d', r'\1s', sentence)
            stored = said % {place: '1,250.50 kg' if place in amounts.split() else TYPED for place in places}
            for language, amount in (('en', '1,250.50 kg'), ('nb', '1\xa0250,50 kg'), ('tr', '1.250,50 kg')):
                expected = said % {place: amount if place in amounts.split() else TYPED for place in places}
                with self.subTest(sentence=sentence, language=language):
                    self.assertEqual(shown(language, 'treatment', 'Warnings acknowledged', f'{stored} {stored}')[1],
                                     f'{expected} {expected}')

    def test_a_warning_nobody_knows_is_as_it_was_said(self):
        for label in logwords.GONE_PAST:
            self.assertAsTyped('treatment', label, 'Words of a version of before: 12.5 kg of Slice 0.2 %, 1,250.5 kg at most.')

    def test_a_name_a_person_gave(self):
        for kind, name in (('feed', '1.250 kg'), ('feed', 'Starter · 2026-11-11 · 1.250 kg'), ('device', '2026-11-11'),
                           ('unit', '1.250 kg (2026-11-11)'), ('lot', 'Starter 1.250 kg (F-1) · 2026-11-11'),
                           ('inventory item', '12.500 kg')):
            entry = AuditLog(entity_type=kind, entity_label=name)
            for language in LANGUAGES:
                with self.subTest(kind=kind, language=language), translation.override(language):
                    self.assertEqual(entry.shown_label(), name)


class LinesOfTheProductTests(SimpleTestCase):
    def test_the_dates_and_the_amounts_in_what_the_product_wrote(self):
        for kind, label, stored, expected in (
                ('inventory operation', 'Lines',
                 'TS-01 · Test Grower 4 (TG-4) · lot TL-1 (expires 2026-12-13): delivered +1500.125 kg at 12.5 NOK',
                 'TS-01 · Test Grower 4 (TG-4) · parti TL-1 (utløper 13.12.2026): mottatt +1\xa0500,125 kg à 12,5 NOK'),
                ('channel', 'Calibrations', '2026-11-22 09:00 UTC: × 1.021 + -0.1 · Test calibration',
                 '22.11.2026 09:00 UTC: × 1,021 + -0,1 · Test calibration'),
                ('stock operation', 'Stock lines', 'TT-01 · B-2026-001: -100 fish, weighed 5.212 kg',
                 'TT-01 · B-2026-001: -100 fisk, veid til 5,212 kg'),
                ('stock operation', 'Stock lines', 'T-01 · B-1: +100 fish at 12.5 g, large, weighed 1.25 kg; T-02 · B-1: -1 fish at 1.5 g',
                 'T-01 · B-1: +100 fisk på 12,5 g, large, veid til 1,25 kg; T-02 · B-1: -1 fisk på 1,5 g'),
                ('feeding protocol', 'Feeding table', '0–… g: TFE, 3 meals, FCR 1.05; 8 °C 1.125 %',
                 '0–… g: TFE, 3 måltider, FCR 1,05; 8 °C 1,125 %'),
                ('feeding protocol', 'Feeding table',
                 '0.5–2.5 g: F-1.5, 3 meals, FCR 1.05, uneaten 2.5 %, mortality 0.5 % a month; 8.5 °C 1.1 %, -0.5 °C 1.3 %',
                 '0,5–2,5 g: F-1.5, 3 måltider, FCR 1,05, uspist 2,5 %, dødelighet 0,5 % per måned; 8,5 °C 1,1 %, -0,5 °C 1,3 %'),
                ('temperature profile', 'Points', '0.5 g 8.5 °C; 500 g 10 °C', '0,5 g 8,5 °C; 500 g 10 °C'),
                ('storage location', 'Reorder levels', 'Feed (F-1): 600.5 kg; Medicine: 1.5 L', 'Feed (F-1): 600,5 kg; Medicine: 1,5 L'),
                ('equipment', 'Flow rate', '12.125 m³/h', '12,125 m³/h'),
                ('equipment', 'Last calibration', '2026-10-26', '26.10.2026'),
                ('probe day', 'Mean (°C)', '12.50', '12,5'),
                ('water sample', 'Measured at', '2026-10-26T21:04:00+01:00', '26.10.2026 21:04:00 +01:00'),
                ('device', 'Listened to until', '2026-10-26 21:04 UTC', '26.10.2026 21:04 UTC'),
                ('withdrawal floor', 'Not before', 'unknown', 'unknown'),
                ('planned harvest or transport', 'Recorded as', 'Harvest · T-01 · B-1 · 2026-10-26', 'Høsting · T-01 · B-1 · 26.10.2026'),
                ('treatment', 'Entered again in place of', 'Treatment · T-01 · Slice 0.2 % · 2026-10-26–2026-11-02',
                 'Behandling · T-01 · Slice 0.2 % · 26.10.2026–02.11.2026'),
                ('experiment', 'Team', 'Ola Berg (Student, 2026-12-01 09:00+00:00 to 2027-03-31 22:00+00:00)',
                 'Ola Berg (Student, 01.12.2026 09:00 +00:00 til 31.03.2027 22:00 +00:00)'),
                ('alarm', 'Limit removed', '#12 (Salmon, O₂, sea) by kari 2026-10-26T21:04:00+00:00',
                 '#12 (Salmon, O₂, sea) by kari 26.10.2026 21:04:00 +00:00'),
                ('experiment', 'Places', 'High R1: TX-01 (2026-10-26 to 2026-11-02)', 'High R1: TX-01 (26.10.2026 til 02.11.2026)')):
            with self.subTest(label=label):
                self.assertEqual(shown('nb', kind, label, stored)[1], expected)

    def test_a_line_keeps_the_decimals_it_was_written_with(self):
        """The log says what the person was shown; a name's amount is a stored column, its filling zeros cut (LATE-43)."""
        for stored, expected in (('T-01 · B-1: -100 fish, weighed 5.20 kg', 'T-01 · B-1: -100 balık, tartılan 5,20 kg'),
                                 ('T-01 · B-1: -1 fish, weighed 0.0 kg', 'T-01 · B-1: -1 balık, tartılan 0,0 kg')):
            self.assertEqual(shown('tr', 'stock operation', 'Stock lines', stored)[1], expected)
        for language, hours in (('en', '87.0'), ('nb', '87,0'), ('tr', '87,0')):
            fasted = 'Last fed 01.12.2026 09:00 in T-01, {} h before 05.12.2026: the harvest rule asks for 120 h. Days counted: 5 days.'
            self.assertEqual(shown(language, 'stock operation', 'Handling warnings acknowledged', fasted.format('87.0'))[1],
                             fasted.format(hours))
        self.assertEqual(logwords.name('feeding record', 'Feeding · T-01 · 2026-10-26 · 12.500 kg · TF-3'),
                         'Feeding · T-01 · 26.10.2026 · 12.5 kg · TF-3')

    def test_a_warning_says_its_amounts_as_the_language_does(self):
        for label, stored, expected in (
                ('Warnings acknowledged',
                 '12.375 kg of Slice 0.2 % is 30 % above the 9.52 kg its dose gives (0.05 mg/kg × 1,250.5 kg of fish, the weighing on '
                 '22.11.2026 and the growth since × 7 days ÷ 0.2 %; asked above 20 %). Check the amount, the dose and their units.',
                 '12,375 kg of Slice 0.2 % is 30 % above the 9,52 kg its dose gives (0,05 mg/kg × 1.250,5 kg of fish, the weighing on '
                 '22.11.2026 and the growth since × 7 days ÷ 0,2 %; asked above 20 %). Check the amount, the dose and their units.'),
                ('Unusual figures confirmed',
                 'pH 7.40 at T-1.5: the last one, of 01.12.2026 10:00, was 6.10. A change of more than 0.5 is asked about: check the '
                 'value, its unit and the point.',
                 'pH 7,40 at T-1.5: the last one, of 01.12.2026 10:00, was 6,10. A change of more than 0,5 is asked about: check the '
                 'value, its unit and the point.'),
                ('Limits gone past',
                 'T-1.5 would hold Salmon of very different sizes on 01.12.2026: B-1 at 1,250.0 g weighed 22.11.2026 and B-2 at 50.0 g '
                 'est., 25.00 times as heavy, above the limit of 2.5× (Setup › Species). Tick the box below to put them together '
                 'anyway.',
                 'T-1.5 would hold Salmon of very different sizes on 01.12.2026: B-1 at 1.250,0 g weighed 22.11.2026 and B-2 at 50,0 g '
                 'est., 25,00 times as heavy, above the limit of 2,5× (Setup › Species). Tick the box below to put them together '
                 'anyway.')):
            with self.subTest(label=label):
                self.assertEqual(shown('tr', 'treatment', label, stored)[1], expected)

    def test_every_question_with_an_amount_is_known(self):
        """The sentences of ASKED are the code's own, and each of the code's that says an amount is among them: one worded anew
        would be shown with a point again."""
        said = (r'number|figure|said|exact|_above|times|number_format|floatformat|kilos|grams|fish_text|hours_text|both_text|'
                r'asks_text|said_value|_plain|per_fish')

        def says_an_amount(value):
            return any(isinstance(call, ast.Call) and re.fullmatch(said, getattr(call.func, 'id', getattr(call.func, 'attr', '')))
                       for call in ast.walk(value))
        with audit.source_language():
            found = {str(sentence): {'value', 'newer'} for sentence in RESULT_SAID.values()}
        for path, functions in (('farm/stock/unusual.py', '.*'), ('farm/water/unusual.py', '.*'), ('farm/health/dose.py', 'message'),
                                ('farm/health/effect.py', '_lice_said'),
                                ('farm/harvest/enough.py', 'asked'), ('farm/stock/services.py', '_.*_message'),
                                ('farm/handling/check.py', 'fast_text'), ('farm/water/degree_days.py', 'missing_sentence'),
                                ('farm/health/withdrawal.py', 'message'), ('farm/feeding/meal_water.py', 'stop_said')):
            tree = ast.parse((settings.BASE_DIR / path).read_text(encoding='utf-8'))
            for function in ast.walk(tree):
                if not isinstance(function, ast.FunctionDef) or not re.fullmatch(functions, function.name):
                    continue
                amounts = {key.value for each in ast.walk(function) if isinstance(each, ast.Dict)
                           for key, value in zip(each.keys, each.values) if key is not None
                           and says_an_amount(value)}
                amounts |= {target.slice.value for each in ast.walk(function) if isinstance(each, ast.Assign) for target in each.targets
                            if isinstance(target, ast.Subscript) and says_an_amount(each.value)}
                for call in ast.walk(function):
                    if isinstance(call, ast.Call) and getattr(call.func, 'id', '') in ('_', 'ngettext'):
                        for sentence in (each.value for each in call.args if isinstance(each, ast.Constant)):
                            if places := amounts & set(re.findall(r'%\((\w+)\)', sentence)):
                                found[sentence] = places
        self.assertGreater(len(found), 25)
        self.assertEqual({sentence: places for sentence, places in found.items()
                          if not places <= set(logwords.ASKED.get(sentence, '').split())}, {})
        self.assertEqual(sorted(set(logwords.ASKED) - set(found)), [])

    def test_a_code_in_them_stays(self):
        for stored, expected in (('TS-01 · Feed 1.2 (F-1.2) · lot 2026-11-01: counted 475 kg',
                                  'TS-01 · Feed 1.2 (F-1.2) · parti 2026-11-01: telt 475 kg'),
                                 ('B-2026-10-26: moved', 'B-2026-10-26: moved'), ('v1.20, 12.000', 'v1.20, 12.000')):
            with self.subTest(stored=stored):
                self.assertEqual(shown('nb', 'inventory operation', 'Lines', stored)[1], expected)

    def test_the_amount_in_the_name_of_an_entry(self):
        entry = AuditLog(entity_type='feeding record', entity_label='Feeding · TT-01 · 2026-10-26 · 12.375 kg · TF-3')
        for language, word, expected in (('en', 'Feeding', '12.375'), ('nb', 'Fôring', '12,375'), ('tr', 'Yemleme', '12,375')):
            with translation.override(language):
                self.assertEqual(entry.shown_label(), f'{word} · TT-01 · 26.10.2026 · {expected} kg · TF-3')
        self.assertEqual(AuditLog(entity_type='feed', entity_label='Starter 1.5 kg sack (S-1)').shown_label(), 'Starter 1.5 kg sack (S-1)')

    def test_every_unit_the_store_counts_in_is_known(self):
        with audit.source_language():
            self.assertEqual([unit for unit in Unit if not re.fullmatch(logwords.UNIT, str(unit.label))], [])


class WhoWroteItTests(SimpleTestCase):
    """A new label is decided where it is written."""

    def written(self, kind='site', label='x', **changes):
        with warnings.catch_warnings():
            warnings.simplefilter('error', logwords.Undecided)
            return audit.decided(AuditLog(entity_type=kind, entity_label=label, changes=changes))

    def test_a_label_nobody_decided_fails(self):
        with self.assertRaisesMessage(logwords.Undecided, '"Words of a new service" (site)'):
            self.written(**{'Words of a new service': [None, '1.250 kg']})
        self.written(**{'Site name': ['a', 'b'], 'Reason': [None, TYPED], 'Lines': [None, 'x'], 'Bound to (PH)': [None, 'x']})
        self.written('equipment', **{'Flow rate': [None, '12.125 m³/h']})
        with self.assertRaises(logwords.Undecided):
            self.written(**{'Flow rate': [None, '12.125 m³/h']})

    def test_a_name_with_a_date_of_a_kind_nobody_decided_fails(self):
        with self.assertRaises(logwords.Undecided):
            self.written('site', 'Count · S-1 · 2026-11-11')
        self.written('stock operation', 'Count · S-1 · 2026-11-11')
        self.written('site', 'Bergen 2026-11-11')

    def test_every_test_run_is_strict_about_it(self):
        from config.test_runner import strict_warnings
        with warnings.catch_warnings():
            warnings.resetwarnings()
            strict_warnings()
            with self.assertRaises(logwords.Undecided):
                audit.entry(None, AuditLog.Action.UPDATE, Site(), {'Words of a new service': [None, 'x']}, label='x')

    def test_every_list_of_a_tab_is_decided(self):
        with audit.source_language():
            labels = {(tab.entity_type(), str(rows.label)) for tab in Resource.registry for rows in tab.row_lists}
        self.assertGreater(len(labels), 10)
        self.assertEqual([each for each in sorted(labels) if not logwords.is_decided(*each)], [])

    def test_a_label_stands_in_one_list(self):
        lists = [logwords.TYPED, logwords.AS_SAID, logwords.DAYS, logwords.NUMBERS, set(logwords.RECORDS), set(logwords.LINES), logwords.GONE_PAST]
        every = [label for each in lists for label in each]
        self.assertEqual(sorted({label for label in every if every.count(label) > 1}), [])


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
