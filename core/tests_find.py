"""One rule for the letters of every search (core/find.py; audit FAC-4, COM-3, COM-8): the database's form and Python's
give the same text, every spelling of a Turkish i finds the name, and no search compares letters another way."""
import ast
import unicodedata
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import CharField, Value
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from farm.models import ProductionDepartment, Site, Tank
from farm.tests.test_stock import make_unit
from hr.models import OfficeDepartment

from .crud import Resource
from .find import fold, folded, matches, matching
from .modules import is_test_module
from .tests_forms_bounded import PROJECT_APPS

LETTERS = 'abcçdefgğhıijklmnoöpqrsştuüvwxyzæøåäéèêóòôáàßñ'
WORDS = ['İzmir Çiftliği', 'IŞIK', 'i\u0307zmir', 'Åsen', unicodedata.normalize('NFD', 'Åsen Çiftliği'), 'CO₂', 'NH₄⁺', 'µg/L',
         'm³', '°C', '½', 'ΤΑΣ', 'ﬁsk', '100 %', 'a_b\\c', '', *LETTERS, *LETTERS.upper(), 'İ']


class FoldTests(TestCase):
    def test_python_and_the_database_give_the_same_text(self):
        with connection.cursor() as cursor:
            for word in WORDS:
                compiled, params = Site.objects.none().query.get_compiler('default').compile(
                    folded(Value(word, output_field=CharField())))
                cursor.execute(f'SELECT {compiled}', params)
                self.assertEqual(cursor.fetchone()[0], fold(word), ascii(word))

    def test_what_is_the_same_and_what_is_not(self):
        same = (('İzmir', ('izmir', 'IZMIR', 'İZMİR', 'ızmır', 'Izmir', 'i\u0307zmir')), ('Åsen', ('åsen', 'A\u030asen', 'ÅSEN')),
                ('balık', ('BALIK', 'balik', 'Balık')), ('CO₂', ('co2', 'CO2')), ('SJØVANN', ('sjøvann',)), ('µg/L', ('μG/l',)))
        for word, spellings in same:
            for spelling in spellings:
                self.assertEqual(fold(spelling), fold(word), (word, spelling))
        for one, other in (('çift', 'cift'), ('å', 'a'), ('ø', 'o'), ('ğ', 'g')):
            self.assertNotEqual(fold(one), fold(other))
        self.assertTrue(matches('CİFT', None, '', 'cift'))
        self.assertFalse(matches('x', None, '', 'abc'))


class SearchTests(TestCase):
    """The searches themselves, each with a name every spelling must find."""
    SPELLINGS = ('İzmir', 'izmir', 'IZMIR', 'İZMİR', 'ızmır', 'ÇİFTLİĞİ', 'çiftliği', 'c\u0327iftliği')

    @classmethod
    def setUpTestData(cls):
        cls.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        cls.site = Site.objects.create(name='İzmir Çiftliği', code='IZ')
        Site.objects.create(name='100 % A_B\\C', code='PC')
        cls.hall = ProductionDepartment.objects.create(site=cls.site, name='İzmir Çiftliği', code='HA')
        cls.unit = make_unit('T-01', cls.hall)
        Tank.objects.filter(pk=cls.unit.pk).update(name='İzmir Çiftliği')
        OfficeDepartment.objects.create(name='İzmir Çiftliği', code='OF')

    def setUp(self):
        self.client.force_login(self.root)

    def test_every_spelling_finds_the_name_in_the_database(self):
        for typed in self.SPELLINGS:
            with self.subTest(typed=typed):
                self.assertEqual(list(Site.objects.filter(matching(typed, 'code', 'name'))), [self.site])
                page = self.client.get(reverse('farm:site_list'), {'q': typed})
                self.assertEqual(list(page.context['objects']), [self.site])
                self.assertContains(self.client.get(reverse('core:database_table', args=['sites']), {'q': typed}), 'İzmir Çiftliği')
                self.assertContains(self.client.get(reverse('core:database_table', args=['sites']), {'f_name': typed}),
                                    'İzmir Çiftliği')
        for typed, count in (('%', 1), ('_', 1), ('\\', 1), ('a_b', 1), ('a%b', 0), ('cift', 0), ('0 ％', 1)):
            self.assertEqual(Site.objects.filter(matching(typed, 'name')).count(), count, typed)

    def test_every_spelling_finds_the_name_in_the_lists_filtered_in_python(self):
        for typed in self.SPELLINGS:
            with self.subTest(typed=typed):
                self.assertEqual(len(self.client.get(reverse('hr:officedepartment_list'), {'q': typed}).context['objects']), 1)
                self.assertContains(self.client.get(reverse('farm:production_units'), {'q': typed}), 'T-01')

    def test_every_tab_searches_by_it(self):
        for resource in Resource.registry:
            for field in resource.search_fields:
                resource.model._base_manager.filter(matching('ı%', field)).exists()


class OneRuleTests(SimpleTestCase):
    def test_no_search_compares_letters_another_way(self):
        """No `icontains`, and no `x.lower() in y.lower()`, but in the erasure of a person (its own rule, on purpose)."""
        broken = []
        for app in (*PROJECT_APPS, 'config'):
            for path in Path(settings.BASE_DIR, app).rglob('*.py'):
                name = path.relative_to(settings.BASE_DIR)
                if is_test_module(name) or 'migrations' in name.parts or name.as_posix() in ('core/erasure.py', 'core/find.py'):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if isinstance(node, ast.keyword) and str(node.arg).endswith('__icontains') \
                            or isinstance(node, ast.Constant) and str(node.value).endswith('__icontains') \
                            or isinstance(node, (ast.Name, ast.alias)) and getattr(node, 'id', getattr(node, 'name', '')) == 'IContains' \
                            or isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.In) \
                            and ast.unparse(node.comparators[0]).endswith(('.lower()', '.casefold()')):
                        broken.append(f'{name}:{node.lineno}')
        self.assertEqual(broken, [])
