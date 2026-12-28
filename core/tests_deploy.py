"""The go-live package's files hold together (deploy/, docker/testrunner.Dockerfile stage `web`, docs/ops/): the
production image holds every application, every image a server runs is pinned by digest, and no secret is in the
repository. What the files do is proved by the production stack's workflow (.github/workflows/go-live-stack.yml)."""
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

BASE = Path(settings.BASE_DIR)
DOCKERFILES = [BASE / 'docker' / 'testrunner.Dockerfile', BASE / 'deploy' / 'db' / 'Dockerfile']
COMPOSE = BASE / 'deploy' / 'compose.yml'


def web_stage():
    text = (BASE / 'docker' / 'testrunner.Dockerfile').read_text(encoding='utf-8')
    start = text.index('FROM runner AS web')
    end = text.index('\nFROM ', start + 1)
    return text[start:end]


class WebImageTests(SimpleTestCase):
    def test_the_web_image_holds_every_application_of_the_project(self):
        own = sorted({Path(config.path).relative_to(BASE).parts[0] for config in apps.get_app_configs()
                      if Path(config.path).is_relative_to(BASE)} - {'.venv'})
        self.assertIn('core', own)
        stage = web_stage()
        ignore = (BASE / '.dockerignore').read_text(encoding='utf-8').splitlines()
        for folder in [*own, 'config', 'templates', 'static', 'locale']:
            with self.subTest(folder=folder):
                self.assertIn(f'COPY {folder}/ ./{folder}/', stage)
                self.assertIn(f'!{folder}/', ignore)
        # what runs at start: the chemistry core's expected build (core.E001), the server's files, the grants
        for path in ('chemcore/EXPECTED', 'deploy/web/', 'deploy/db/sql/grants.sql', 'manage.py'):
            self.assertIn(f'COPY {path} ./{path}', stage)

    def test_the_web_image_runs_as_an_unprivileged_user_and_checks_itself(self):
        stage = web_stage()
        self.assertRegex(stage, r'\nUSER balik\n')
        self.assertIn('HEALTHCHECK', stage)
        self.assertIn('collectstatic', stage)
        self.assertIn('"/app/deploy/web/gunicorn.conf.py"', stage)

    def test_a_build_without_a_target_is_still_the_test_runner(self):
        text = (BASE / 'docker' / 'testrunner.Dockerfile').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'^FROM .* AS (\S+)$', text, re.M)[-1], 'tests')


class PinnedImagesTests(SimpleTestCase):
    def test_every_base_image_is_pinned_by_digest(self):
        for dockerfile in DOCKERFILES:
            text = dockerfile.read_text(encoding='utf-8')
            stages = set(re.findall(r'^FROM .* AS (\S+)$', text, re.M))
            for line in re.findall(r'^FROM (\S+)', text, re.M):
                with self.subTest(dockerfile=dockerfile.name, image=line):
                    self.assertTrue(line in stages or re.search(r'@sha256:[0-9a-f]{64}$', line), line)

    def test_every_image_the_stack_pulls_is_pinned_by_digest(self):
        images = re.findall(r'^\s+image:\s*(\S+)', COMPOSE.read_text(encoding='utf-8'), re.M)
        self.assertTrue(images)
        for image in images:
            with self.subTest(image=image):
                # the farm's own images are built from the pinned Dockerfiles above (their tag names the release)
                own = re.fullmatch(r'\$\{[A-Z_]+_IMAGE:-balik-[a-z]+:[a-z0-9.-]+\}', image)
                self.assertTrue(own or re.search(r'@sha256:[0-9a-f]{64}$', image), image)


def services():
    """{name: its block} of deploy/compose.yml's services."""
    text = COMPOSE.read_text(encoding='utf-8')
    body = text[text.index('\nservices:\n'):text.index('\nnetworks:\n')]
    return dict(re.findall(r'^  ([a-z][a-z-]*):\n((?:    .*\n|[ \t]*#.*\n|\s*\n)*)', body, re.M))


class WatchedServicesTests(SimpleTestCase):
    """Every service a farm's server keeps running (not a one-shot, not behind a profile) is watched: the heartbeat
    asks for it healthy (deploy/scripts/heartbeat.sh) and the go-live stack waits for it healthy (deploy/ci/stack.sh).
    The alarm worker sat commented out of the stack for days after it had landed (its slot was written on a branch of
    its own): a service added later cannot be left out of either."""

    def test_the_heartbeat_and_the_stack_watch_every_running_service(self):
        running = sorted(name for name, block in services().items()
                         if 'profiles:' not in block and 'restart: "no"' not in block)
        self.assertIn('alarms', running)
        heartbeat = (BASE / 'deploy' / 'scripts' / 'heartbeat.sh').read_text(encoding='utf-8')
        stack = (BASE / 'deploy' / 'ci' / 'stack.sh').read_text(encoding='utf-8')
        listed = re.search(r'^for service in ([a-z ]+); do$', heartbeat, re.M).group(1)
        self.assertEqual(sorted(listed.split()), running)
        self.assertEqual(sorted(re.search(r'^SERVICES=\(([a-z ]+)\)$', stack, re.M).group(1).split()), running)

    def test_the_alarm_worker_runs_as_the_app_role_restarts_and_checks_its_health(self):
        block = services()['alarms']
        for needed in ('<<: *app\n', 'command: ["python", "manage.py", "run_alarm_worker"]', 'restart: unless-stopped',
                       'test: ["CMD", "python", "manage.py", "alarm_worker_health"]', 'stop_grace_period: 30s'):
            with self.subTest(needed=needed):
                self.assertIn(needed, block)
        self.assertNotIn('DB_USER', block)                     # the app role of *app, never another
        # it sends no mail: neither the mail password nor a mail sign-in
        self.assertIn('secrets: [django_secret_key, django_audit_digest_key, db_app_password]\n', block)
        self.assertIn('EMAIL_HOST_PASSWORD_FILE: ""', block)

    def test_the_jobs_health_is_the_loops_own_verdict(self):
        self.assertIn('test: ["CMD", "sh", "/app/deploy/web/jobs.sh", "health"]', services()['jobs'])


def megabytes(size):
    """'25m' as nginx and compose write it."""
    number, unit = re.fullmatch(r'(\d+)([mg])', size).groups()
    return int(number) * (1024 if unit == 'g' else 1)


def proxy_conf():
    """The proxy's configuration without its comments, its locations {name: text}, and the text outside them."""
    text = (BASE / 'deploy' / 'proxy' / 'templates' / 'farm.conf.template').read_text(encoding='utf-8')
    conf = re.sub(r'(?m)^\s*#.*$', '', text)
    location = r'(?ms)^    location (\S.*?) \{$(.*?)^    \}$'
    return conf, dict(re.findall(location, conf)), re.sub(location, '', conf)


class SlowConnectionTests(SimpleTestCase):
    """What a slow or unfinished connection may hold (SEC-3): never a thread of the web server, which has twelve, only a
    little of the proxy, and that per address. The same numbers with a real nginx: the stack's smoke test."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.conf, cls.locations, cls.outside = proxy_conf()
        cls.proxy = services()['proxy']
        cls.spaces = dict(re.findall(r'(/var/cache/nginx[a-z_/]*):size=(\d+m)', cls.proxy))

    def setting(self, name, text):
        found = re.findall(rf'(?m)^\s*{name} (\S+);', text)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def test_every_body_is_read_whole_by_the_proxy_before_the_web_server_sees_it(self):
        include = (BASE / 'deploy' / 'proxy' / 'templates' / 'farm-proxy.inc.template').read_text(encoding='utf-8')
        self.assertIn('/knowledge/library/', self.locations)
        for name in ('proxy_request_buffering', 'proxy_buffering'):
            self.assertNotRegex(self.conf + include, rf'{name}\s+off')

    def test_one_address_can_never_fill_the_space_the_bodies_wait_in(self):
        library = self.locations['/knowledge/library/']
        most = (megabytes(self.setting('client_max_body_size', library)) * int(self.setting('limit_conn uploads', library))
                + megabytes(self.setting('client_max_body_size', self.outside))
                * int(self.setting('limit_conn sending', self.outside)))
        self.assertLessEqual(most, megabytes(self.spaces['/var/cache/nginx/client_temp']))
        # the library's own limit fits its file, and every other form is above what Django reads of one
        self.assertGreater(megabytes(self.setting('client_max_body_size', library)) * 1024 * 1024,
                           settings.KNOWLEDGE_MAX_FILE_BYTES)
        self.assertGreater(megabytes(self.setting('client_max_body_size', self.outside)) * 1024 * 1024,
                           settings.DATA_UPLOAD_MAX_MEMORY_SIZE)

    def test_one_address_holds_a_third_of_the_web_servers_threads_at_most_with_the_library(self):
        web = (BASE / 'deploy' / 'web' / 'gunicorn.conf.py').read_text(encoding='utf-8')
        threads = 1
        for name in ('WORKERS', 'THREADS'):
            threads *= int(re.search(rf"'GUNICORN_{name}', (\d+)", web).group(1))
        self.assertLessEqual(int(self.setting('limit_conn uploads', self.locations['/knowledge/library/'])), threads / 3)

    def test_downloads_uploads_and_pages_wait_in_spaces_of_their_own(self):
        """In one space they broke each other: the seventh slow download of a large PDF was cut short, and so was every
        page meanwhile."""
        self.assertEqual(set(self.spaces), {'/var/cache/nginx', '/var/cache/nginx/client_temp', '/var/cache/nginx/library_temp'})
        library = self.locations['/knowledge/library/']
        self.assertEqual(self.setting('proxy_temp_path', library), '/var/cache/nginx/library_temp')
        self.assertGreater(megabytes(self.setting('proxy_max_temp_file_size', library)) * 1024 * 1024,
                           settings.KNOWLEDGE_MAX_FILE_BYTES)
        self.assertLess(megabytes(self.setting('proxy_max_temp_file_size', self.outside)),
                        megabytes(self.spaces['/var/cache/nginx']))
        memory = megabytes(re.search(r'memory: (\d+m)', self.proxy).group(1))
        self.assertLessEqual(sum(map(megabytes, self.spaces.values())) + 256, memory)     # and room for nginx itself

    def test_a_silent_connection_is_let_go_after_half_a_minute_and_no_sooner(self):
        """A phone at sea loses its link for some seconds and goes on: nothing here sets a least speed, and a silence of up
        to 30 s is waited for. What is refused is said with 429 and words, never with a server error, which the form reads
        as an answer that was lost."""
        for name in ('client_header_timeout', 'client_body_timeout'):
            self.assertEqual(self.setting(name, self.outside), '30s')
        self.assertEqual(self.setting('limit_conn_status', self.outside), '429')
        for location in ('/', '/knowledge/library/'):
            self.assertIn('error_page 429 @busy;', self.locations[location])


class ProxyAddressTests(SimpleTestCase):
    """The proxy's rules by address (the admin's range, the sign-in's limit) hold for the page the application opens
    (SEC-12). The same with a real nginx: the stack's smoke test."""

    def refused(self, address):
        rules = re.findall(r'(?m)^    if \(\$request_uri ~\* "(.+)"\) \{ return 400; \}$', proxy_conf()[2])
        self.assertEqual(len(rules), 1, 'the server refuses no address by its shape')
        return re.search(rules[0], address, re.IGNORECASE) is not None

    def test_a_path_with_a_dot_segment_is_refused(self):
        for address in ('/x/../y/', '/x/./y/', '/../', '/x/..', '/x/.', '/x/..?page=2', '/x/%2e%2e/y/', '/x/.%2E/y/',
                        '/x/%2e/y/', '/x%2f..%2Fy/', '/x/..%2fy/'):
            with self.subTest(address=address):
                self.assertTrue(self.refused(address))

    def test_every_other_address_is_let_through_dots_in_what_is_searched_for_too(self):
        for address in ('/', '/tasks/', '/tasks/?q=a/../b', '/tasks/?next=/x/./', '/static/js/app.0123456789ab.js',
                        '/reports/reports/1/export.csv', '/x/..a/', '/x/a../', '/x/.../', '/.well-known/x', '/x/1.5/'):
            with self.subTest(address=address):
                self.assertFalse(self.refused(address))


class ProxyLogTests(SimpleTestCase):
    """The proxy's logs say what was asked for, never what was searched for (SEC-7): a search box writes an employee's name
    or a confidential trial's code into the address."""

    def test_the_access_log_keeps_the_path_and_leaves_out_the_query_and_a_mails_key(self):
        conf = proxy_conf()[0]
        logged = re.search(r"(?s)log_format farm (.*?);", conf).group(1)
        for name in ('$request_uri', '$request ', '$request"', '$args', '$query_string', '$http_referer', '$uri', '$arg_'):
            self.assertNotIn(name, logged)
        for name in ('$remote_addr', '$request_method', '$status', '$request_time', '$upstream_status'):
            self.assertIn(name, logged)
        self.assertEqual(set(re.findall(r'access_log (.+?);', conf)), {'/dev/stdout farm', 'off'})
        rows = re.search(r'(?ms)^map \$request_uri \$loggable_path \{$(.*?)^\}$', conf).group(1)
        rules = re.findall(r'(?m)^    "~(.+)" "(.+)";$', rows)
        self.assertIn('default $request_uri;', rows)

        def written(address):
            for rule, value in rules:                     # the first that matches, as nginx takes them
                found = re.search(rule.replace('(?<', '(?P<'), address)
                if found:
                    return re.sub(r'\$\{(\w+)\}', lambda name: found[name[1]], value)
            return address
        for address, line in (('/tasks/', '/tasks/'), ('/tasks/?q=Kari', '/tasks/?...'), ('/?a=1?b=2', '/?...'),
                              ('/accounts/reset/MQ/key-1/', '/accounts/reset/MQ/removed/'),
                              ('/accounts/reset/MQ/key-1/?q=Kari', '/accounts/reset/MQ/removed/'),
                              ('/accounts/login/?next=/accounts/reset/MQ/key-1/', '/accounts/login/?...')):
            with self.subTest(address=address):
                self.assertEqual(written(address), line)

    def test_the_error_log_holds_critical_lines_only(self):
        """nginx writes the whole address, and that of the page before, into every line of it: a long answer, a form too
        large, a refusal. Its form cannot be changed; the access log says the same without them."""
        conf, _locations, outside = proxy_conf()
        self.assertEqual(re.findall(r'(?m)^\s*error_log (.+);$', conf), ['/dev/stderr crit'])
        self.assertLess(outside.index('error_log'), outside.index('server {'))


class SecretsTests(SimpleTestCase):
    def test_the_secrets_and_the_farms_settings_stay_out_of_the_repository(self):
        ignored = (BASE / '.gitignore').read_text(encoding='utf-8').splitlines()
        for path in ('/deploy/secrets/', '/deploy/farm.env'):
            self.assertIn(path, ignored)

    def test_no_key_or_certificate_is_in_the_package(self):
        for path in [*BASE.joinpath('deploy').rglob('*'), *BASE.joinpath('docs', 'ops').rglob('*')]:
            if path.is_file() and 'secrets' not in path.relative_to(BASE).parts:
                with self.subTest(path=str(path.relative_to(BASE))):
                    text = path.read_text(encoding='utf-8', errors='replace')
                    self.assertNotRegex(text, r'-----BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)-----')
                    self.assertNotRegex(text, r'eyJhIjoi[A-Za-z0-9_-]{20,}')      # a Cloudflare tunnel token

    def test_the_example_settings_hold_placeholders_only(self):
        values = [line.split('=', 1)[1] for line in
                  (BASE / 'deploy' / 'farm.env.example').read_text(encoding='utf-8').splitlines()
                  if '=' in line and not line.lstrip().startswith('#')]
        hosts = {host for value in values for host in re.findall(r'\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b', value)}
        self.assertTrue(hosts)
        for host in hosts:
            with self.subTest(host=host):
                self.assertTrue(host.endswith('.invalid'), host)


class WebHealthTests(TestCase):
    def test_the_web_containers_check_asks_a_page_that_reaches_the_database(self):
        """ING-8: the sign-in page alone answers 200 with the database away. The request the check really sends (taken by
        a server of the test's own at gunicorn's address) must read the database when Django answers it."""
        seen, answers = [], [200, 500]

        class Gunicorn(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                self.send_response(answers[len(seen) - 1])
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 8000), Gunicorn)
        server.timeout = 30                      # a script that asks elsewhere fails the test, never hangs it
        thread = threading.Thread(target=lambda: [server.handle_request() for _ in answers])
        thread.start()
        self.addCleanup(server.server_close)
        script = [sys.executable, str(BASE / 'deploy' / 'web' / 'healthcheck.py')]
        codes = [subprocess.run(script, capture_output=True, timeout=30).returncode for _ in answers]
        thread.join(30)
        self.assertEqual(codes, [0, 1])
        path, headers = seen[0]
        self.assertNotEqual(headers.get('Cookie'), seen[1][1].get('Cookie'), 'no session is ever this one')
        with CaptureQueriesContext(connection) as queries:
            answer = self.client.get(path, headers={'cookie': headers.get('Cookie', '')})
        self.assertEqual(answer.status_code, 200)
        self.assertGreater(len(queries), 0, 'with the database away this is a 500')


class AppendOnlyRightsTests(TestCase):
    """deploy/db/sql/grants.sql, run here as the release runs it, against every table whose trigger refuses changes: a new
    one that its REVOKE lists do not name fails here."""

    def rights(self, trigger):
        """{table: [(whether its trigger refuses a DELETE, the rights balik_app has left of UPDATE and DELETE)]} of the
        tables with a trigger of that name."""
        with connection.cursor() as cursor:
            cursor.execute("DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'balik_app') THEN "
                           "CREATE ROLE balik_app; END IF; END $$")          # goes with the test's transaction
            cursor.execute((BASE / 'deploy' / 'db' / 'sql' / 'grants.sql').read_text(encoding='utf-8'))
            # tgtype: 8 is DELETE
            cursor.execute("SELECT c.relname, t.tgtype & 8 > 0, array_remove(ARRAY[CASE WHEN has_table_privilege("
                           "'balik_app', c.oid, 'UPDATE') THEN 'UPDATE' END, CASE WHEN has_table_privilege('balik_app', "
                           "c.oid, 'DELETE') THEN 'DELETE' END], NULL) FROM pg_trigger t JOIN pg_class c ON c.oid = "
                           "t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND "
                           "NOT t.tgisinternal AND t.tgname ~ %s ORDER BY 1", [trigger])
            return {table: (deleted, kept) for table, deleted, kept in cursor.fetchall()}

    def test_the_app_role_may_change_no_row_of_an_append_only_table(self):
        """Only `alarms` keeps UPDATE (its row is locked)."""
        rights = self.rights('_append_only$')
        self.assertGreaterEqual(len(rights), 24)
        self.assertEqual({table: kept for table, (_deleted, kept) in rights.items() if kept}, {'alarms': ['UPDATE']})

    def test_the_app_role_deletes_no_row_that_is_written_once(self):
        """A row that is closed later keeps UPDATE (the trigger holds which columns); one that goes with its parent,
        whose trigger lets a DELETE through, keeps both."""
        rights = self.rights('_written_once$')
        self.assertGreaterEqual(len(rights), 9)
        self.assertEqual({table: kept for table, (deleted, kept) in rights.items() if deleted and kept != ['UPDATE']}, {})
        self.assertEqual({table for table, (deleted, _kept) in rights.items() if not deleted},
                         {'document_pages', 'probe_day_baselines', 'probe_day_catch_ups', 'sensors_binding'})

    def test_the_app_role_writes_nothing_the_migrations_alone_write(self):
        self.rights('_append_only$')
        with connection.cursor() as cursor:
            cursor.execute("SELECT t, r FROM unnest(ARRAY['django_migrations', 'core_kept_tables']) t, "
                           "unnest(ARRAY['INSERT', 'UPDATE', 'DELETE']) r WHERE has_table_privilege('balik_app', t, r)")
            self.assertEqual(cursor.fetchall(), [])


class LastingFunctionsTests(TestCase):
    """deploy/db/sql/functions.sql: nothing a runtime role may call goes on, or lies in the database, after its session."""

    SQL = BASE / 'deploy' / 'db' / 'sql'

    def test_no_runtime_role_makes_a_job_or_a_large_object_and_the_migrations_role_makes_its_jobs(self):
        with connection.cursor() as cursor:
            for role in ('balik_app', 'balik_owner'):                           # they go with the test's transaction
                cursor.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN "
                               f"CREATE ROLE {role}; END IF; END $$")
            wanted = ("SELECT p.proname FROM pg_proc p WHERE p.proname IN ('add_job', 'alter_job', 'delete_job', 'run_job', "
                      "'lo_create', 'lo_creat', 'lo_from_bytea') AND has_function_privilege(%s, p.oid, 'EXECUTE') ORDER BY 1")
            cursor.execute(wanted, ['balik_app'])
            self.assertEqual(len(cursor.fetchall()), 7, 'open by default: else this test proves nothing')
            text = (self.SQL / 'functions.sql').read_text(encoding='utf-8')
            cursor.execute('\n'.join(line for line in text.splitlines() if not line.startswith('\\')))
            cursor.execute(wanted, ['balik_app'])
            self.assertEqual(cursor.fetchall(), [])
            cursor.execute(wanted, ['balik_owner'])
            self.assertEqual([name for name, in cursor.fetchall()], ['add_job', 'alter_job', 'delete_job', 'run_job'])

    def test_it_is_run_at_the_first_start_and_after_an_update_of_the_extension(self):
        first = (self.SQL / 'roles.sql').read_text(encoding='utf-8')
        self.assertLess(first.index('CREATE EXTENSION IF NOT EXISTS timescaledb'), first.index('\n\\ir functions.sql\n'))
        move = (BASE / 'deploy' / 'scripts' / 'timescaledb-move.sh').read_text(encoding='utf-8')
        update = move[move.index('\nupdate() {'):]
        self.assertIn('/../db/sql/functions.sql', update[:update.index('\n}\n')])


class DevelopmentPortsTests(SimpleTestCase):
    """The development stack is reached from its own machine only: its passwords are the development ones, and without an
    address Docker publishes a port on every network the machine is on."""

    def test_every_port_of_the_development_stack_is_published_on_this_machine_alone(self):
        compose = (BASE / 'docker-compose.yml').read_text(encoding='utf-8')
        published = re.findall(r'^    ports:(.*\n(?:      .*\n)*)', compose, re.M)
        self.assertGreaterEqual(len(published), 3)
        for port in (each for block in published for each in re.findall(r'"([^"]+)"', block)):
            with self.subTest(port=port):
                self.assertTrue(port.startswith('127.0.0.1:'), 'Docker publishes a port without an address on every network')


class IngestStopTests(SimpleTestCase):
    """REVIEW-impl-7 I7-2: the ingest's clean stop (sensors-ingest/src/supervisor.rs `run`: the wait for the messages
    kept from a discarded broker session, the writer's final commit and acknowledgements, the DISCONNECTs) runs under
    one deadline, STOP_BUDGET, which ends inside the stop_grace_period Docker gives the container before its SIGKILL,
    in the farm's compose file and in the development one, with 10 s to spare (the signal's handling, the exit). A
    SIGKILL in the middle of the final commit loses the kept messages (their only copy) and has the broker redeliver
    what was committed."""

    def test_the_ingests_stop_budget_ends_inside_its_grace_in_both_compose_files(self):
        source = (BASE / 'sensors-ingest' / 'src' / 'supervisor.rs').read_text(encoding='utf-8')
        found = re.search(r'^pub const STOP_BUDGET: Duration = Duration::from_secs\((\d+)\);$', source, re.M)
        self.assertIsNotNone(found, 'supervisor.rs names no STOP_BUDGET')
        budget = int(found.group(1))
        blocks = {'deploy/compose.yml': services()['ingest'],
                  'docker-compose.yml': re.search(r'^  sensors-ingest:\n((?:    .*\n|[ \t]*#.*\n|\s*\n)*)',
                                                  (BASE / 'docker-compose.yml').read_text(encoding='utf-8'),
                                                  re.M).group(1)}
        for name, block in blocks.items():
            with self.subTest(compose=name):
                grace = re.search(r'^    stop_grace_period: (\d+)s$', block, re.M)
                self.assertIsNotNone(grace, f'{name}: the ingest has no stop_grace_period')
                self.assertLessEqual(budget + 10, int(grace.group(1)))
