"""The Control centre (core.control, config.control): every table of the database viewer is in one area, what no page does is said in
words and no words outlive their gap, an area whose reader fails says so and takes no other's answer with it, and the pages are for
who may browse the database."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from config import control as words
from core import control, database, datamap, deleted, sealing
from core.testing import LookPages
from farm.models import ProductionDepartment, Site

BOARD = reverse('core:control_board')


class AreasTests(SimpleTestCase):
    def test_every_table_of_the_viewer_is_in_one_area(self):
        """`area_of` refuses a table no area holds, and one two hold: a new app, or a new module of the farm, is put in one."""
        held = [model for area in control.areas() for model in area.models]
        self.assertCountEqual(held, [table.model for _label, tables in database.sections() for table in tables])
        self.assertEqual(len(held), len(set(held)))
        for area in control.areas():
            with self.subTest(area=area.key):
                self.assertTrue(area.models, 'an area with no table')
                modules = {(model._meta.auto_created or model).__module__ for model in area.models}
                for each in area.holds:
                    self.assertTrue(any(module == each or module.startswith(f'{each}.') for module in modules), each)

    def test_a_table_no_area_holds_is_refused(self):
        with mock.patch.object(control, 'areas', lambda: words.AREAS[1:]), self.assertRaisesMessage(LookupError, 'is in 0 areas'):
            control.area_of(Site)

    def test_what_no_page_does_is_said_in_words_and_no_words_outlive_their_gap(self):
        paths = datamap.Paths()
        gaps = {label for label, model in paths.models.items() if database.find(model._meta.db_table) is not None
                for verdict in paths.resolve(label)['verdicts'].values() if getattr(verdict, 'kind', '') == 'gap'}
        self.assertEqual(set(words.GAPS) - gaps, set(), 'words for a gap that is closed: take them out')
        self.assertEqual(gaps - set(words.GAPS), set(), 'a gap the farm reads no words of: write them, or close it')

    def test_a_kind_left_out_of_the_deleted_records_is_one_that_is_deleted_softly(self):
        softly = {model._meta.label for model in datamap.project_models() if issubclass(model, deleted.AuditedModel)}
        self.assertEqual(set(words.NOT_LISTED) - softly, set())


class ControlTests(LookPages, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        cls.site = Site.objects.create(name='Bergen', code='BG')
        cls.hall = ProductionDepartment.objects.create(site=cls.site, name='Hatchery hall', code='HH')

    def setUp(self):
        self.client.force_login(self.admin)

    def line(self, key):
        return next(line for line in self.client.get(BOARD).context['lines'] if line['area'].key == key)

    def test_the_page_stands_at_once_with_a_way_into_every_area_and_asks_for_its_board_once(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('core:control'), {'ui': look})
                self.assertContains(page, f'data-poll="{BOARD}"')
                self.assertContains(page, 'data-poll-state="loading"')
                for area in control.areas():
                    self.assertContains(page, f'href="{reverse("core:control_area", args=[area.key])}"')
        board = self.client.get(BOARD)
        self.assertEqual((board['X-Poll-Next'], board['Cache-Control']), ('', 'no-store'))

    def test_every_area_opens_and_every_line_of_the_board_counts_what_it_holds(self):
        board = self.client.get(BOARD)
        self.assertEqual(len(board.context['lines']), len(control.areas()))
        self.assertEqual(board.context['total']['kinds'], sum(len(area.models) for area in control.areas()))
        facility = self.line('facility')
        with sealing.as_viewer(self.admin):
            self.assertEqual(facility['rows'], sum(database.find(model._meta.db_table).counts()['rows']
                                                   for model in facility['area'].models))
        for area in control.areas():
            with self.subTest(area=area.key):
                page = self.client.get(reverse('core:control_area', args=[area.key]))
                self.assertEqual(len(page.context['kinds']), len(area.models))
        self.assertEqual(self.client.get(reverse('core:control_area', args=['nothing'])).status_code, 404)

    def test_what_needs_a_look_comes_first(self):
        found = {'tasks': control.WARNING, 'water': control.CRITICAL, 'people': control.OK}
        with mock.patch.object(control, 'signs_of', lambda area, user: (found.get(area.key, control.NONE), [])):
            lines = self.client.get(BOARD).context['lines']
        self.assertEqual([line['area'].key for line in lines[:3]], ['water', 'tasks', 'people'])

    def test_an_area_that_cannot_be_read_says_so_and_takes_no_other_with_it(self):
        def broken(user):
            raise RuntimeError('no answer')
        areas = tuple(control.Area(area.key, area.label, area.icon, area.holds, broken if area.key == 'tasks' else area.signs)
                      for area in words.AREAS)
        with mock.patch.object(words, 'AREAS', areas), self.assertLogs('core.control', 'ERROR') as said:
            page = self.client.get(BOARD)
        self.assertEqual(page.status_code, 200)
        first = page.context['lines'][0]
        self.assertEqual((first['area'].key, first['status'], str(first['signs'][0].text)),
                         ('tasks', 'critical', 'Could not be read'))
        self.assertIn('tasks', said.output[0])

    def test_an_area_nothing_watches_is_never_said_to_be_in_order(self):
        for area in control.areas():
            if area.signs is None:
                with self.subTest(area=area.key):
                    self.assertEqual(control.signs_of(area, self.admin), (control.NONE, []))

    def test_a_deleted_record_is_counted_and_leads_to_its_list(self):
        Site.objects.create(name='Gone', code='GO').soft_delete(self.admin)
        line = self.line('facility')
        self.assertEqual(line['deleted'], 1)
        self.assertContains(self.client.get(BOARD), f'href="{reverse("core:deleted")}?area=facility"')
        shown = self.client.get(reverse('core:control_area', args=['facility']), {'show': 'deleted'})
        self.assertEqual([kind.model for kind in shown.context['kinds']], [Site])

    def test_a_kind_leads_to_its_page_its_add_and_its_table(self):
        page = self.client.get(reverse('core:control_area', args=['facility']))
        kind = next(kind for kind in page.context['kinds'] if kind.model is Site)
        self.assertEqual((kind.page['url'], kind.add, kind.mending),
                         (reverse('farm:site_list'), reverse('farm:site_create'), control.EDITED))
        self.assertContains(page, f'href="{reverse("core:database_table", args=["sites"])}"')
        self.assertEqual(self.client.get(kind.page['url']).status_code, 200)

    def test_every_page_a_kind_leads_to_answers(self):
        seen = set()
        with sealing.as_viewer(self.admin):
            kinds = [kind for area in control.areas() for kind in control.kinds_of(area, self.admin, counted=False)]
        for url in {url for kind in kinds for url in ((kind.page or {}).get('url'), kind.add) if url}:
            seen.add(url)
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        self.assertGreater(len(seen), 60)

    def test_the_search_finds_a_page_a_kind_and_a_record(self):
        page = self.client.get(reverse('core:control'), {'q': 'hatchery'})
        self.assertEqual([each['name'] for group in page.context['records'] for each in group['records']], ['Hatchery hall (HH)'])
        self.assertContains(page, f'href="{reverse("farm:productiondepartment_detail", args=[self.hall.pk])}"')
        page = self.client.get(reverse('core:control'), {'q': 'production departments'})
        self.assertIn(reverse('farm:productiondepartment_list'), [each['url'] for each in page.context['pages']])
        self.assertIn(ProductionDepartment, [kind.model for kind in page.context['kinds']])
        nothing = self.client.get(reverse('core:control'), {'q': 'zzz-no-such-thing'})
        self.assertEqual((nothing.context['pages'], nothing.context['kinds'], nothing.context['records']), ([], [], []))

    def test_who_may_not_browse_the_database_opens_none_of_it(self):
        somebody = get_user_model().objects.create_user('somebody', 'somebody@example.com', 'x')
        self.client.force_login(somebody)
        for url in (reverse('core:control'), BOARD, reverse('core:control_area', args=['facility'])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('core:control')).status_code, 302)


class QuickCountTests(TestCase):
    """The counts of a page that counts every table (core.database.Table.counts, `quick`)."""

    def test_a_big_table_is_said_as_an_estimate_its_deleted_rows_as_they_are(self):
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        Site.objects.create(name='Bergen', code='BG')
        Site.objects.create(name='Gone', code='GO').soft_delete(admin)
        table = database.find('sites')
        with sealing.as_viewer(admin):
            self.assertEqual(table.counts(quick=True), {'rows': 2, 'deleted': 1, 'estimated': False})
            with mock.patch.object(database, 'estimates', lambda: {'sites': 1_234_567}):
                self.assertEqual(table.counts(quick=True), {'rows': 1_200_000, 'deleted': 1, 'estimated': True})
                self.assertEqual(table.counts(), {'rows': 2, 'deleted': 1, 'estimated': False})
            self.assertEqual(database.find('suppliers').counts(quick=True), {'rows': 0, 'deleted': 0, 'estimated': False})
