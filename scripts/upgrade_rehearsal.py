"""The populated upgrade rehearsal's two steps inside the test runner's image (scripts/upgrade_rehearsal.sh runs them; CI's
`upgrade` job runs that), against the THROWAWAY database `upgrade_rehearsal` only (it refuses any other):

    fill     with the BASE's code (mounted at /app; this file is the head's, mounted beside it): THE test world
             (core/test_world.py `world`, then the operations' parts the base has: feeding, health, harvest), built as
             the tests build it, the clock standing at its MOMENT, and COMMITTED: rows of every kind a farm keeps, for
             the head's migrations to run on. Never the development database (the owner's privacy rule, 2026-11-24:
             the repository is public); every person and address is a fixture value.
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
# The operations' parts of the test world, after world(), in the order the tests build them (core.tests_newlook_coverage,
# farm.tests.test_farm_dialogs_next): each is built when the base has it.
PARTS = ('feeding_ops_world', 'health_ops_world', 'harvest_ops_world')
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
    refused = [each for each in made if each.rsplit(': ', 1)[-1].startswith('5')]
    print(f'built: {", ".join(built)}; the base has no {", ".join(left_out)}' if left_out else
          f'built: {", ".join(built)}')
    print('posted:', '; '.join(made))
    if refused:
        sys.exit(f'the base\'s own test world answered a server error: {"; ".join(refused)}')
    with connection.cursor() as cursor:
        cursor.execute("SELECT relname, n_live_tup FROM pg_stat_user_tables WHERE n_live_tup > 0 ORDER BY relname")
        rows = cursor.fetchall()
    print(f'{len(rows)} tables hold rows')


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
    elif step == 'crawl':
        crawl()
    else:
        sys.exit('usage: upgrade_rehearsal.py fill|crawl')
