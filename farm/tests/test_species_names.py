"""The one name of a species (Species.shown_name). Half the pages called the same fish "Laks" and half "Atlantic salmon", to the
same reader: now its English name for an English reader, and the farm's own for everyone else."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from ..models import Species
from ..models.species import in_reading_order
from .helpers import make_species

# Where the two names are read by themselves, and why. {file: why}
BY_THEMSELVES = {
    'farm/models/species.py': 'the one place that chooses',
    'farm/resources/species.py': 'the species’ own list: both, one under the other',
    'templates/farm/species_list.html': 'the same, the classic look',
    'farm/resources/water_limit.py': 'the heading over a species’ water limits: both',
    'templates/farm/water_limit_list.html': 'the same, the classic look',
    'farm/resources/harvest_plan.py': 'the search finds either',
    'farm/stock/views.py': 'the search finds either',
    'farm/health/lists.py': 'a disease’s name, not a species’',
    'templates/farm/health_event_list.html': 'a disease’s name, not a species’',
}
NAMES = re.compile(r'\.(common_name|local_name)\b')


class OneNameTests(SimpleTestCase):
    def test_no_page_chooses_between_the_two_by_itself(self):
        root, found = Path(settings.BASE_DIR), set()
        for top in (*(app for app in settings.INSTALLED_APPS if (root / app).is_dir()), 'config', 'templates'):
            for path in [*(root / top).rglob('*.py'), *(root / top).rglob('*.html')]:
                name = path.relative_to(root).as_posix()
                if '/tests/' in name or '/test' in name or '/migrations/' in name:
                    continue
                if NAMES.search(path.read_text(encoding='utf-8')):
                    found.add(name)
        self.assertEqual(sorted(found), sorted(BY_THEMSELVES))

    def test_each_reader_has_one_name(self):
        salmon = Species(common_name='Atlantic salmon', local_name='Laks', code='SAL')
        unnamed = Species(common_name='Arctic char', code='CHA')
        for language, said, other in (('en', 'Atlantic salmon', 'Arctic char'), ('nb', 'Laks', 'Arctic char'),
                                      ('tr', 'Laks', 'Arctic char')):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual((salmon.shown_name, str(salmon)), (said, f'{said} (SAL)'))
                self.assertEqual((unnamed.shown_name, str(unnamed)), (other, f'{other} (CHA)'))


class TheNameOnThePagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('names.admin', 'names@example.com', 'x')
        cls.salmon = make_species('SAL', 'Atlantic salmon', 'Salmo salar', local_name='Laks')
        cls.trout = make_species('TRR', 'Rainbow trout', 'Oncorhynchus mykiss', local_name='Regnbueørret')
        cls.char = make_species('CHA', 'Arctic char', 'Salvelinus alpinus', local_name='Røye')

    def test_choices_stand_in_the_order_of_what_they_say(self):
        for language, names in (('en', ['Arctic char', 'Atlantic salmon', 'Rainbow trout']), ('nb', ['Laks', 'Regnbueørret', 'Røye'])):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual([each.shown_name for each in in_reading_order(Species.objects)], names)
                self.assertEqual([each.shown_name for each in in_reading_order(Species.objects.filter(
                    code__in=('SAL', 'TRR', 'CHA')).distinct())], names)

    def test_every_form_that_asks_for_a_species_offers_the_readers_name_of_it(self):
        self.client.force_login(self.admin)
        for language, said, unsaid in (('nb', 'Regnbueørret', 'Rainbow trout'), ('en', 'Rainbow trout', 'Regnbueørret')):
            for look in ('next', 'classic'):
                self.client.cookies['ui'], self.client.cookies['django_language'] = look, language
                for name in ('farm:waterlimit_create', 'farm:handlingrule_create', 'farm:feedingprotocol_create',
                             'farm:temperatureprofile_create', 'farm:slaughterfacility_create',
                             'farm:stock_input', 'knowledge:knowledgeentry_create', 'knowledge:document_create'):
                    with self.subTest(language=language, look=look, page=name):
                        answer = self.client.get(reverse(name))
                        self.assertEqual(answer.status_code, 200)
                        words = answer.content.decode().replace('\\u00f8', 'ø')       # as the page's data writes it
                        self.assertIn(said, words)
                        self.assertNotIn(unsaid, words)
