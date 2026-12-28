"""The words of the health pages (HLT-C1 to C4 of the health audit, 27.12.2026): one Turkish word for the withdrawal period,
menus named as the menu names them, and a closed health event that is not a closed site."""
import re

from django.test import SimpleTestCase
from django.utils import translation
from django.utils.translation import gettext, pgettext

from core import catalogs
from farm import words


def texts(language):
    """[(msgid, its translation)] of a catalog, each form of a counted message on its own."""
    return [(str(message.id), form) for message in catalogs.load(language) if message.id
            for form in (message.string if isinstance(message.string, (tuple, list)) else (message.string,))]


class HealthWordsTests(SimpleTestCase):
    def test_turkish_has_one_word_for_the_withdrawal_period(self):
        self.assertEqual([msgid for msgid, text in texts('tr') if re.search('bekleme süre', text, re.IGNORECASE)], [])

    def test_turkish_names_the_reference_data_menu_as_the_menu_does(self):
        self.assertEqual([msgid for msgid, text in texts('tr') if 'Referans veriler ›' in text], [])

    def test_turkish_has_one_word_for_a_site(self):
        self.assertEqual([msgid for msgid, text in texts('tr') if re.search('lokasyon', text, re.IGNORECASE)], [])

    def test_a_closed_health_event_has_a_word_of_its_own(self):
        with translation.override('nb'):
            self.assertEqual(str(words.CLOSED), pgettext('health event', 'Closed'))
            self.assertNotEqual(str(words.CLOSED), gettext('Closed'), 'the word of a closed site')
