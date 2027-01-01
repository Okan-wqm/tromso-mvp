"""The Server page (core.server) and what it is drawn from: the rows the farm server's heartbeat writes of its last run
(deploy/scripts/heartbeat.sh; here on the stand-ins of core.tests_heartbeat), the one role that may write them
(deploy/db/sql/grants.sql), the times the backup agent says (deploy/backup/agent.sh), and the page: how the server is, or that
this is not known. The go-live stack writes them on a real server (deploy/ci/stack.sh, steps roles and heartbeat)."""
import re
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import IntegrityError, connection, transaction
from django.db.utils import ProgrammingError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone, translation

from core import access, navigation, server
from core.models import PlatformSettings, ServerLine
from core.testing import LookPages, NoMidnightInside
from core.tests_backup_agent import AgentCase
from core.tests_heartbeat import INGEST_HEALTHY, KEPT, KEPT_FAIL, LOSS, MAIN, MAIN_FAIL, STAND_IN, TOO_OLD_FOUND, HeartbeatCase

BASE = Path(settings.BASE_DIR)
HEARTBEAT = BASE / 'deploy' / 'scripts' / 'heartbeat.sh'
COPY = 'COPY core_server_lines (name, state, moment, amount) FROM STDIN'
DUMPED, PROVEN = 1798412400, 1798066800                     # 2026-12-27 23:00 and 2026-12-23 23:00 UTC
# The stack's stand-in with the page's part before it: the rows sent to the database and the question they came with are
# kept (the write answers $WRITE_STATUS), and the backup agent says when its jobs last succeeded.
WRITING = """#!/bin/sh
case "$*" in
  *core_server_lines*) cat > "$ROWS"; printf '%s\\n' "$*" > "$ROWS.asked"
    [ "${WRITE_STATUS:-0}" = 0 ] || echo 'ERROR:  permission denied for table core_server_lines'
    exit "${WRITE_STATUS:-0}" ;;
  *"agent.sh times"*) printf '%s\\n' "dump $DUMPED" 'base 1797980400' 'check nonsense'; exit 0 ;;
  *"agent.sh proof-times"*) printf '%s\\n' "proof $PROVEN"; exit 0 ;;
esac
"""


class WrittenTests(HeartbeatCase, TestCase):
    """What a run of the heartbeat writes for the page: each check's name and state, the facts, never a line's words."""

    def setUp(self):
        super().setUp()
        (self.dir / 'compose').write_text(WRITING + STAND_IN.split('\n', 1)[1], encoding='utf-8')
        (self.dir / 'bin' / 'docker').write_text(f'#!/bin/sh\necho {self.dir}\n', encoding='utf-8')     # where its data lies
        (self.dir / 'bin' / 'docker').chmod(0o755)
        self.env.update(ROWS=str(self.dir / 'rows'), DUMPED=str(DUMPED), PROVEN=str(PROVEN))

    def written(self, **env):
        """(the run, its rows {name: (state, moment, amount)}), the rows taken by the database as the heartbeat sends them."""
        done = self.run_heartbeat(**env)
        text = (self.dir / 'rows').read_text(encoding='utf-8')
        self.assertIn(COPY, (self.dir / 'rows.asked').read_text(encoding='utf-8'))
        ServerLine.objects.all().delete()
        with connection.cursor() as cursor, cursor.copy(COPY) as copy:
            copy.write(text)
        self.assertEqual(ServerLine.objects.count(), len(text.splitlines()))
        return done, {line.name: (line.state, line.moment, line.amount) for line in ServerLine.objects.all()}

    def test_each_check_is_written_with_its_state_and_the_facts_beside_them(self):
        done, rows = self.written(PS_ANSWER=INGEST_HEALTHY)
        self.assertEqual(rows['service ingest'][0], 'ok')
        self.assertEqual(rows['service db'][0], 'failing')                         # not there
        self.assertEqual((rows['jobs'][0], rows['backup'][0], rows['kept waiting'][0]), ('ok', 'ok', 'ok'))
        self.assertEqual(rows['certificate tls/fullchain.pem'][0], 'failing')
        self.assertEqual((rows['last dump'][1].timestamp(), rows['last proof'][1].timestamp()), (DUMPED, PROVEN))
        self.assertNotIn('last ship', rows)                                        # the agent named none: not known
        self.assertFalse({'last base', 'last check'} & set(rows))
        self.assertIsNotNone(rows['disk used'][2])
        # one row a check, and every check the run said has its row
        said = {re.sub(r'^(disk|release|service \S+|certificate [^ :]+)\b.*|:.*$', r'\1', line[6:])
                for line in done.stdout.splitlines() if line.startswith(('ok    ', 'FAIL  '))}
        self.assertEqual({name for name, row in rows.items() if row[0]}, said)

    def test_no_word_of_a_line_leaves_the_server(self):
        """The words may name folders, addresses, devices and their messages: only the checks' own names go."""
        _done, rows = self.written(ALL_BAD='1', TOO_OLD_ANSWER=TOO_OLD_FOUND, HEARTBEAT_TOO_OLD_MINUTES='60',
                                   HEARTBEAT_URL=MAIN, HEARTBEAT_FAIL_URL=MAIN_FAIL, UPGRADE_DIR=self.upgrade_left(1))
        text = (self.dir / 'rows').read_text(encoding='utf-8')
        for word in ('dev-7', str(self.dir), 'hc-ping', '://', '/var', 'overdue', 'exit 3', 'unhealthy'):
            self.assertNotIn(word, text)
        self.assertEqual({name for name in rows if '/' in name}, {'certificate tls/fullchain.pem', 'certificate mqtt/server.crt'})
        self.assertEqual({name for name in rows if name.startswith('jobs')},
                         {'jobs loop', 'jobs generate_tasks', 'jobs close_probe_days'})
        self.assertEqual({rows[name][0] for name in ('too old', 'upgrade', 'backup', 'backup proof', 'alarms worker')}, {'failing'})

    def test_a_warning_and_a_thing_not_there_yet_are_told_from_in_order(self):
        self.assertEqual(self.written(KEPT_ANSWER='0 3 0 never 5')[1]['kept waiting'][0], 'warning')
        self.assertEqual(self.written(KEPT_ANSWER='0 0 0 never -1')[1]['kept waiting'][0], 'none')
        rows = self.written(ALL_BAD='1')[1]
        self.assertEqual((rows['alarms dead man'][0], rows['kept loss check'][0]), ('none', 'none'))

    def test_the_worst_of_a_check_s_lines_counts(self):
        """Its own check is set (ok) and its monitor refuses the ping (a failure): not in order."""
        done, rows = self.written(KEPT_ANSWER=LOSS, HEARTBEAT_KEPT_LOSS_URL=KEPT, HEARTBEAT_KEPT_LOSS_FAIL_URL=KEPT_FAIL,
                                  CURL_REFUSE=KEPT_FAIL)
        self.assertEqual(len(self.named('kept loss check', done)), 2, done.stdout)
        self.assertEqual((rows['kept loss check'][0], rows['kept loss'][0]), ('failing', 'warning'))

    def test_a_run_by_hand_writes_nothing(self):
        """`--say` (scripts/go-live.sh, a person looking): a timer that has stopped must not look alive for it."""
        import subprocess
        subprocess.run(['sh', str(HEARTBEAT), '--say'], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertFalse((self.dir / 'rows').exists())

    def test_a_write_that_fails_is_a_failure_of_its_own_said_to_the_monitor(self):
        done = self.run_heartbeat(WRITE_STATUS='1', HEARTBEAT_URL=MAIN, HEARTBEAT_FAIL_URL=MAIN_FAIL)
        self.assertEqual(self.named('server page', done), [
            'FAIL  server page: these lines could not be written for it (ERROR:  permission denied for table core_server_lines)'])
        self.assertIn('server page', done.stdout.splitlines()[-1])
        self.assertIn('server page', self.bodies()[-1])

    def test_the_rows_are_replaced_whole_in_one_transaction_as_the_backup_role(self):
        self.written()
        asked = (self.dir / 'rows.asked').read_text(encoding='utf-8')
        self.assertRegex(asked, r'psql -X -q -1 ')
        self.assertIn('-U balik_backup', asked)
        self.assertLess(asked.index('DELETE FROM core_server_lines'), asked.index(COPY))


class NamesTests(SimpleTestCase):
    """The heartbeat and the page's words are two files: a check one gains and the other does not know fails here."""

    def names(self):
        text = HEARTBEAT.read_text(encoding='utf-8')
        for kind, name in re.findall(r'\b(ok|bad) "([a-z][a-z ]*):', text):        # `service $service: ...` and its like: below
            yield kind, name
        for name in re.findall(r'own_check "([a-z ]+)"', text):
            yield 'bad', name
        for services in re.findall(r'^for service in ([a-z ]+); do$', text, re.M):
            for name in services.split():
                yield 'bad', f'service {name}'
        for name in re.findall(r'^for cert in (.+); do$', text, re.M)[0].split():
            yield 'bad', f'certificate {name}'
        for name in re.findall(r'^ +run ([a-z_]+)', (BASE / 'deploy' / 'web' / 'jobs.sh').read_text(encoding='utf-8'), re.M):
            yield 'bad', f'jobs {name}'
        for names in re.findall(r'^CHECKS="([a-z_ ]+)"$', (BASE / 'deploy' / 'web' / 'jobs.sh').read_text(encoding='utf-8'), re.M):
            for name in names.split():
                yield 'bad', f'jobs {name}'

    def test_every_check_the_heartbeat_names_has_its_words(self):
        found = {name: kind for kind, name in sorted(self.names(), reverse=True)}        # a `bad` of a name wins
        self.assertGreaterEqual(len(found), 38, sorted(found))
        # `server page` is the write itself: when it fails there is no row to show
        nameless = {name for name, kind in found.items()
                    if server.check_of(name).label == name or (kind == 'bad' and not server.check_of(name).wrong)}
        self.assertEqual(nameless, {'server page'})

    def test_a_failing_check_of_the_records_stands_with_the_records_and_says_what_to_do_next(self):
        for name in server.RECORDS:
            with self.subTest(name=name):
                check = server.check_of(f'jobs {name}')
                self.assertEqual(check.group, 'records')
                self.assertRegex(str(check.wrong), 'did not finish. Ask whoever runs the server ')

    def test_no_words_are_kept_for_a_check_that_is_gone(self):
        known = {*server.CHECKS, *(f'service {name}' for name in server.SERVICES), *(f'jobs {name}' for name in [*server.JOBS, *server.RECORDS])}
        self.assertEqual(known - {name for _kind, name in self.names()}, set())
        self.assertEqual({judge for _name, _label, judge in server.FACTS} - known, set())


class AgentTimesTests(AgentCase):
    def test_the_agent_says_when_each_job_last_succeeded(self):
        """A failure is no success, and a mark a full disk left without its text counts by its file's time."""
        (self.state / 'dump.ok').write_text(f'{DUMPED}\n', encoding='utf-8')
        (self.state / 'ship.failed').write_text(f'{DUMPED}\n', encoding='utf-8')
        (self.state / 'base.ok').write_text('', encoding='utf-8')
        done = self.run_agent('times')
        said = dict(line.split() for line in done.stdout.splitlines())
        self.assertEqual((done.returncode, set(said), said['dump']), (0, {'dump', 'base'}, str(DUMPED)), done.stderr)
        self.assertEqual(int(said['base']), int((self.state / 'base.ok').stat().st_mtime))

    def test_a_new_server_has_none(self):
        done = self.run_agent('times')
        self.assertEqual((done.returncode, done.stdout), (0, ''))


class RightsTests(TestCase):
    """deploy/db/sql/grants.sql as the release runs it: the heartbeat's role writes this table's lines, and nothing else
    does or gains by it."""

    def setUp(self):
        with connection.cursor() as cursor:
            for role in ('balik_app', 'balik_backup'):                  # go with the test's transaction
                cursor.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN "
                               f"CREATE ROLE {role}; END IF; END $$")
            cursor.execute((BASE / 'deploy' / 'db' / 'sql' / 'grants.sql').read_text(encoding='utf-8'))

    def as_role(self, role, sql):
        """Whether the role may run this."""
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f'SET LOCAL ROLE {role}')
                cursor.execute(sql)
                cursor.execute('RESET ROLE')
        except ProgrammingError as refused:
            self.assertIn('permission denied', str(refused))
            return False
        return True

    def test_the_heartbeat_s_role_replaces_the_lines_and_does_not_date_them(self):
        self.assertTrue(self.as_role('balik_backup', "INSERT INTO core_server_lines (name, state) VALUES ('disk', 'ok')"))
        self.assertTrue(self.as_role('balik_backup', 'DELETE FROM core_server_lines'))
        self.assertFalse(self.as_role('balik_backup', 'INSERT INTO core_server_lines (name, state, said_at) '
                                                      "VALUES ('disk', 'ok', now())"))
        self.assertFalse(self.as_role('balik_backup', "UPDATE core_server_lines SET state = 'ok'"))

    def test_it_is_the_one_table_that_role_writes(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN "
                           "('r', 'p', 'v', 'm', 'f') AND (has_any_column_privilege('balik_backup', c.oid, 'INSERT, UPDATE') "
                           "OR has_table_privilege('balik_backup', c.oid, 'DELETE, TRUNCATE'))")
            self.assertEqual(cursor.fetchall(), [('core_server_lines',)])

    def test_the_app_reads_the_lines_and_writes_none(self):
        self.assertTrue(self.as_role('balik_app', 'SELECT * FROM core_server_lines'))
        for sql in ("INSERT INTO core_server_lines (name, state) VALUES ('disk', 'ok')",
                    "UPDATE core_server_lines SET state = 'ok'", 'DELETE FROM core_server_lines'):
            self.assertFalse(self.as_role('balik_app', sql), sql)


class TableTests(TestCase):
    def test_a_line_is_a_check_s_state_or_one_fact(self):
        now = timezone.now()
        for wrong in ({'state': ''}, {'state': 'fine'}, {'state': 'ok', 'amount': 3}, {'state': 'ok', 'moment': now},
                      {'state': '', 'moment': now, 'amount': 3}):
            with self.subTest(wrong), self.assertRaises(IntegrityError), transaction.atomic():
                ServerLine.objects.create(name='disk', **wrong)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ServerLine.objects.create(name='http://x', state='ok')
        ServerLine.objects.create(name='disk', state='ok')
        ServerLine.objects.create(name='disk used', amount=40)


class PageTests(NoMidnightInside, LookPages, TestCase):
    CHECKS = {'service web': 'ok', 'disk': 'ok', 'jobs': 'ok', 'backup': 'ok', 'backup proof': 'ok', 'alarms worker': 'ok',
              'upgrade': 'ok', 'sensors silence': 'ok'}

    def setUp(self):
        self.now = timezone.now()
        self.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.signed_in)
        self.url, self.part = reverse('core:server'), reverse('core:server_now')

    def said(self, minutes=2, facts=True, **states):
        """The server's lines as its last run, `minutes` ago, left them."""
        at = self.now - timedelta(minutes=minutes)
        ServerLine.objects.all().delete()
        lines = [ServerLine(name=name, state=state) for name, state in
                 {**self.CHECKS, **{name.replace('_', ' '): state for name, state in states.items()}}.items()]
        if facts:
            lines += [ServerLine(name='last dump', moment=self.now - timedelta(hours=5)),
                      ServerLine(name='last ship', moment=self.now - timedelta(hours=4)),
                      ServerLine(name='last proof', moment=self.now - timedelta(days=3)),
                      ServerLine(name='disk used', amount=41)]
        for line in lines:
            line.said_at = at
            line.save(force_insert=True)

    def state(self):
        with translation.override('en'):
            return server.state(self.now)

    def rows(self, state):
        return {str(row.label): row for _label, rows in state['groups'] for row in rows}

    def figures(self, state):
        return {str(tile.label): tile.figure.replace('\xa0', ' ') for tile in state['tiles']}

    def test_a_server_never_heard_is_said_as_that(self):
        state = self.state()
        self.assertEqual((state['told'].tone, state['groups'], state['tiles']), ('warning', [], []))
        self.assertContains(self.client.get(self.url), 'Nothing has been heard from this server yet.')

    def test_a_server_heard_just_now_is_said_with_the_age_of_each_thing(self):
        self.said()
        state = self.state()
        self.assertEqual((state['told'].tone, state['told'].title), ('ok', 'No check of the server is out of order.'))
        self.assertEqual(self.figures(state), {
            'Heard from the server': '2 minutes ago', 'Last backup': '5 hours ago', 'Last copy off the server': '4 hours ago',
            'Last proven restore': '3 days ago', 'Disk used': '41 %'})
        self.assertEqual({row.said for row in self.rows(state).values()}, {'In order'})

    def test_what_is_wrong_comes_first_in_words_with_what_it_means(self):
        self.said(upgrade='failing', disk='warning', backup='failing')
        state = self.state()
        self.assertEqual((state['told'].tone, state['told'].title), ('critical', '2 checks of the server are not in order.'))
        self.assertEqual(state['told'].items, ['Backups and their copies off the server', 'Upgrade of the program'])
        program = dict((str(label), rows) for label, rows in state['groups'])['The program']
        self.assertEqual([(row.label, row.chip) for row in program[:2]],
                         [('Upgrade of the program', 'critical'), ('Room on the disk', 'warning')])
        self.assertIn('stopped half way', str(program[0].words))
        self.assertEqual([tile.status for tile in state['tiles']], ['', 'critical', 'critical', '', 'warning'])

    def test_a_silent_server_is_not_known_whatever_it_said_last(self):
        self.said(minutes=21)
        state = self.state()
        self.assertEqual(state['told'].tone, 'critical')
        self.assertIn('Nothing has been heard from the server for 21', state['told'].title)
        self.assertEqual({(row.chip, row.said, row.words) for row in self.rows(state).values()},
                         {('stale', 'Not known', 'Last said: In order')})
        figures = self.figures(state)
        self.assertEqual(figures.pop('Heard from the server'), '21 minutes ago')
        self.assertEqual(set(figures.values()), {'Not known'})
        page = self.client.get(self.url)
        self.assertNotContains(page, 'data-status="ok"')
        self.assertNotContains(page, '5 hours')
        self.said(minutes=19)
        self.assertEqual(self.state()['told'].tone, 'ok')

    def test_how_long_is_silent_is_the_owner_s_setting(self):
        self.said(minutes=21)
        PlatformSettings.objects.update(server_silent_minutes=60)
        self.assertFalse(self.state()['silent'])
        self.assertContains(self.client.get(self.url), 'silent after 60 minutes')

    def test_a_word_from_ahead_of_the_clock_is_no_fresh_one(self):
        self.said(minutes=-60)
        state = self.state()
        self.assertTrue(state['silent'])
        self.assertIn('ahead of the clock', state['told'].title)
        self.assertEqual(self.figures(state)['Heard from the server'], 'Not known')

    def test_a_fact_never_told_is_not_made_up(self):
        self.said(facts=False, **{'backup_proof': 'none'})
        self.assertEqual(self.figures(self.state()), {
            'Heard from the server': '2 minutes ago', 'Last backup': 'Not known', 'Last copy off the server': 'Not known',
            'Last proven restore': 'Not yet', 'Disk used': 'Not known'})

    def test_a_check_the_page_has_no_words_for_is_shown_by_its_name(self):
        self.said(**{'something_new': 'failing'})
        self.assertEqual(self.rows(self.state())['something new'].chip, 'critical')

    def test_the_page_says_the_same_in_both_looks_and_three_languages(self):
        self.said(upgrade='failing')
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                pages = self.look_pages(self.url, language=language)
                with translation.override(language):
                    words = (str(server.CHECKS['upgrade'].label), str(server.CHECKS['upgrade'].wrong))
                for page in pages:
                    self.assertIn(f'data-poll="{self.part}"', page)
                    # an age is words, which may wrap: a tile's figure never does, and ran out of it on a phone
                    self.assertEqual((page.count('class="ui-tile-value"'), page.count('ui-tile-figure')), (5, 0))
                    for word in words:
                        self.assertIn(word, page)

    def test_the_part_the_page_asks_for_again_is_its_body_as_it_is_now(self):
        self.said()
        self.assertContains(self.client.get(self.url), 'No check of the server is out of order.')
        self.said(minutes=45)
        part = self.client.get(self.part)
        self.assertContains(part, 'Nothing has been heard from the server for 45')
        self.assertNotContains(part, '<html')

    def test_only_whoever_has_the_right_opens_it_and_nobody_writes_there(self):
        person = get_user_model().objects.create_user('test.person', 'test.person@example.com', 'x')
        self.client.force_login(person)
        self.assertEqual([self.client.get(url).status_code for url in (self.url, self.part)], [403, 403])
        role = Group.objects.create(name='Runs the server')
        role.permissions.add(Permission.objects.get(codename='view_serverline'))
        person.groups.add(role)
        self.assertEqual([self.client.get(url).status_code for url in (self.url, self.part)], [200, 200])
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_it_sits_under_administration_and_in_the_matrix(self):
        place = navigation.place('core.view_serverline')
        self.assertEqual((place.workspace.key, str(place.group.label)), ('company', 'Administration'))
        self.assertEqual(next(area for area in access.areas() if area.model == 'core.ServerLine').actions, ('view',))
