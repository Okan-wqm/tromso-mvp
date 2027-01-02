"""The populated upgrade rehearsal's steps inside the test runner's image (scripts/upgrade_rehearsal.sh runs them; CI's
`upgrade` job runs that), against the THROWAWAY database `upgrade_rehearsal` only (it refuses any other):

    fill     with the BASE's code (mounted at /app; this file is the head's, mounted beside it): THE test world
             (core/test_world.py `world`, then the operations' parts the base has: feeding, health, harvest, sensors),
             built as the tests build it, the clock standing at its MOMENT, with an alarm told, snoozed and cleared and
             an experiment shared (`told_and_shared`), and COMMITTED: rows of every kind a farm keeps, for
             the head's migrations to run on. Never the development database (the owner's privacy rule, 2026-11-24:
             the repository is public); every person and address is a fixture value.
    touched  with the HEAD's code, before its migrations: every table its unapplied migrations change that the
             base's database already has (each operation's model, resolved on the state of its point in the plan)
             holds rows (count(*)); one the test world leaves empty fails, unless EMPTY_ALLOWED names it with why. A
             data step (RunPython, RunSQL) names no table: it is said, and its own executor test holds its rows.
    settle   with the HEAD's code, after its migrations: what the head's database checks ask a person to put right once
             (SETTLED, by the warning's id), done as the warning's hint says, and only when the warning is there. A
             warning SETTLED does not know is left for the checks that follow, which then stop the rehearsal.
    crawl    with the HEAD's code, after its migrations: every page reachable from the home page, as the world's
             platform admin, in the classic look (a link to the other look is not followed), up to MAX_PAGES; any
             server error fails.

Only `world` and `ticking`-era names of core.test_world are read from the base (they are what every branch since the
test world has had); a part the base does not have is said and left out, never guessed."""
import os
import re
import sys
from html import unescape
from unittest import mock
from urllib.parse import parse_qsl, urljoin, urlsplit

sys.path.insert(0, '/app')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django  # noqa: E402

django.setup()
from core import sealing  # noqa: E402

sealing.enter_process_system('script upgrade_rehearsal')
from django.conf import settings  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402

DATABASE = 'upgrade_rehearsal'
ADMIN = 'test.admin'
MAX_PAGES = 900
# The project's tables the filled world must hold rows in, at the least (count(*), Django's and TimescaleDB's own left
# out): main d3df2d49's fill gave 119 of 154 (2026-12-28); a world that silently built less fails here (REVIEW-1 of
# core-fixes-6a, CI M3 and L1). Raise it with the world.
MIN_TABLES = 115
# Tables a pending migration may change while the test world leaves them empty, each with why (none yet). The parts the
# world does not build yet (monitoring, stale water, the water page; compressed chunks) are core-fixes-6b.
EMPTY_ALLOWED = {}
# The operations' parts of the test world, after world(), in the order the tests build them (core.tests_newlook_coverage,
# farm.tests.test_farm_dialogs_next): each is built when the base has it.
PARTS = ('feeding_ops_world', 'health_ops_world', 'harvest_ops_world', 'sensors_world')
HREF = re.compile(r'href="([^"#]*)"')
# Never fetched: the sign-out, Django's own admin, files, and the other look.
SKIPPED = ('/logout', '/admin/', '/static/', '/media/')


def refuse_other_databases():
    if connection.settings_dict['NAME'] != DATABASE:
        sys.exit(f'refused: the rehearsal writes only to the throwaway database {DATABASE} (scripts/upgrade_rehearsal.sh)')


def fill():
    """The test world with the base's code, committed."""
    from importlib import import_module

    from django.contrib.auth import get_user_model
    from django.test import Client
    from django.utils import translation

    import_module(settings.ROOT_URLCONF)          # the world's modules resolve their addresses
    from core import test_world
    built, left_out = ['world'], []
    with transaction.atomic(), translation.override('en'), \
            mock.patch('django.utils.timezone.now', return_value=test_world.MOMENT):
        admin = get_user_model().objects.create_superuser(ADMIN, 'test.admin@example.com', 'x')
        made = test_world.world(admin, Client())
        for name in PARTS:
            part = getattr(test_world, name, None)
            if part is None:
                left_out.append(name)
                continue
            part(admin)
            built.append(name)
        told_and_shared(admin)
    refused = [each for each in made if each.rsplit(': ', 1)[-1].startswith('5')]
    print(f'built: {", ".join(built)}; the base has no {", ".join(left_out)}' if left_out else
          f'built: {", ".join(built)}')
    print('posted:', '; '.join(made))
    if refused:
        sys.exit(f'the base\'s own test world answered a server error: {"; ".join(refused)}')
    counts = project_counts()
    held = sorted(table for table, count in counts.items() if count)
    print(f'{len(held)} of {len(counts)} project tables hold rows (count(*)); empty: '
          f'{", ".join(sorted(table for table, count in counts.items() if not count))}')
    if len(held) < MIN_TABLES:
        sys.exit(f'the test world filled {len(held)} project tables, fewer than {MIN_TABLES}: the rehearsal would pass '
                 f'thin (MIN_TABLES)')


def told_and_shared(admin):
    """What no part of the test world makes and a farm in use has, by the base's own services: an alarm told to two
    people at two levels, one message sent and one failed, then snoozed (each kind of notification) and cleared, one still
    open and acknowledged; and an experiment shared with a person for as long as the base lets a share last."""
    from datetime import datetime, timedelta, timezone as utc

    from alarms import services as alarms
    from alarms.models import RecipientRule
    from alarms.transports import Failed, Sent
    from core.test_world import MOMENT
    from django.contrib.auth import get_user_model
    from experiments import services as experiments
    from experiments.models import Member

    second = get_user_model().objects.create_user('test.second', 'test.second@example.com', 'x')
    rules = [RecipientRule.objects.create(user=person, level=level, min_severity='critical', created_by=admin,
                                          updated_by=admin) for level, person in enumerate((second, admin))]
    began = MOMENT - timedelta(hours=5)
    for parameter in ('first', 'second'):
        alarm = alarms.open_alarm(source='system', farm_wide=True, parameter=parameter, severity='critical', at=began,
                                  summary=f'Test alarm of the rehearsal, {parameter}')
        told = alarms.enqueue(alarm, 0, [(second, rules[0])], began)
        alarms.attempt(told[0], Failed('no answer'), began + timedelta(minutes=1))
        alarms.attempt(told[0], Sent('1'), began + timedelta(minutes=2))
        alarms.escalate(alarm, 1, began + timedelta(minutes=10))
        alarms.enqueue(alarm, 1, [(admin, rules[1])], began + timedelta(minutes=10))
        if parameter == 'first':
            alarms.shelve(alarm, admin, 30, 'The probe is being cleaned', at=began + timedelta(minutes=20))
            alarms.unshelve(alarm, admin, at=began + timedelta(minutes=30))
            alarms.clear(alarm, began + timedelta(hours=1), 'restored')
        else:
            alarms.acknowledge(alarm, admin, at=began + timedelta(minutes=15))
    led = Member.objects.filter(user=admin, role=Member.Role.LEAD).select_related('experiment').first()
    # a share begins at the database's clock, which no test holds
    experiments.share(admin, led.experiment, second, ['results'], datetime.now(utc.utc) + timedelta(days=729),
                      'To read the results')


def project_counts(tables=None):
    """{table: count(*)} of the project's tables in the database (every model's, or `tables`), Django's own and
    TimescaleDB's left out."""
    from django.apps import apps
    present = set(connection.introspection.table_names())
    if tables is None:
        tables = {model._meta.db_table for model in apps.get_models(include_auto_created=True)
                  if model._meta.managed and not model._meta.proxy
                  and model._meta.app_label not in ('auth', 'contenttypes', 'sessions', 'admin')}
    found = {}
    with connection.cursor() as cursor:
        for table in sorted(set(tables) & present):
            cursor.execute(f'SELECT count(*) FROM {connection.ops.quote_name(table)}')
            found[table] = cursor.fetchone()[0]
    return found


def _operations(operations):
    """The operations of a migration, a SeparateDatabaseAndState's database operations in their place."""
    from django.db.migrations import SeparateDatabaseAndState
    for operation in operations:
        if isinstance(operation, SeparateDatabaseAndState):
            yield from _operations(operation.database_operations)
        else:
            yield operation


def touched():
    """Step 4's check, by the head before its migrations (the module's docstring)."""
    from django.db.migrations import RunPython, RunSQL
    from django.db.migrations.executor import MigrationExecutor
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    present = set(connection.introspection.table_names())
    tables, unnamed = {}, []
    for migration, _backwards in plan:
        state = executor.loader.project_state((migration.app_label, migration.name), at_end=False)
        for operation in _operations(migration.operations):
            label = f'{migration.app_label} {migration.name}: {operation.describe()}'
            if isinstance(operation, (RunPython, RunSQL)):
                unnamed.append(label)
            else:
                name = (getattr(operation, 'model_name', None) or getattr(operation, 'old_name', None)
                        or getattr(operation, 'name', None))
                try:
                    table = state.apps.get_model(migration.app_label, name)._meta.db_table
                except (LookupError, TypeError, ValueError):
                    table = None                          # a model this plan makes: its table is new
                if table in present:
                    tables.setdefault(table, []).append(label)
            operation.state_forwards(migration.app_label, state)
    counts = project_counts(tables)
    for table, labels in sorted(tables.items()):
        print(f'{table}: {counts.get(table, 0)} rows ({"; ".join(labels)})')
    for label in unnamed:
        print(f'{label}: a data step, no table named (its executor test holds its rows)')
    empty = sorted(table for table in tables if not counts.get(table) and table not in EMPTY_ALLOWED)
    if empty:
        sys.exit('a pending migration changes a table the test world leaves empty, so the rehearsal proves nothing of '
                 f'it: {", ".join(empty)} (build its rows in the world, or name it in EMPTY_ALLOWED with why)')


def name_the_secret_file():
    """sensors.W004: a broker's password file is named mqtt_... (sensors 0029); the name is written in Sensors › Sensor connections."""
    from sensors.models.connection import SECRET_FILE, Connection
    for row in Connection.objects.exclude(secret_file=''):
        if not re.fullmatch(SECRET_FILE, row.secret_file):
            row.secret_file = 'mqtt_ingest'
            row.full_clean()                # the rule the page saves by
            row.save()


# {a database check's id: what a person does about it once after the upgrade}
SETTLED = {'sensors.W004': name_the_secret_file}


def settle():
    """What a person puts right once after this upgrade (the module's docstring)."""
    from django.core.checks import Tags, run_checks
    asked = [found for found in run_checks(tags=[Tags.database], databases=['default']) if found.id in SETTLED]
    for found in asked:
        print(f'{found.id}: {found.msg}\n  done as it says: {found.hint}')
        SETTLED[found.id]()
    print(f'{len(asked)} thing(s) put right by hand after the upgrade')


def crawl():
    """Every page reachable from the home page as the platform admin, after the head's migrations: none answers a
    server error."""
    from django.contrib.auth import get_user_model
    from django.test import Client

    admin = get_user_model().objects.get(username=ADMIN)
    client = Client(raise_request_exception=False)
    client.force_login(admin)
    seen, queue, failed = set(), ['/'], []
    while queue and len(seen) < MAX_PAGES:
        address = queue.pop(0)
        if address in seen:
            continue
        seen.add(address)
        response = client.get(address)
        if response.status_code >= 500:
            failed.append(f'{response.status_code} {address}')
            continue
        if response.status_code != 200 or 'html' not in response.get('Content-Type', ''):
            continue
        for found in HREF.findall(response.content.decode('utf-8', 'replace')):
            target = urljoin(address, unescape(found))
            parts = urlsplit(target)
            if parts.scheme or parts.netloc or not parts.path.startswith('/'):
                continue
            if parts.path.startswith(SKIPPED) or any(key == 'ui' for key, _value in parse_qsl(parts.query)):
                continue
            if target not in seen:
                queue.append(target)
    print(f'crawled {len(seen)} pages, {len(failed)} server errors')
    if failed:
        sys.exit('server errors after the upgrade:\n  ' + '\n  '.join(failed))
    if len(seen) < 100:
        sys.exit(f'only {len(seen)} pages reached: the crawl did not walk the console')


if __name__ == '__main__':
    refuse_other_databases()
    setup_test_environment()            # mail kept in memory, the test client's host allowed: nothing leaves the job
    step = sys.argv[1] if len(sys.argv) > 1 else ''
    if step == 'fill':
        fill()
    elif step == 'touched':
        touched()
    elif step == 'settle':
        settle()
    elif step == 'crawl':
        crawl()
    else:
        sys.exit('usage: upgrade_rehearsal.py fill|touched|settle|crawl')
