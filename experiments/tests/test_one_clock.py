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
from zoneinfo import ZoneInfo

from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from core.dates import company_zone
from core.models import AuditLog
from core.testing import CLOCK, database_now
from farm.models import ProtocolAssignment
from farm.tests.helpers import may_record

from .. import sealing as experiment_sealing
from ..models import Experiment, ExperimentShare, Member, ReplicateUnit
from . import world
from .test_start import StartTestCase


def before_the_databases_midnight(zone=None):
    """A second before the midnight that began the database's day on `zone`'s clock (the company's): always behind the
    database's now, a day earlier on the calendar."""
    zone = zone or company_zone()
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
        with mock.patch(CLOCK, return_value=database_now() + timedelta(days=1)):
            # signed in on the held clock: a day after a sign-in on the real one is past a session's 8 hours (7-G9)
            client.force_login(self.lead)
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


class DayTurnedTests(StartTestCase):
    """The midnight that passes between a check and its write: the code still sees the first day ahead, the trigger
    (experiments 0012, on the database's clock) does not, and refuses to take the placement back. The person got a server
    error; they are told that the day changed, on the form as they filled it in, and nothing is saved. The trial's day 0
    is the database's today here, on the clock of the trial's site, and the code's clock stands a second before it."""

    days_ago = -1
    ZONE = 'UTC'            # the site's: the trigger's day is the site's, never the company's

    def setUp(self):
        held = mock.patch(CLOCK, return_value=before_the_databases_midnight(ZoneInfo(self.ZONE)))
        held.start()
        self.addCleanup(held.stop)
        super().setUp()
        self.assertEqual(self.trial.site.timezone, self.ZONE)
        may_record(self.user)
        self.start()
        self.trial.refresh_from_db()
        self.client.force_login(self.user)

    def stock(self, unit=None, days_ago=10, **fields):
        return super().stock(unit, days_ago=max(days_ago, 0), **fields)            # stocked today, day 0 to come

    def everything(self):
        return (list(ReplicateUnit.all_objects.order_by('pk').values()), list(ProtocolAssignment.all_objects.order_by('pk')
                .values()), Experiment.objects.values().get(pk=self.trial.pk), AuditLog.objects.count())

    def assertSaidAndKept(self, url, **filled):
        before = self.everything()
        for look in ('classic', 'next'):
            with self.subTest(look=look), translation.override('en'):
                response = self.client.post(f'{url}?ui={look}', {'version': self.trial.version, 'reason': 'The pump failed',
                                                                 **filled})
                self.assertContains(response, 'The day changed while you were saving', status_code=422)
                form = response.context['form']
                self.assertEqual({name: str(form[name].value()) for name in filled}, filled)
                self.assertEqual(form['reason'].value(), 'The pump failed')
                self.assertEqual(self.everything(), before)

    def test_a_replacement_from_the_first_day_that_has_come_meanwhile(self):
        placement = ReplicateUnit.objects.get(unit=self.tanks[0])
        self.assertGreater(placement.from_on, experiment_sealing.today(self.trial.site))
        self.assertSaidAndKept(reverse('experiments:experiment_replace', args=[self.trial.pk, placement.pk]),
                               new_unit=str(self.tanks[4].pk), from_day=self.first.isoformat())

    def test_an_end_before_the_first_day_that_has_come_meanwhile(self):
        self.assertSaidAndKept(reverse('experiments:experiment_end', args=[self.trial.pk]),
                               last_day=experiment_sealing.today(self.trial.site).isoformat())


class OneDayTests(SimpleTestCase):
    """No code that seals, ends, replaces, starts or shows a cell computes its own today: each asks the one function
    (experiments.sealing.today, core.sealing.cell_today). A day made elsewhere (`site_today`, `local_today`,
    `localdate`, `date.today()`, `now().date()`, `localtime(...).date()`) was on another clock than the seal's. H2-9 of
    REVIEW-2 of core-fixes-3 widened it: every module of the experiments app and the farm assignment a release ends,
    and a day made of the database's clock (`_cell_day(Now())`, `TruncDate(Now())`, `Cast(Now(), DateField())`,
    `current_date` in raw SQL) or of now by hand (`day_on(timezone.now(), zone)`, `now().astimezone(zone).date()`)."""

    def test_no_cell_code_makes_its_own_today(self):
        self.assertEqual(own_days(), [])

    def test_only_the_seal_names_now_in_the_cells_modules(self):
        # R3-L2 residual of REVIEW-4: whatever form a day is made in (now held in a variable, a DateField against Now(),
        # date_trunc of now() in SQL, utcnow), it starts from a clock named in the code: only core/sealing.py names one
        # in the cells' modules; every other is listed in CLOCK_OWNERS with why it is no cell's day
        self.assertEqual(clocks_named(), [])
        for code in ("moment = timezone.now()\nday_on(moment, zone)", "Q(until_on__lt=Now())",
                     "RawSQL(\"SELECT date_trunc('day', now())\", [])", "datetime.utcnow().date()",
                     "timezone.localdate()"):
            with self.subTest(code):
                self.assertTrue(clocks_in(code))
        self.assertEqual(clocks_in("sealing.today(site)\ntimezone.localtime(moment, zone)\n'now() in prose'\n"), [])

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
                     "cell_today(zone)", "sealing.today(site)", '"""Read at the current_date, AT TIME ZONE."""'):
            with self.subTest(code):
                self.assertEqual(made_days(code), [])
        # R3-L2 of REVIEW-3 of core-fixes-3: what the guard missed
        missed = {
            "from django.utils.timezone import now as clock\nday_on(clock(), zone)": 'day_on(now())',
            "from django.db.models.functions import Now as database_now\n_cell_day(database_now())": '_cell_day(Now())',
            "TruncDay(Now())": 'TruncDay(Now())',
            "Trunc(Now(), 'day')": 'Trunc(Now())',
            "ExtractDay(Now())": 'ExtractDay(Now())',
            "RawSQL(\"SELECT (now() AT TIME ZONE 'UTC')::date\", [])": "'at time zone' in SQL",
            "cursor.execute('SELECT statement_timestamp()')": "'statement_timestamp' in SQL",
        }
        for code, what in missed.items():
            with self.subTest(code):
                self.assertEqual([found for _where, found in made_days(code)][:1], [what])


def cell_modules():
    """The modules of the cells' code: the seal's core, every module of the experiments app (its tests and migrations
    aside), and the farm assignment a release ends (farm.feeding.assignments): REVIEW-2's H2-9, six modules were
    guarded and a day made in another one was not seen."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    found = ['core/sealing.py', 'farm/feeding/assignments.py']
    found += sorted(f'experiments/{path.name}' for path in (root / 'experiments').glob('*.py'))
    return found


# The owners of the day rule in the cells' modules (file, function) with why.
DAY_OWNERS = {
    ('core/sealing.py', 'day_on'): 'THE day rule in Python: a moment\'s day on a cell\'s site\'s clock',
    ('core/sealing.py', 'cell_today'): 'THE today of a cell: day_on of the code\'s now',
    ('core/sealing.py', '_today'): 'THE today of a cell in SQL: _cell_day of the code\'s now, a value written into the '
                                   'seal\'s statement when it is compiled',
    ('experiments/preflight.py', 'report'): 'the go-live report\'s day (the approvals ended by today on the company\'s '
                                            'clock): printed once for the owner, never a cell\'s day',
    ('experiments/rawdata.py', 'filename'): 'the raw-data file\'s name says the day it was made on the company\'s clock: '
                                            'a label, never a cell\'s day',
    ('experiments/forms.py', 'save'): 'an experiment\'s code takes the year of its site\'s today (E-2026-001): a label, '
                                      'never a cell\'s day',
    ('farm/feeding/assignments.py', 'end'): 'the farm\'s day rule for a feeding assignment (farm.stock.dates, the '
                                               'code\'s clock on the unit\'s site): the clock and the zone of '
                                               'core.sealing.cell_today, so a release ends it on the day the seal reads',
}
DAY_MAKERS = {'site_today', 'local_today', 'company_today', 'localdate'}
NOW_CALLS = ('now', 'Now')
DAY_OF = ('_cell_day', 'day_on', 'Cast')                 # and every Trunc* and Extract* (R3-L2 of REVIEW-3)
DATABASE_DAYS = ('current_date', 'localtimestamp', 'now()::date', 'at time zone', 'statement_timestamp',
                 'transaction_timestamp', 'current_timestamp')


def own_days():
    """['file:function: what'] of the calls in the cells' modules that make a day of their own."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    found = []
    for relative in cell_modules():
        for where, what in made_days((root / relative).read_text(encoding='utf-8')):
            if (relative, where.split('.')[-1]) not in DAY_OWNERS:
                found.append(f'{relative}:{where}: {what}')
    return found


def made_days(source):
    """[(where, what)] of the days a module's source makes of its own: its calls and its strings of SQL, a `now` or a
    `Now` imported under another name seen as what it is (R3-L2), prose (a docstring, a bare string) skipped."""
    import ast
    tree = ast.parse(source)
    nows = {name: name for name in NOW_CALLS}             # the name it goes by -> now or Now
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            nows.update({alias.asname: alias.name for alias in node.names if alias.name in NOW_CALLS and alias.asname})
    found = []

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant) and isinstance(child.value.value, str):
                continue
            inner = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = f'{where}.{child.name}' if where else child.name
            what = made_day(child, nows)
            if what:
                found.append((where or '<module>', what))
            walk(child, inner)
    walk(tree, '')
    return found


def _name(func):
    import ast
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''


def made_day(node, nows=None):
    """What a call (or a string of SQL) makes a day of its own with, or ''. `nows`: {its name: now or Now}."""
    import ast
    nows = nows or {name: name for name in NOW_CALLS}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        lowered = node.value.lower()
        said = next((word for word in DATABASE_DAYS if word in lowered), '')
        return f"'{said}' in SQL" if said else ''
    if not isinstance(node, ast.Call):
        return ''
    func = node.func
    name = _name(func)
    if name in DAY_MAKERS:
        return name
    if name == 'today' and isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
            and func.value.id in ('date', 'datetime'):
        return f'{func.value.id}.today'
    of_day = name in DAY_OF or name.startswith(('Trunc', 'Extract'))
    now = next((nows[_name(inner.func)] for argument in node.args for inner in ast.walk(argument)
                if isinstance(inner, ast.Call) and _name(inner.func) in nows), '') if of_day else ''
    if now:
        return f'{name}({now}())'
    if name == 'date' and isinstance(func, ast.Attribute) and isinstance(func.value, ast.Call):
        inner_name = _name(func.value.func)
        if inner_name in nows or inner_name == 'localtime':
            inner_name = nows.get(inner_name, inner_name)

            return f'{inner_name}(...).date()'
        if inner_name == 'astimezone':
            return 'astimezone(...).date()'
    return ''


# Where a clock is named in the cells' modules (file, function), outside core/sealing.py, with why it makes no cell's day.
CLOCK_OWNERS = {
    ('experiments/models.py', 'ExperimentShare'): 'a share\'s window starts on the database\'s clock (valid_from '
                                                  'db_default=Now()): the windows\' clock by decision (H2-9)',
    ('experiments/sealing.py', 'live'): 'a team place\'s and a share\'s window, on the database\'s clock (H2-9)',
    ('experiments/sealing.py', 'ending'): 'a share\'s window: how long until it ends, on the same clock as `live`',
    ('experiments/resources.py', 'page'): 'the sharing page says Live or Ended by the windows\' clock, the database\'s',
    ('experiments/rawdata.py', 'filename'): 'the raw-data file\'s name: a label on the company\'s clock',
    ('experiments/read.py', '_ration_off_diet'): 'the moment a ration\'s policy is read at (its table\'s version), no day',
    ('experiments/services.py', '_touch'): 'the moment a record was changed (updated_at)',
    ('experiments/services.py', 'move_span'): 'the moment the placements were changed (updated_at)',
    ('experiments/services.py', '_leave'): 'the moment the placement was changed or taken back (updated_at, deleted_at)',
    ('experiments/services.py', '_end_bookings'): 'the moment the booking was changed or taken back (updated_at, deleted_at)',
    ('experiments/services.py', 'share'): 'the moment a share was revoked or given (revoked_at)',
    ('experiments/services.py', 'revoke'): 'the moment a share was revoked (revoked_at)',
}
CLOCK_NAMES = ('now', 'Now', 'utcnow')               # and localtime() or localdate() with no moment: the code's now


def clocks_named():
    """['file:function: what'] of every clock named in the cells' modules but core/sealing.py (`clocks_in`), not in
    CLOCK_OWNERS."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    found = []
    for relative in cell_modules():
        if relative == 'core/sealing.py':
            continue
        found += [f'{relative}:{where}: {what}'
                  for where, what in clocks_in((root / relative).read_text(encoding='utf-8'))
                  if (relative, where.split('.')[-1]) not in CLOCK_OWNERS]
    return sorted(set(found))


def clocks_in(source):
    """[(where, what)] of the clocks a module's source names: now, Now, utcnow; a localtime() or localdate() given no
    moment; a clock in SQL (now(), statement_timestamp, clock_timestamp). Prose (a docstring, a bare string) skipped."""
    import ast
    found = []

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant) and isinstance(child.value.value, str):
                continue
            inner = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = f'{where}.{child.name}' if where else child.name
            what = ''
            if isinstance(child, ast.Name) and child.id in CLOCK_NAMES:
                what = child.id
            elif isinstance(child, ast.Attribute) and child.attr in CLOCK_NAMES:
                what = ast.unparse(child)
            elif (isinstance(child, ast.Call) and not child.args and getattr(child.func, 'attr', getattr(
                    child.func, 'id', '')) in ('localtime', 'localdate')):
                what = ast.unparse(child)
            elif isinstance(child, ast.Constant) and isinstance(child.value, str) and any(
                    word in child.value.lower() for word in ('now()', 'statement_timestamp', 'clock_timestamp')):
                what = 'a clock in SQL'
            if what:
                found.append((where or '<module>', what))
            walk(child, inner)
    walk(ast.parse(source), '')
    return found
