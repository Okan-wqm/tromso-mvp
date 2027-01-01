"""The Control centre (core.control, config.control): every table of the database viewer is in one area, what no page does is said in
words and no words outlive their gap, an area whose reader fails says so and takes no other's answer with it, and the pages are for
who may browse the database."""
import ast
from dataclasses import fields
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from config import control as words
from core import control, database, datamap, dates, deleted, query, sealing
from core.testing import LookPages
from farm.health import diseases
from farm.models import Equipment, EquipmentType, ProductionDepartment, Site, System
from farm.tests.helpers import leave_without_site, stock_fish
from farm.tests.test_stock import make_unit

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


class SignTests(TestCase):
    """An area has "Nothing waiting" only where its own pages warn of nothing, and what is counted is what there is."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')

    def setUp(self):
        cache.clear()

    def said(self, key):
        area = next(area for area in control.areas() if area.key == key)
        with sealing.as_viewer(self.admin):
            return [(sign.status, str(sign.text)) for sign in control.signs_of(area, self.admin)[1]]

    def test_every_list_the_storage_page_warns_from_has_its_words(self):
        """A warning added to the store's overview and not here would stand under "Nothing waiting"."""
        from inventory.read import Overview, SiteItem
        warned = {field.name for field in fields(Overview) if isinstance(getattr(Overview(), field.name), list)}
        self.assertEqual(set(words.STORAGE), warned - {'site_items'})
        self.assertLessEqual(set(words.STORAGE_ITEMS), {field.name for field in fields(SiteItem)})

    def test_all_the_store_warns_of_is_said_and_a_lot_in_two_places_is_one(self):
        from inventory.read import Overview
        lot = [SimpleNamespace(lot=SimpleNamespace(pk=1)), SimpleNamespace(lot=SimpleNamespace(pk=1))]
        found = Overview(expired=lot, undelivered=[1], low=[1, 2], over=[1], stranded=lot, leftover=lot, expiring=lot,
                         emptied=[(SimpleNamespace(pk=1), 'feed', None), (SimpleNamespace(pk=1), 'other', None)],
                         site_items=[SimpleNamespace(uncovered=3, expired_used=0), SimpleNamespace(uncovered=0, expired_used=2)])
        lines = [SimpleNamespace(status=status) for status in ('critical', 'warning', 'warning', 'ok')]
        with mock.patch('inventory.read.overview', lambda: found), mock.patch('farm.health.read.waiting_for_store', lambda day: [1]), \
                mock.patch('inventory.feed_plan.plan', lambda: SimpleNamespace(lines=lines, seen=SimpleNamespace(stays=[]))):
            self.assertEqual(self.said('storage'), [
                ('critical', '1 feed to order now'), ('warning', '1 lot past its expiry date'), ('warning', '1 feed fed and never delivered'),
                ('warning', '2 items below their reorder level'), ('warning', '1 place over its capacity'),
                ('warning', '1 lot in a deleted place'), ('warning', '1 lot of medicine left over'), ('warning', '1 lot expires soon'),
                ('warning', '1 emptied place to count'), ('warning', '1 item fed beyond the stock'),
                ('warning', '1 item fed from an expired lot'), ('warning', '1 treatment waiting for its medicine'),
                ('warning', '2 feeds to look at in the feed plan')])

    def test_nothing_waits_in_an_empty_store(self):
        self.assertEqual(self.said('storage'), [])

    def test_a_site_with_fish_that_no_report_is_known_of_is_not_in_order(self):
        self.assertEqual(self.said('reports'), [])
        hall = ProductionDepartment.objects.create(site=Site.objects.create(name='Bergen', code='BG'), name='Hall', code='HA')
        stock_fish(self.admin, make_unit('T-01', hall), 100, '50', days_ago=5)
        self.assertIn(('warning', '1 site not set up for reports'), self.said('reports'))

    def test_every_overdue_report_is_counted_not_those_the_overview_lists(self):
        rows = [SimpleNamespace(overdue=True, deadline=None) for _each in range(12)]
        with mock.patch('reports.due.due', lambda: SimpleNamespace(rows=rows, duties=[], not_set_up=[])):
            self.assertEqual(self.said('reports'), [('warning', '12 overdue')])

    def test_units_critical_and_units_unread_are_both_red(self):
        from alarms import read as alarms
        with sealing.as_viewer(self.admin):
            found = alarms.attention()
        found = SimpleNamespace(**{**{name: getattr(found, name) for name in dir(found) if not name.startswith('_')},
                                   'alarms': 0, 'critical': 2, 'unreadable': 3, 'warning': 1})
        with mock.patch('alarms.read.attention', lambda: found):
            self.assertEqual(self.said('facility')[:3], [('critical', '2 units critical'), ('critical', '3 units cannot be read'),
                                                     ('warning', '1 unit with a warning')])

    def test_a_forgotten_clock_out_needs_a_look(self):
        self.assertEqual(self.said('people'), [])
        with mock.patch('hr.read.muster', lambda moment, limit: (4, [], 2)):
            self.assertEqual(self.said('people'), [('warning', '2 forgotten clock-outs')])


    def test_alarms_nobody_checks_are_the_first_sign_in_the_words_of_the_alarms_page(self):
        """Review 2, V1: with no alarm worker the board said "In order" over the Alarms page's "NOT being checked"."""
        first = self.said('alarms')[0]
        self.assertEqual((first[0], first[1][:33]), ('critical', 'The alarms are NOT being checked:'))
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('alarms:alarm_list')), first[1])

    def test_every_reason_the_alarms_are_not_checked_has_its_words(self):
        from alarms import watch
        since = timezone.now()
        for reason in (watch.NEVER, watch.STOPPED, watch.STALE, watch.FAILING, watch.SENDER, watch.UNDELIVERABLE):
            with self.subTest(reason=reason):
                found = watch.Watch(reason, since, since, since, None, 'outbox', SimpleNamespace(undeliverable=2, last_error=''))
                with mock.patch('alarms.watch.state', lambda: found):
                    self.assertEqual(self.said('alarms')[0], ('critical', found.said))
                self.assertIn('NOT', found.said)
        self.assertEqual(watch.Watch('', since, since, None, None).said, '')

    def test_alarms_that_are_checked_and_not_sent_need_a_look(self):
        from alarms import watch
        now = timezone.now()
        with mock.patch('alarms.watch.state', lambda: watch.Watch('', now, now, None, None)):
            self.assertEqual(self.said('alarms')[0], ('warning', 'Nothing is sent until the push transport is connected.'))
            with mock.patch('alarms.transports.connected_channels', lambda: ['push']):
                self.assertNotIn('Nothing is sent', str(self.said('alarms')))

    def test_recurring_tasks_whose_day_is_not_made_need_a_look(self):
        """Review 2, V2."""
        from tasks.models import TaskSeries
        self.assertEqual(self.said('tasks'), [])
        day = dates.company_today() - timedelta(days=3)
        TaskSeries.objects.create(title='Check the oxygen', site=Site.objects.create(name='Bergen', code='BG'), starts_on=day,
                                  generated_until=day, frequency='daily', interval=1)
        self.assertEqual(self.said('tasks'), [('warning', '1 recurring task not planned up to today')])

    def test_a_feed_plan_that_does_not_count_a_batch_is_not_in_order(self):
        """Review 2, V5: "no feed to order" over a batch whose need is not counted."""
        hall = ProductionDepartment.objects.create(site=Site.objects.create(name='Bergen', code='BG'), name='Hall', code='HA')
        stock_fish(self.admin, make_unit('T-01', hall), 1000, '50', days_ago=5)
        self.assertEqual(self.said('storage'), [('critical', '1 batch whose feed need is not counted')])
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('inventory:feed_plan'), {'ui': 'next'}), 'The feed of 1 batch is not fully counted.')

    def test_what_hangs_in_the_air_of_the_farm_s_structure_is_counted_as_its_lists_count_it(self):
        site = Site.objects.create(name='Bergen', code='BG')
        hall = ProductionDepartment.objects.create(site=site, name='Hall', code='HA')
        self.assertEqual(self.said('facility'), [])
        leave_without_site(ProductionDepartment.objects.create(name='Shed', code='SH', site=site))
        System.objects.create(name='RAS 1', code='R1', site=site, type='hatchery')
        pump = Equipment.objects.create(name='Pump', code='P1', production_department=hall, equipment_type=EquipmentType.objects.first())
        # a link to a deleted system stays, and its pump serves none (EquipmentSystem)
        gone = System.objects.create(name='RAS 2', code='R2', site=site, type='hatchery')
        pump.system_links.create(system=gone)
        System.objects.filter(pk=gone.pk).update(is_deleted=True, deleted_at=timezone.now())
        self.assertEqual(self.said('facility'), [
            ('warning', '1 production department on no site'), ('warning', '1 system in no department'),
            ('warning', '1 system with no water flow stated'), ('warning', '1 piece of equipment in no system')])
        self.client.force_login(self.admin)
        with sealing.as_viewer(self.admin):
            for sign in control.signs_of(words.AREAS[0], self.admin)[1]:
                with self.subTest(sign=sign.text):
                    self.assertEqual(self.client.get(sign.url).status_code, 200)
        self.assertContains(self.client.get(reverse('farm:equipment_list'), {'system': 'none'}), 'Pump')

    def test_a_listed_disease_mattilsynet_was_not_told_of_is_red(self):
        from farm.models import HealthEvent
        self.assertEqual(self.said('health'), [])
        site = Site.objects.create(name='Bergen', code='BG')
        HealthEvent.objects.create(site=site, date=dates.company_today(), kind='lab_result', diagnosis=diseases.NOTIFIABLE[0],
                                   confirmation='suspected')
        self.assertEqual(self.said('health')[0], ('critical', '1 listed disease to notify Mattilsynet of'))

    def test_sites_behind_on_their_controls_and_courses_with_no_end_need_a_look(self):
        with mock.patch('farm.health.controls.behind', lambda: [1, 2]), mock.patch('farm.health.withdrawal.unresolved', lambda: [1]):
            self.assertEqual(self.said('health'), [('warning', '2 sites behind on their health controls'),
                                                   ('warning', '1 old course whose withdrawal has no known end')])

    def test_fish_with_no_water_value_need_a_look(self):
        self.assertEqual(self.said('water'), [])
        hall = ProductionDepartment.objects.create(site=Site.objects.create(name='Bergen', code='BG'), name='Hall', code='HA')
        stock_fish(self.admin, make_unit('T-01', hall), 1000, '50', days_ago=5)
        self.assertIn(('warning', '1 unit with fish and no water value'), self.said('water'))


# Every warning a page writes above its list or its chart (core.listprops.notice with the tone "warning" or "critical"): the area of
# the board that has its sign, or why it has none. A notice added to a page is put here, so no area says "Nothing waiting" over it.
SHOWN = 'of what this page shows now, not of the farm'
FIGURES = 'a reservation on the figures of this page, said of the same batches by the feed plan’s sign'
SETTING = 'a rule the farm set itself, said where it is set: nothing waits for a person'
NOTICES = {
    'alarms/pages.py': {"'clipped'": SHOWN, "'units-unread'": 'alarms', "'units'": 'alarms', "'flood'": 'alarms'},
    'alarms/resources.py': {"'outsiders'": SETTING, "'empty-shift'": 'alarms', "'severity-advice'": SETTING, "'deadband-advice'": SETTING},
    'experiments/resources.py': {"'ending'": 'an experiment’s people are told on its page; the board names no experiment'},
    'farm/feeding/pages.py': {"'clipped'": SHOWN},
    'farm/harvest/batch_plan.py': {"'stand-in'": FIGURES},
    'farm/harvest/plan_page.py': {"'stand-in'": FIGURES, "'outside-table'": FIGURES},
    'farm/health/lists.py': {"'notify'": 'health', "'controls'": 'health'},
    'farm/health/pages.py': {"'unresolved'": 'health'},
    'farm/resources/equipment.py': {"'unlinked'": 'facility'},
    'farm/resources/production_department.py': {"'without-site'": 'facility'},
    'farm/resources/system.py': {"'without-department'": 'facility', "'water-flow'": 'facility'},
    'farm/resources/water_limit.py': {"'missing'": 'water'},
    'farm/resources/water_point.py': {"'shares'": 'water'},
    'farm/water/days_next.py': {"'catching-up'": 'water'},
    'farm/water/page_next.py': {"'sensors-failed'": 'water', "'clipped'": SHOWN},
    'hr/resources/scheduling.py': {"'looser'": SETTING},
    'hr/views.py': {"'shortened'": SHOWN},
    'inventory/feed_plan_page.py': {"'incomplete'": 'storage', "'no-target'": 'storage', "'short'": 'storage', "'stand-in'": 'storage',
                                    "'outside-table'": 'storage', "'plans-not-counted'": 'storage'},
    'inventory/storage_page.py': {"'undelivered'": 'storage', "'uncovered'": 'storage', "'expired-fed'": 'storage', "'stranded'": 'storage'},
    'reports/resources.py': {"'changed'": 'reports', "'duties'": 'reports', "'not-set-up'": 'reports'},
    'sensors/lists.py': {"'uncovered'": 'sensors'},
    'sensors/pages.py': {"'not-sent'": 'alarms'},
    'tasks/resources.py': {"'unplanned'": 'tasks'},
}


class NoticeTests(SimpleTestCase):
    def found(self):
        """{file: {key as written}} of the notices whose tone is, or may be, warning or critical."""
        found = {}
        for app in settings.INSTALLED_APPS:
            for path in sorted((settings.BASE_DIR / app).rglob('*.py')) if '.' not in app else ():
                if 'test' in path.name or {'tests', 'migrations'} & set(path.parts):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if not (isinstance(node, ast.Call) and ast.unparse(node.func) in ('L.notice', 'listprops.notice') and len(node.args) > 1):
                        continue
                    tones = {each.value for each in ast.walk(node.args[1]) if isinstance(each, ast.Constant)}
                    if not tones or tones & {'warning', 'critical'}:          # none written: a variable, which may be either
                        found.setdefault(path.relative_to(settings.BASE_DIR).as_posix(), set()).add(ast.unparse(node.args[0]))
        return found

    def test_every_warning_a_page_writes_has_its_sign_or_its_reason(self):
        self.assertEqual(self.found(), {path: set(keys) for path, keys in NOTICES.items()})

    def test_an_area_named_has_a_reader(self):
        watched = {area.key for area in control.areas() if area.signs is not None}
        named = {said for keys in NOTICES.values() for said in keys.values() if ' ' not in said}
        self.assertEqual(named - watched, set())


class RowsTests(SimpleTestCase):
    def test_about_goes_before_more_than(self):
        """Review 2, V13: "more than" an estimate, which may be too high, is not known."""
        for more, estimated, said in ((False, False, '5'), (True, False, '&gt; 5'), (False, True, '≈ 5'), (True, True, '≈ 5')):
            with self.subTest(more=more, estimated=estimated):
                self.assertEqual(render_to_string('core/_rows.html', {'counts': {'rows': 5, 'more': more, 'estimated': estimated}}).strip(), said)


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

    def test_a_list_too_long_to_ask_row_by_row_ends_where_it_was_told_to(self):
        for at in range(5):
            Site.objects.create(name=f'Site {at}', code=f'S-{at}')
        rows = Site.objects.values_list('name', 'code')
        for most, said in ((4, (4, True, 2)), (5, (5, False, 3)), (9, (5, False, 3))):
            with self.subTest(most=most):
                pages = query.paged(rows, 2, '1', most=most).paginator
                self.assertEqual((pages.count, pages.more, pages.num_pages), said)
        self.assertEqual(list(query.paged(rows, 2, '9', most=4)), [('Site 2', 'S-2'), ('Site 3', 'S-3')])
