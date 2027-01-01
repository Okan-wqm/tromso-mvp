"""A sentence kept as what it is made of (core.sentences) and said again in any language: names and units as they stand,
figures with the language's decimal sign and the decimals they were written with, words and sentences inside it in the
language too, and nothing kept that it does not say."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import translation
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from . import audit
from .models import AuditLog
from .sentences import Sentence, again, age, joined, say, small

PLACED = '%(place)s: %(what)s'


class SentenceTests(SimpleTestCase):
    def said(self, sentence):
        """{language: how its kept parts are said there}, from what a JSON column gives back."""
        kept = json.loads(json.dumps(sentence.made_of))
        found = {}
        for language in ('en', 'nb', 'tr'):
            with translation.override(language):
                found[language] = str(again(kept))
        return found

    def test_a_sentence_in_a_sentence_is_said_in_the_language_asked(self):
        with translation.override('tr'):                                     # whatever language it was written in
            sentence = say('%(place)s: %(label)s %(value)s (%(status)s)', place='Critical · 5.50', label=_('pH (NBS scale)'),
                           value=say(_('at least %(value)s'), value=Decimal('5.50')), status=small(_('Critical')))
        self.assertEqual(self.said(sentence), {          # the place is a name: never a word, never a figure
            'en': 'Critical · 5.50: pH (NBS scale) at least 5.50 (critical)',
            'nb': 'Critical · 5.50: pH (NBS-skala) minst 5,50 (kritisk)',
            'tr': 'Critical · 5.50: pH (NBS ölçeği) en az 5,50 (kritik)'})

    def test_a_figure_keeps_its_decimals_and_has_no_thousands_sign(self):
        for value, english, others in ((Decimal('0.050'), '0.050', '0,050'), (Decimal('12345.60'), '12345.60', '12345,60'),
                                       (Decimal('-1.5'), '-1.5', '-1,5'), (0.1, '0.1', '0,1'), (Decimal('1E+2'), '100', '100'),
                                       (1e-05, '0.00001', '0,00001')):
            with self.subTest(value=value):
                self.assertEqual(self.said(say('%(value)s', value=value)), {'en': english, 'nb': others, 'tr': others})

    def test_a_word_keeps_its_context_and_its_lower_case(self):
        self.assertEqual(self.said(small(_('Critical'))), {'en': 'critical', 'nb': 'kritisk', 'tr': 'kritik'})
        approved = pgettext_lazy('leave status', 'Approved')
        self.assertEqual(say('%(state)s', state=approved).made_of['with']['state'], {'msgid': 'Approved', 'context': 'leave status'})

    def test_lower_case_is_the_languages_own(self):
        """A Turkish İ is a small i, one letter (Python's own lower() writes two)."""
        with translation.override('tr'):
            self.assertEqual(small(_('Critical')), 'kritik')
            self.assertNotIn('\u0307', small(_('Warning')) + small(_('Inactive')))

    def test_an_age_is_said_as_the_pages_say_one(self):
        now = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)
        for since, expected in ((timedelta(hours=3), {'en': '3 hours', 'nb': '3 timer', 'tr': '3 saat'}),
                                (timedelta(days=1), {'en': '1 day', 'nb': '1 dag', 'tr': '1 gün'})):
            with self.subTest(since=since):
                said = {language: text.replace('\xa0', ' ') for language, text in self.said(age(now - since, now)).items()}
                self.assertEqual(said, expected)

    def test_parts_one_after_another_are_each_said(self):
        self.assertEqual(self.said(joined('; ', [small(_('Warning')), 'T-01', small(_('Critical'))]))['nb'],
                         'advarsel; T-01; kritisk')

    def test_only_what_it_says_is_kept(self):
        made_of = say(_('%(quantity)s: %(value)s, below %(threshold)s'), quantity='Flow', value=Decimal('5'), threshold=Decimal('6'))
        self.assertEqual(made_of.made_of, {'msgid': '%(quantity)s: %(value)s, below %(threshold)s', 'with': {
            'quantity': 'Flow', 'value': {'number': '5'}, 'threshold': {'number': '6'}}})

    def test_a_percent_sign_in_a_name_is_a_name(self):
        self.assertEqual(self.said(say(PLACED, place='100 %(x)s % tank', what='%'))['tr'], '100 %(x)s % tank: %')


class LogTests(SimpleTestCase):
    """The activity log keeps a sentence in the form it keeps a word in, and shows it in the reader's language."""

    def test_a_sentence_is_stored_as_its_parts_and_shown_translated(self):
        sentence = say(PLACED, place='T-01', what=small(_('Critical')))
        stored = audit.message(sentence)
        self.assertEqual(stored, sentence.made_of)
        with translation.override('nb'):
            self.assertEqual(audit.in_words(stored), 'T-01: kritisk')
            self.assertEqual(audit.english(sentence), 'T-01: critical')      # at rest, whatever language is in force

    def test_an_entrys_name_is_translated_only_when_it_is_a_sentence_it_keeps(self):
        """A pond somebody called "Pond" keeps its name beside its type, the word Pond."""
        with translation.override('nb'):
            self.assertEqual(AuditLog(entity_label='Pond', changes={'Type': [None, audit.message(_('Pond'))]}).shown_label(), 'Pond')
            self.assertEqual(AuditLog(entity_label='critical', changes={
                'What': [None, say('%(what)s', what=small(_('Critical'))).made_of]}).shown_label(), 'kritisk')

    def test_plain_words_of_it_are_no_sentence_any_more(self):
        sentence = say(PLACED, place='T-01', what='x')
        for plain in (str(sentence), sentence[:4], f'{sentence}'):
            with self.subTest(plain=plain):
                self.assertNotIsInstance(plain, Sentence)
