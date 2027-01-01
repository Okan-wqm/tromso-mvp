"""Lower case in the person's language (core/text.py, F-160): Python's str.lower() turns the Turkish dotted capital İ into
"i̇" (an i with a combining dot) and the dotless capital I into an i with a dot; a translated word put in the middle of a
sentence must read as Turkish writes it."""
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy

from farm.templatetags.water import limit_text
from farm.water import parameters
from farm.water.read import Observation, Origin, Reading
from monitoring.cards import render

from .models import AuditLog
from .text import capfirst, lower


class LowerTests(TestCase):
    # A TestCase: the water's freshness rules are the rows the migrations seed, read without a stand-in (the data-layering
    # audit, M-1), and a TestCase runs before any TransactionTestCase empties its worker's database.

    def test_turkish_capitals_lower_as_turkish_writes_them_and_other_languages_as_python_does(self):
        with translation.override('tr'):
            self.assertEqual(lower('İtlaf'), 'itlaf')
            self.assertEqual(lower('IŞIK'), 'ışık')
            self.assertEqual(lower('Kritik'), 'kritik')
        with translation.override('en'):
            self.assertEqual(lower('Ice'), 'ice')
        with translation.override('nb'):
            self.assertEqual(lower('Isfritt'), 'isfritt')
        self.assertEqual(lower('İtlaf', 'tr'), 'itlaf')

    def test_the_water_pages_and_the_cards_lower_through_it(self):
        """The two places in the water and monitoring code that put a translated word in a sentence."""
        row = SimpleNamespace(critical_low=None, warning_low=1, warning_high=None, critical_high=None,
                              measure=SimpleNamespace(decimals=0), species=SimpleNamespace(shown_name='Laks'),
                              water_type='saltwater', get_water_type_display=lambda: 'Saltwater')
        now = timezone.now()
        sample = Observation(SimpleNamespace(name='Middle', kind='middle'), now - timedelta(hours=1), Origin.MANUAL,
                             {'ph': Decimal('7')}, sample=SimpleNamespace(get_source_display=lambda: 'Kit'))
        reading = Reading(parameters.get('ph'), Decimal('7'), sample, status='ok')
        reading.limits = [SimpleNamespace(critical_low=Decimal(6), warning_low=None, warning_high=None,
                                          critical_high=None)]
        with mock.patch('core.text.lower', side_effect=lambda value, language=None: f'<{value}>') as said:
            self.assertIn('(<Saltwater>)', limit_text(row))
            self.assertIn('<OK>', render.bar(render.face(reading, now)).sentence)
        self.assertEqual(said.call_count, 2)


class OneWayTests(SimpleTestCase):
    """Nothing of the app lowers or begins a translated word another way: Python's and Django's own follow no language, so a
    Turkish page said "i\u0307tlaf" and "Ilaç"."""
    # a label lowered or raised by Python itself, or Django's own capfirst
    OTHER = re.compile(r'(?:display\(\)|label|verbose_name(?:_plural)?|shown_type\(\))\)?(?:\[:1\])?\.(?:lower|upper|capitalize|title)\(\)'
                       r'|utils\.text import [^\n]*\bcapfirst\b')
    # English whatever the page's language: a line of the activity log, an element's id
    ENGLISH = {('core/layout_pages.py', "'id': label.lower()"),
               ('inventory/services.py', "audit.english(LineKind(line.kind).label).lower()"),
               ('farm/water/services.py', 'audit.english(WaterMeasurement._meta.verbose_name).capitalize()')}

    def test_a_word_begins_as_turkish_writes_it(self):
        with translation.override('tr'):
            self.assertEqual(capfirst('ilaç'), 'İlaç')
            self.assertEqual(capfirst('ışık'), 'Işık')
            self.assertEqual(str(capfirst(gettext_lazy('medicine'))), 'İlaç')
        for language in ('en', 'nb'):
            with translation.override(language):
                self.assertEqual(capfirst('innhold'), 'Innhold')
        self.assertEqual(capfirst(''), '')
        self.assertEqual(capfirst(None), '')

    def test_every_template_has_them_without_asking(self):
        page = Template('{{ cull|lower }} {{ name|capfirst }} {{ user|upper }} {{ sign|capfirst }}')
        words = Context({'cull': 'İtlaf', 'name': 'ilaç', 'user': 'ip', 'sign': '<i>'})
        with translation.override('tr'):
            self.assertEqual(page.render(words), 'itlaf İlaç İP &lt;i&gt;')
        with translation.override('en'):
            self.assertEqual(page.render(words), 'i\u0307tlaf Ilaç IP &lt;i&gt;')

    def test_who_wrote_a_record_is_said_in_the_readers_language(self):
        page = Template('{{ nobody|recorder }} {{ person|recorder }}')
        person = SimpleNamespace(get_username=lambda: 'kari')
        for language, system in (('en', 'system'), ('tr', 'sistem')):
            with translation.override(language):
                self.assertEqual(page.render(Context({'nobody': None, 'person': person})), f'{system} kari')
                self.assertEqual(AuditLog(user_name='system').recorder, system)
                self.assertEqual(AuditLog(user_name='kari').recorder, 'kari')                # an account gone since

    def test_no_other_way(self):
        found = set()
        for path in sorted(Path(settings.BASE_DIR).glob('*/**/*.py')):
            name = path.relative_to(settings.BASE_DIR).as_posix()
            if re.search(r'(^|/)(tests?|story)[_/]|/tests\.py$|(^|/)migrations/|^(node_modules|\.|static)', name):
                continue
            for line in path.read_text(encoding='utf-8').splitlines():
                if self.OTHER.search(line) and not any(name == file and words in line for file, words in self.ENGLISH):
                    found.add(f'{name}: {line.strip()}')
        self.assertEqual(found, set())
