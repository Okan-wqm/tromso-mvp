"""A team place's and a share's window are judged on one clock, the database's (experiments.sealing.live): its start
is written by the database (ExperimentShare.valid_from, db_default=Now()) and the seal's statement asks it with Now().
The Python viewer (experiments.sealing.load) read the same windows on the code's clock, so whenever the two clocks
disagreed a share given a moment ago was "not yet valid" and its raw data refused (403; the company midnight check of
run 47710881272, its clock held just after a midnight the database had passed minutes before), and the sharing page
said Live or Ended by the code's clock. Here the code's clock is held deterministically on the other side of the
database's midnight: before it (the share's and the member's window began after the code's "now") and a day after it
(a share that ends within the hour is still live)."""
from datetime import datetime, time, timedelta
from unittest import mock

from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from core.dates import company_zone
from core.testing import CLOCK, database_now

from .. import sealing as experiment_sealing
from ..models import ExperimentShare, Member
from . import world


def before_the_databases_midnight():
    """A second before the midnight that began the database's day on the company's clock: always behind the database's
    now, a day earlier on the calendar."""
    zone = company_zone()
    midnight = datetime.combine(database_now().astimezone(zone).date(), time.min, tzinfo=zone)
    return midnight - timedelta(seconds=1)


class OneClockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def download(self, user):
        client = Client()
        client.force_login(user)
        return client.get(reverse('experiments:experiment_raw_data', args=[self.experiment.pk]))

    def test_a_share_given_a_moment_ago_is_live_while_the_codes_clock_is_before_the_databases_midnight(self):
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='data', reason='Analysis',
                                       valid_until=database_now() + timedelta(days=5))
        with mock.patch(CLOCK, return_value=before_the_databases_midnight()):
            self.assertEqual(self.download(self.researcher).status_code, 200)
            self.assertIn(self.experiment.pk, experiment_sealing.load(self.researcher).granted['data'])

    def test_a_team_place_begun_a_moment_ago_counts_while_the_codes_clock_is_before_it(self):
        Member.objects.create(experiment=self.experiment, user=self.researcher, role=Member.Role.RESEARCHER,
                              valid_from=database_now() - timedelta(minutes=1))
        with mock.patch(CLOCK, return_value=before_the_databases_midnight()):
            self.assertIn(self.experiment.pk, experiment_sealing.load(self.researcher).team)

    def test_the_sharing_page_says_live_by_the_databases_clock(self):
        # the code's clock a day ahead of the database's (the midnight check's held clock): a share that ends within
        # the hour on the database's clock is live, and may be revoked
        share = ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='data',
                                               reason='Analysis', valid_until=database_now() + timedelta(hours=1))
        client = Client()
        client.force_login(self.lead)
        with mock.patch(CLOCK, return_value=database_now() + timedelta(days=1)):
            page = client.get(reverse('experiments:experiment_sharing', args=[self.experiment.pk]), {'ui': 'classic'})
        self.assertContains(page, 'Live')
        self.assertNotContains(page, 'Ended')
        self.assertContains(page, reverse('experiments:experiment_revoke', args=[self.experiment.pk, share.pk]))


# ---- a cell's day: one clock for the seal and the code that ends a cell ----------------------------------------------
def after_the_databases_midnight(zone):
    """A second after the midnight that ends the database's day on `zone`'s clock: the code's clock a day ahead of the
    database's (the midnight check holds it so)."""
    midnight = datetime.combine(database_now().astimezone(zone).date() + timedelta(days=1), time.min, tzinfo=zone)
    return midnight + timedelta(seconds=1)


class CellDayTests(TestCase):
    """A cell's today is read on one clock, by one function (core.sealing.cell_today, experiments.sealing.today), for the
    seal and for the services that end, replace, start or show a cell. The seal read it on the database's clock
    (`Now()` in its statement) while the release rule ("yesterday at the earliest") read the code's: with the two a
    midnight apart, a tank released yesterday on the code's clock was still hidden as in its cell."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def test_a_tank_released_yesterday_is_seen_again_whatever_the_databases_clock_says(self):
        from farm.models import Tank
        from farm.models.site import zone_of

        from .. import services
        from ..models import Experiment
        zone = zone_of(self.experiment.site)
        held = after_the_databases_midnight(zone)
        tank = self.sealed_tanks[0]
        with mock.patch(CLOCK, return_value=held):
            yesterday = held.astimezone(zone).date() - timedelta(days=1)
            services.release_unit(self.boss, self.placements[0], yesterday, 'The trial no longer needs it',
                                  Experiment.objects.get(pk=self.experiment.pk).version)
            from core import sealing
            with sealing.as_viewer(self.staff):
                self.assertTrue(Tank.objects.filter(pk=tank.pk).exists())

    def test_the_seals_today_is_the_one_the_services_read(self):
        from core import sealing
        from farm.models.site import zone_of
        zone = zone_of(self.experiment.site)
        held = after_the_databases_midnight(zone)
        with mock.patch(CLOCK, return_value=held):
            self.assertEqual(experiment_sealing.today(self.experiment.site), held.astimezone(zone).date())
            self.assertEqual(sealing.cell_today(zone), held.astimezone(zone).date())


class OneDayTests(SimpleTestCase):
    """No code that seals, ends, replaces, starts or shows a cell computes its own today: each asks the one function
    (experiments.sealing.today, core.sealing.cell_today). A day made elsewhere (`site_today`, `local_today`,
    `localdate`, `date.today()`, `now().date()`, `localtime(...).date()`) was on another clock than the seal's."""

    def test_no_cell_code_makes_its_own_today(self):
        self.assertEqual(own_days(), [])

    def test_the_guard_sees_each_way_a_day_is_made(self):
        import ast
        made = {
            "_cell_day(Now())": '_cell_day(Now())',
            "sealing._cell_day(models.functions.Now())": '_cell_day(Now())',
            "day_on(timezone.now(), zone)": 'day_on(now())',
            "sealing.day_on(timezone.now(), ZoneInfo('UTC'))": 'day_on(now())',
            "timezone.now().astimezone(zone).date()": 'astimezone(...).date()',
            "moment.astimezone(zone).date()": 'astimezone(...).date()',
            "TruncDate(Now())": 'TruncDate(Now())',
            "Cast(Now(), DateField())": 'Cast(Now())',
            "_cell_day(Value(timezone.now()))": '_cell_day(now())',
            "RawSQL('SELECT current_date', [])": "'current_date' in SQL",
            "cursor.execute('SELECT CURRENT_DATE')": "'current_date' in SQL",
            "site_today(site)": 'site_today',
            "timezone.localtime(moment).date()": 'localtime(...).date()',
            "date.today()": 'date.today',
        }
        for code, what in made.items():
            with self.subTest(code):
                found = [made_day(node) for node in ast.walk(ast.parse(code)) if made_day(node)]
                self.assertEqual(found[:1], [what])
        for code in ("day_on(event.opened_at, zone)", "Q(valid_until__lte=Now())", "TruncDate('opened_at')",
                     "cell_today(zone)", "sealing.today(site)"):
            with self.subTest(code):
                self.assertEqual([made_day(node) for node in ast.walk(ast.parse(code)) if made_day(node)], [])



# The modules of the cells' code, and the owners of the day rule in them (file, function) with why.
CELL_MODULES = ('core/sealing.py', 'experiments/sealing.py', 'experiments/services.py', 'experiments/read.py',
                'experiments/resources.py', 'experiments/design.py')
DAY_OWNERS = {
    ('core/sealing.py', 'day_on'): 'THE day rule in Python: a moment\'s day on a cell\'s site\'s clock',
    ('core/sealing.py', 'cell_today'): 'THE today of a cell: day_on of the code\'s now',
}
DAY_MAKERS = {'site_today', 'local_today', 'company_today', 'localdate'}


def own_days():
    """['file:function: what'] of the calls in CELL_MODULES that make a day of their own."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    found = []
    for relative in CELL_MODULES:
        tree = ast.parse((root / relative).read_text(encoding='utf-8'))

        def walk(node, where):
            for child in ast.iter_child_nodes(node):
                inner = where
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inner = f'{where}.{child.name}' if where else child.name
                what = made_day(child)
                if what and (relative, (where or '<module>').split('.')[-1]) not in DAY_OWNERS:
                    found.append(f'{relative}:{where or "<module>"}: {what}')
                walk(child, inner)
        walk(tree, '')
    return found


def made_day(node):
    """What a call makes a day of its own with, or ''."""
    import ast
    if not isinstance(node, ast.Call):
        return ''
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''
    if name in DAY_MAKERS:
        return name
    if name == 'today' and isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
            and func.value.id in ('date', 'datetime'):
        return f'{func.value.id}.today'
    if name == 'date' and isinstance(func, ast.Attribute) and isinstance(func.value, ast.Call):
        inner = func.value.func
        inner_name = inner.attr if isinstance(inner, ast.Attribute) else inner.id if isinstance(inner, ast.Name) else ''
        if inner_name in ('now', 'localtime'):
            return f'{inner_name}(...).date()'
    return ''
