"""The one command that moves a farm to a new release, and the one that goes back (deploy/scripts/upgrade.sh), on a farm
of stand-ins: `git` and `docker` are one small program that keeps the releases, the services, the database and its
backups as files, so that what the script did is seen in them, and a server can stop in the middle of any command. The
folders of the volumes are real ones: the exchange of the data on the way back is the script's own. The go-live stack
runs the same script on the real stack (deploy/ci/stack.sh, step upgrade)."""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

BASE = Path(settings.BASE_DIR)
SCRIPT = BASE / 'deploy' / 'scripts' / 'upgrade.sh'
RUNBOOK = (BASE / 'docs' / 'ops' / 'upgrade.md').read_text(encoding='utf-8')
RELEASES = {'r1': '1' * 40, 'plain': '2' * 40, 'broken': '3' * 40, 'r2': '4' * 40}          # in the order they were made
MOMENT = '2026-12-28 20:31:05.123456+00'
STAND_IN = r'''#!/usr/bin/env -S python3 -IS
"""`git` and `docker` of a farm that is files: $FARM/state.json, $FARM/releases/<commit>/deploy, $FARM/volumes."""
import json, os, shutil, signal, sys, time
from pathlib import Path
farm = Path(os.environ['FARM'])
state = json.loads((farm / 'state.json').read_text())
words, line = sys.argv[1:], ' '.join(sys.argv[1:])
name = Path(sys.argv[0]).name
with (farm / 'calls').open('a') as calls:
    calls.write(f'{name} {line}\n')
def keep(): (farm / 'state.json').write_text(json.dumps(state))
def end(text='', status=0):
    keep()
    if text: print(text)
    sys.stdout.flush()
    sys.exit(status)
def here(variable): return os.environ.get(variable) and os.environ[variable] in f'{name} {line}'
if here('FAILS_AT'): end('it failed', 1)
if here('WAITS_AT'):
    (farm / 'waiting').touch()
    while not (farm / 'go').exists(): time.sleep(0.05)
def stop_the_server():
    keep()
    os.killpg(os.getpgrp(), signal.SIGKILL)
if here('STOPS_BEFORE'): stop_the_server()
releases = state['releases']
volume = lambda name: farm / 'volumes' / name / '_data'
def database(folder=None): return json.loads(((folder or volume('farm_pgdata')) / 'db.json').read_text())
def migration(number): return f'farm/migrations/{number:04}_made.py'
def write(data, folder=None): ((folder or volume('farm_pgdata')) / 'db.json').write_text(json.dumps(data))

if name == 'git':
    if words[0] == 'fetch': end()
    if words[0] == 'status': end(os.environ.get('CHANGED', ''))
    if words[0] == 'describe': end(next(tag for tag, commit in releases.items() if commit == state['head']))
    if words[0] == 'diff': end('+NEW_SETTING=1')
    if words[0] == 'ls-tree': end('manage.py\n' + '\n'.join(migration(n) for n in range(1, state['migrations'][words[-1][0]] + 1)))
    if words[0] == 'merge-base':
        order = list(releases.values())
        end(status=0 if order.index(words[2]) <= order.index(words[3]) else 1)
    if words[0] == 'show':
        commit, _, path = words[1].partition(':')
        file = farm / 'releases' / commit / path
        end(file.read_text() if file.exists() else '', 0 if file.exists() else 128)
    if words[0] == 'checkout':
        state['head'] = releases.get(words[-1], words[-1])
        shutil.copytree(farm / 'releases' / state['head'] / 'deploy', farm / 'farm' / 'deploy', dirs_exist_ok=True)
        (farm / 'farm/deploy/release').unlink()                                          # made anew, as git does, under the umask
        (farm / 'farm/deploy/release').write_text(state['head'])
        end()
    if words[0] == 'rev-parse':
        if words[-1] == 'HEAD': end(state['head'])
        wanted = words[-1].removesuffix('^{commit}')
        commit = releases.get(wanted.removeprefix('refs/tags/')) if wanted.startswith('refs/tags/') \
            else next((each for each in releases.values() if each.startswith(wanted)), '')
        end(commit or '', 0 if commit else 1)
    end(f'git {line}: not known here', 99)

settings = dict(each.split('=', 1) for each in (farm / 'farm/deploy/farm.env').read_text().splitlines() if '=' in each)
image_of = lambda service: settings[{'db': 'DB_IMAGE', 'backup': 'BACKUP_IMAGE', 'proof': 'BACKUP_IMAGE', 'ingest': 'INGEST_IMAGE'}.get(service, 'WEB_IMAGE')]
if words[0] == 'run': end(os.environ.get('NEW_DATABASE', 'PostgreSQL 17 TimescaleDB 2.32.1') if words[4].endswith(':r2') else 'PostgreSQL 17 TimescaleDB 2.32.1')
if words[0] == 'pull': end()
if words[0] == 'inspect': end(state['services']['web'][0] if words[-1] == 'web-1' else '', 0 if words[-1] == 'web-1' else 1)
if words[0] == 'wait': end(str(state['release_exit']))
if words[:2] == ['image', 'inspect']: end()
if words[0] == 'volume':
    folder = volume(words[-1])
    if words[1] == 'create': folder.mkdir(parents=True)
    if words[1] == 'rm': shutil.rmtree(folder.parent, ignore_errors=True)
    end(str(folder), 0 if folder.parent.exists() or words[1] == 'rm' else 1)          # Docker knows the volume, not its folder
assert words[0] == 'compose', line
words = words[3:]
if words[0] == '--env-file':                                                             # one more, whose lines win
    settings |= dict(each.split('=', 1) for each in Path(words[1]).read_text().splitlines())
    words = words[2:]
if words[0] == '--profile': words = words[2:]
command, rest = words[0], ' '.join(words[1:])
services = state['services']
if command == 'config': end('nginx@sha256:1' if '--images' in rest else '\n'.join(['release', *services]) if '--services' in rest else '')
if command == 'build': end()
if command == 'stop':
    for service in words[1:] or services: services[service][1] = 'exited'
    end()
if command == 'ps' and words[1] == '-aq': end(f'{words[2]}-1' if words[2] == 'release' or words[2] in services else '')
if command == 'ps': end('\n'.join(f'{service} {how} {os.environ.get("HEALTH", "healthy") if how == "running" else ""}' for service, (image, how) in services.items()))
if command == 'logs': end(state['log'])
if command == 'up':
    if words[-1] == 'db':
        services['db'] = [image_of('db'), 'running']
        end()
    if '--remove-orphans' in words: services.pop('new-service', None)
    alone = words[-1] == 'release'                                                       # made and started; how it ended: `docker wait`
    def over(text, status):
        state['release_exit'] = status
        end(text, 0 if alone else status)
    services['db'] = [image_of('db'), 'running']
    data, wanted = database(), state['migrations'][state['head'][0]]
    refuses = os.environ.get('RELEASE_REFUSES')
    state['log'] = 'release: check --deploy'
    if refuses: over('release: (core.E011) refused', 1)
    state['log'] += '\nrelease: migrate\n' + ('  No migrations to apply.' if data['migrations'] == wanted else '  Applying ...')
    assert data['migrations'] <= wanted, 'an old release on a new database'
    data['migrations'] = wanted
    write(data)
    if here('STOPS_AFTER'): stop_the_server()
    if state['head'] == releases['broken']: over('service "release" did not complete successfully: exit 1', 1)
    state['log'] += '\nrelease: done'
    if alone: over('', 0)
    for service in services: services[service] = [image_of(service), 'running']
    end()
if command == 'run':
    if 'prepare-pitr' in rest:
        kept = volume(words[words.index('-v') + 1].split(':')[0])
        write(json.loads((farm / 'moment.json').read_text()), kept)
        (kept / 'recovery.signal').touch()
        (kept / 'PG_VERSION').write_text('17')
    if 'base.tar.gz' in rest: end(status=0 if state['base'] else 1)
    if 'withdrawal_ends' in rest:
        # one withdrawal: its end is the running image's rule's, or its floor's
        image = image_of('manage').rpartition(':')[2]
        data = database()
        now = max(state['ends'][image], data.get('floor', ''))
        if 'test -f' in rest: end('there' if image not in os.environ.get('WITHOUT_ENDS', '').split() else 'missing')
        folder = Path(words[words.index('-v') + 1].split(':')[0])
        if ' dump ' in rest:
            (folder / 'before.json').write_text(now)
            end('1 withdrawals and 0 fasts written to /ends/before.json.')
        assert not any(services[name][1] == 'running' for name in ('web', 'jobs')), 'compared while somebody can use the ends'
        was = (folder / 'before.json').read_text()
        if now < was and '--floor' in words:
            write({**data, 'floor': was})
            end('1 floors set, 1 of them hold')
        end(f'EARLIER\tT-01\tB-26\tMedicine\tlast day 2026-12-20\twas {was}\tnow {now}\nCommandError: An end moved EARLIER' if now < was
            else '1 withdrawals compared: 0 would end earlier or hold nobody any more.', int(now < was))
    end()
assert command == 'exec', line
sys.stdin.read()                                                                         # as docker compose exec does: all it is given
assert services[words[2]][1] == 'running', 'asked while it is stopped: ' + line
if rest.startswith('-T backup'):
    if ' now' in rest: state['base'] = 'balik-20261228T203000Z'
    end('/backups/base/' + state['base'] if 'ls -1d' in rest else '')
data = database()
if 'clock_timestamp()' in rest: end(os.environ['MOMENT'])
if 'pg_current_xact_id()' in rest: end('4711')
if 'pg_switch_wal()' in rest:
    (farm / 'moment.json').write_text(json.dumps(data))
    end('000000010000000000000007')
if 'last_archived_wal' in rest: end(os.environ.get('ARCHIVED', '000000010000000000000007'))
if 'default_version' in rest or 'extversion' in rest: end(data.get('holds', 'PostgreSQL 17 TimescaleDB 2.32.1'))
if "'/migrations/'" in rest: end('\n'.join(['auth/migrations/0001_initial.py', *(migration(n) for n in range(1, data['migrations'] + 1))]))
if 'django_migrations' in rest: end(f'{data["migrations"]} {data["migrations"]}')
if 'pg_is_in_recovery()' in rest:
    (volume('farm_pgdata') / 'recovery.signal').unlink(missing_ok=True)
    end('f')
if 'audit_log' in rest: end(str(len(data['rows'])))
if 'sensors_reading' in rest: end('1234')
if '.sql' in rest: end()
end(f'{line}: not known here', 99)
'''
HEARTBEAT = 'printf "ok    service db healthy\\n%s\\n" "${LINES:-ok    kept waiting: no kept message waiting to be written}"\n' \
            'case "${LINES:-}" in FAIL*) exit 1 ;; esac\n'
ENV = 'COMPOSE_PROJECT_NAME=farm\nWEB_IMAGE=balik-web:r1\nDB_NAME=balik\nDB_IMAGE=balik-db:r1\nBACKUP_IMAGE=balik-backup:r1\n' \
      'INGEST_IMAGE=balik-ingest:r1\nCOMPANY_TIME_ZONE=UTC\nEMAIL_HOST=smtp.example.invalid\n'
SERVICES = ('db', 'web', 'jobs', 'alarms', 'proxy', 'mosquitto', 'ingest', 'backup', 'proof')
OF_THE_FARM = ('web', 'jobs', 'alarms', 'ingest')                                           # what writes, so what step 5 stops


class UpgradeCase(SimpleTestCase):
    def setUp(self):
        self.farm = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.farm, ignore_errors=True)
        for commit in RELEASES.values():
            scripts = self.farm / 'releases' / commit / 'deploy' / 'scripts'
            scripts.mkdir(parents=True)
            shutil.copy(SCRIPT, scripts / 'upgrade.sh')
            (scripts / 'heartbeat.sh').write_text(HEARTBEAT, encoding='utf-8')
            (scripts / 'check-roles.sh').write_text('echo "every role holds"\n', encoding='utf-8')
            (scripts.parent / 'compose.yml').write_text('services: {}\n', encoding='utf-8')
            (scripts.parent / 'release').write_text(commit, encoding='utf-8')
        self.deploy = self.farm / 'farm' / 'deploy'
        shutil.copytree(self.farm / 'releases' / RELEASES['r1'] / 'deploy', self.deploy)
        (self.deploy / 'farm.env').write_text(ENV, encoding='utf-8')
        (self.deploy / 'farm.env').chmod(0o600)
        self.volume('farm_pgdata').mkdir(parents=True)
        (self.volume('farm_pgdata') / 'PG_VERSION').write_text('17', encoding='utf-8')
        self.write_rows(['before'], 10)
        self.keep({'releases': RELEASES, 'head': RELEASES['r1'], 'log': '', 'base': '',
                   'migrations': {'1': 10, '2': 10, '3': 11, '4': 12}, 'release_exit': 0,
                   'ends': {name: '2027-01-20' for name in RELEASES},
                   'services': {name: [f'balik-{name}:r1', 'running'] for name in SERVICES}})
        (self.farm / 'bin').mkdir()
        for name, text in {'git': STAND_IN, 'docker': STAND_IN, 'sync': '#!/bin/sh\n'}.items():
            path = self.farm / 'bin' / name
            path.write_text(text, encoding='utf-8')
            path.chmod(0o755)

    def keep(self, state):
        (self.farm / 'state.json').write_text(json.dumps(state), encoding='utf-8')

    @property
    def state(self):
        return json.loads((self.farm / 'state.json').read_text(encoding='utf-8'))

    def volume(self, name):
        return self.farm / 'volumes' / name / '_data'

    def write_rows(self, rows, migrations, **more):
        (self.volume('farm_pgdata') / 'db.json').write_text(json.dumps({'rows': rows, 'migrations': migrations, **more}), encoding='utf-8')

    def rows(self, volume='farm_pgdata'):
        return json.loads((self.volume(volume) / 'db.json').read_text(encoding='utf-8'))['rows']

    def env(self, **env):
        return {**{name: value for name, value in os.environ.items() if not name.startswith('DB_')}, 'PATH': f'{self.farm / "bin"}:{os.environ["PATH"]}', 'FARM': str(self.farm), 'MOMENT': MOMENT,
                'UPGRADE_DIR': str(self.farm / 'upgrade'), 'UPGRADE_WAIT_SECONDS': '1', **env}

    def upgrade(self, *words, typed='', script=None, **env):
        """The script run in a session of its own, so that a stopping server takes the whole of it."""
        script = script or self.deploy / 'scripts' / 'upgrade.sh'
        (self.farm / 'calls').write_text('', encoding='utf-8')
        done = subprocess.run(['sh', str(script), *words], env=self.env(**env), cwd=self.deploy, input=typed, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120, start_new_session=True)
        self.said = done.stdout
        return done.returncode

    @property
    def calls(self):
        return (self.farm / 'calls').read_text(encoding='utf-8')

    def running(self):
        """{release: the services of the farm's own code that run on it}"""
        found = {}
        for name, (image, how) in self.state['services'].items():
            if name in OF_THE_FARM and how == 'running':
                found.setdefault(image.rpartition(':')[2], set()).add(name)
        return found


class ToTests(UpgradeCase):
    def test_the_farm_runs_on_the_new_release_with_its_images_and_nothing_else_of_its_settings_changed(self):
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
        self.assertIn('DONE: the farm runs on r2.', self.said)
        self.assertEqual(self.running(), {'r2': set(OF_THE_FARM)})
        self.assertEqual((self.deploy / 'release').read_text(encoding='utf-8'), RELEASES['r2'])
        self.assertEqual((self.deploy / 'release').stat().st_mode & 0o777, 0o644)       # the images' servers are no root: they read it
        self.assertEqual((self.farm / 'upgrade').stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.deploy / 'farm.env').read_text(encoding='utf-8'), re.sub(r'(IMAGE=.*):r1', r'\1:r2', ENV))
        self.assertEqual((self.deploy / 'farm.env').stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.upgrade('state'), 0)
        self.assertRegex(self.said, r'^none half done \(the last, to r2, was done at ')

    def test_the_runbook_says_the_commands_it_runs_in_the_order_it_runs_them(self):
        """docs/ops/upgrade.md, "By hand": for the day the script cannot run. A step added to one alone turns this red."""
        block = re.search(r'(?s)\n## By hand\n.*?\n```\n(.*?)```', RUNBOOK)[1]
        by_hand = [re.sub(r'\s+#.*', '', line).replace('"', '').strip() for line in re.sub(r'\\\n\s*', '', block).splitlines()]
        by_hand = [line.replace('/var/lib/balik/upgrade', str(self.farm / 'upgrade')).replace('<new release tag>', 'r2').replace('<the commit before>', RELEASES['r1'])
                   .replace('<the new commit>', RELEASES['r2']) for line in by_hand if line and not line.startswith('cd ')]
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
        ran = [line[2:] for line in self.said.splitlines() if line.startswith('+ ')]
        ran = [line for line in ran if not line.startswith(('sh scripts/heartbeat.sh', 'docker wait')) and 'pg_walfile_name' not in line]
        self.assertEqual([line for line in by_hand if 'heartbeat' not in line and 'pg_switch_wal' not in line
                          and not line.startswith(('git fetch', 'docker wait', 'mkdir'))], ran)

    def test_it_stops_at_the_first_that_fails_and_says_what_state_the_farm_is_in(self):
        runs, down = {'r1': set(OF_THE_FARM)}, {}
        before, untouched, changed = 'it runs on r1, as before', 'nothing was changed in its database', 'must not be started on it'
        for at, step, what, words in (
                ('agent.sh now', '1 backup', runs, (before, untouched)),
                ('git checkout', '2 code', runs, (before, untouched)),
                ('config -q', '3 settings', runs, (before, untouched)),
                (' build', '4 images', runs, (before, untouched)),
                ('check --deploy', '4 images', runs, (before, untouched)),
                ('check_pending_constraints', '4 images', runs, (before, untouched)),
                ('clock_timestamp', '5 stop', down, ('are STOPPED', untouched)),
                ('agent.sh ship', '5 stop', down, ('are STOPPED', untouched)),
                ('withdrawal_ends dump', '5 stop', down, ('are STOPPED', untouched)),
                ('withdrawal_ends compare', '6 start', down, ('are STOPPED', changed)),
                ('functions.sql', '8 checks', {'r2': set(OF_THE_FARM)}, ('it runs on r2', changed)),
                ('--database default', '8 checks', {'r2': set(OF_THE_FARM)}, ('it runs on r2', changed))):
            with self.subTest(at=at):
                self.setUp()
                self.assertEqual(self.upgrade('to', 'r2', FAILS_AT=at), 1, self.said)
                self.assertIn(f'STOPPED in step {step}: ', self.said)
                farm = re.search(r'(?m)^The farm now: (.*)$', self.said)[1]
                for each in words:
                    self.assertIn(each, farm)
                self.assertIn(at, self.calls.splitlines()[-1] if at != 'git checkout' else self.calls)
                self.assertEqual(self.running(), what)
                self.assertRegex(self.said, r'(?m)^What to do: \S')
                self.assertIn(f'sh {self.farm / "upgrade" / "upgrade.sh"} to r2', self.said)

    def test_a_release_step_that_refuses_has_changed_nothing_and_one_that_fails_at_the_migrations_has(self):
        self.assertEqual(self.upgrade('to', 'r2', RELEASE_REFUSES='1'), 1)
        self.assertIn('the release step refused before the migrations', self.said)
        self.assertIn('are STOPPED', self.said)
        self.assertIn('nothing was changed in its database', self.said)
        self.assertIn('nothing is lost by it', self.said)
        self.setUp()
        self.assertEqual(self.upgrade('to', 'broken'), 1)
        self.assertIn('the release step failed at the migrations, or after them', self.said)
        self.assertIn('the release before must not be started on it', self.said)
        self.assertIn('everything since 2026-12-28 20:31', self.said)

    def test_a_corrected_release_goes_on_with_the_first_ones_backup_and_moment(self):
        self.assertEqual(self.upgrade('to', 'broken'), 1)
        self.assertEqual(self.upgrade('to', 'r2', MOMENT='2026-12-29 08:00:00+00'), 0, self.said)
        self.assertIn('going forward to r2 instead', self.said)
        self.assertIn(f'the moment to go back to stays {MOMENT}', self.said)
        self.assertNotIn('agent.sh now', self.calls)
        self.assertNotIn('clock_timestamp', self.calls)
        self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n'), 0, self.said)
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})

    def test_what_fails_before_it_begins_changes_nothing_and_is_no_upgrade(self):
        for words, env, why in (
                (('to', 'r9'), {}, 'there is no release tag, and no commit, named r9'),
                (('to', 'main'), {}, 'there is no release tag, and no commit, named main'),
                (('to', 'r1'), {}, 'the farm is on r1 already'),
                (('to', 'r2'), {'CHANGED': ' M deploy/compose.yml'}, ' M deploy/compose.yml'),
                (('to', 'r2'), {'LINES': 'FAIL  backup: the last dump is overdue'}, 'the farm is not well before the upgrade'),
                (('to', 'r2'), {'FAILS_AT': 'git fetch'}, 'could not fetch the releases'),
                (('back',), {}, 'no upgrade is recorded')):
            with self.subTest(why=why):
                before = self.state
                self.assertEqual(self.upgrade(*words, **env), 1, self.said)
                self.assertIn('REFUSED: ', self.said)
                self.assertIn(why, self.said)
                self.assertEqual(self.state, before)
        self.assertEqual(self.upgrade('state'), 0)
        self.assertEqual(self.said, 'none recorded\n')

    def test_an_older_release_is_refused(self):
        self.assertEqual(self.upgrade('to', 'r2'), 0)
        self.assertEqual(self.upgrade('to', 'r1'), 1)
        self.assertIn('older than what the farm has', self.said)

    def test_a_line_that_failed_before_is_gone_past_when_asked_for_and_only_a_new_one_is_the_upgrades(self):
        failing = 'FAIL  backup proof: overdue'
        self.assertEqual(self.upgrade('to', 'r2', '--anyway', LINES=failing), 0, self.said)
        self.setUp()
        (self.farm / 'releases' / RELEASES['r2'] / 'deploy' / 'scripts' / 'heartbeat.sh').write_text(
            'echo "FAIL  backup proof: overdue"; echo "FAIL  jobs loop: it stands"; exit 1\n', encoding='utf-8')
        self.assertEqual(self.upgrade('to', 'r2', '--anyway', LINES=failing), 1)
        self.assertIn('STOPPED in step 8 checks: the heartbeat fails on what it did not before: jobs loop\n', self.said)

    def test_kept_messages_that_wait_to_be_written_are_not_lost_by_stopping_the_ingest(self):
        waiting = 'ok    kept waiting: WARNING 3 messages kept from a discarded broker session wait to be written'
        self.assertEqual(self.upgrade('to', 'r2', LINES=waiting), 1)
        self.assertIn('STOPPED in step 5 stop: the ingest holds messages that are nowhere else', self.said)
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})

    def test_a_database_of_another_version_is_told_while_everything_still_runs(self):
        self.assertEqual(self.upgrade('to', 'r2', NEW_DATABASE='PostgreSQL 17 TimescaleDB 2.40.0'), 1)
        self.assertIn("the release's database image holds PostgreSQL 17 TimescaleDB 2.40.0, the farm's database PostgreSQL 17 "
                      'TimescaleDB 2.32.1', self.said)
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})

    def test_without_the_wal_of_that_moment_in_the_archive_nothing_is_migrated(self):
        self.assertEqual(self.upgrade('to', 'r2', ARCHIVED='000000010000000000000006'), 1)
        self.assertIn('the WAL up to that moment is not archived', self.said)
        self.assertNotIn(' up -d', self.calls)

    def test_a_service_that_does_not_turn_healthy_is_named(self):
        self.assertEqual(self.upgrade('to', 'r2', HEALTH='starting'), 1)
        self.assertRegex(self.said, r'STOPPED in step 7 health: not healthy after 1 s: db running starting, web running starting, ')


class ByHandTests(UpgradeCase):
    """What the script did not do itself: the database moved to another TimescaleDB, or the new release's migrations run, by hand
    (docs/ops/upgrade.md, "A new TimescaleDB": step 4 sends a person there). The release before cannot run on it, and there is no
    moment of this upgrade to go back to (DOC-B1)."""
    NEWER = 'PostgreSQL 17 TimescaleDB 2.40.0'

    def refused(self, *reasons, **env):
        before = self.state
        self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n', **env), 1, self.said)
        self.assertIn('REFUSED: r1 cannot run on the database: ', self.said)
        for reason in reasons:
            self.assertIn(reason, self.said)
        self.assertRegex(self.said, r'The way back is a restore on its images, .*"When it fails"')
        self.assertTrue(self.said.endswith('Nothing was changed.\n'), self.said)
        self.assertEqual(self.state, before)                                            # no service stopped, no release put back

    def test_moved_by_hand_after_step_4_asked_for_it_it_does_not_go_back(self):
        self.assertEqual(self.upgrade('to', 'r2', NEW_DATABASE=self.NEWER), 1)
        self.assertIn('move it first, by hand', self.said)
        self.write_rows(['before', 'after'], 12, holds=self.NEWER)
        self.refused(f'it holds {self.NEWER}, and the image of r1 is PostgreSQL 17 TimescaleDB 2.32.1',
                     'it holds migrations r1 does not have: farm/migrations/0011_made.py farm/migrations/0012_made.py', NEW_DATABASE=self.NEWER)
        self.assertEqual(self.upgrade('state'), 1)                                      # and from then on it does not promise it
        self.assertIn('its database was changed by hand: ', self.said)
        self.assertIn('To go back:            not with this script', self.said)
        self.assertNotIn('nothing is lost by it', self.said)

    def test_what_was_done_by_hand_is_seen_at_the_end_too_whenever_it_was_done(self):
        for when, more, reason in (('before the upgrade', {}, 'it holds migrations r1 does not have: farm/migrations/0011_made.py farm/'),
                                   ('before the upgrade', {'holds': self.NEWER}, f'it holds {self.NEWER}'),
                                   ('at its step 4', {'holds': self.NEWER}, f'it holds {self.NEWER}')):
            with self.subTest(when=when, more=more):
                self.setUp()
                env = {'NEW_DATABASE': self.NEWER} if more else {}
                if when == 'at its step 4':
                    self.assertEqual(self.upgrade('to', 'r2', **env), 1)
                self.write_rows(['before'], 12, **more)
                self.assertEqual(self.upgrade('to', 'r2', **env), 0, self.said)         # it runs on the new release: only the way back is shut
                done = self.said.split('DONE: the farm runs on r2.')[1]
                self.assertIn('There is no going back with this script', done)
                self.assertIn(reason, done)
                self.assertNotIn('loses nothing', done)
                self.assertNotIn('upgrade.sh back', done)
                self.refused(reason, **env)

    def test_migrated_by_hand_and_by_the_upgrade_the_moment_to_go_back_to_is_no_ones_the_old_release_can_run_on(self):
        self.write_rows(['before'], 11)
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
        self.refused('it holds migrations r1 does not have: farm/migrations/0011_made.py.')
        self.assertNotIn('Type that moment', self.said)

    def test_put_right_by_hand_it_goes_back(self):
        self.assertEqual(self.upgrade('to', 'r2', NEW_DATABASE=self.NEWER), 1)
        self.write_rows(['before'], 12, holds=self.NEWER)
        self.refused(NEW_DATABASE=self.NEWER)
        self.write_rows(['before'], 10)
        self.assertEqual(self.upgrade('back', NEW_DATABASE=self.NEWER), 0, self.said)
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})
        self.assertIn('Nothing was lost.', self.said)

    def test_a_database_that_does_not_answer_is_gone_by_as_step_4_found_it_or_not_at_all(self):
        """One the new release cannot start is a reason to go back; one nobody has looked at is not."""
        self.assertEqual(self.upgrade('to', 'r2', RELEASE_REFUSES='1'), 1)
        self.assertEqual(self.upgrade('back', FAILS_AT='extversion'), 0, self.said)
        self.assertIn('gone by what step 4 found', self.said)
        self.setUp()
        self.assertEqual(self.upgrade('to', 'r2', FAILS_AT=' build'), 1)
        self.assertEqual(self.upgrade('back', FAILS_AT='extversion'), 1)
        self.assertIn('REFUSED: whether r1 can run on the database cannot be asked', self.said)
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})

    def test_a_migrations_file_is_where_its_row_says(self):
        """The script finds the file of a row of django_migrations as <app>/migrations/<name>.py at the top of the checkout."""
        ours = {Path(each.path): each.label for each in apps.get_app_configs() if BASE in Path(each.path).parents}
        ours = {path: label for path, label in ours.items() if (path / 'migrations').is_dir() and 'site-packages' not in path.parts}
        self.assertGreater(len(ours), 10)
        for path, label in ours.items():
            self.assertEqual(path, BASE / label)


class WithdrawalEndsTests(UpgradeCase):
    """A release that works a medicine withdrawal out another way (OPS-1): its ends are held against those the farm was told,
    after the migrations and before anybody can use the new ones. The stand-in has one withdrawal, whose end is its image's."""

    def setUp(self):
        super().setUp()
        self.ends(r2='2027-01-12')

    def ends(self, **ends):
        self.keep({**self.state, 'ends': {**self.state['ends'], **ends}})

    def stopped_at_the_ends(self, *words, **env):
        self.assertEqual(self.upgrade('to', 'r2', *words, **env), 1, self.said)
        self.assertIn('STOPPED in step 6 start: 1 medicine withdrawal(s) would end EARLIER on r2 than the farm was told', self.said)
        self.assertEqual(self.running(), {})

    def test_an_end_that_would_come_earlier_stops_the_upgrade_before_anything_serves_it_and_names_both_ways_on(self):
        self.stopped_at_the_ends()
        self.assertIn('EARLIER\tT-01\tB-26\tMedicine\tlast day 2026-12-20\twas 2027-01-20\tnow 2027-01-12\n', self.said)
        self.assertIn('withdrawal_ends compare /ends/before.json --floor --reason "', self.said)
        self.assertIn('to r2 --withdrawals-end-earlier "', self.said)
        self.assertIn('are STOPPED', self.said)
        self.assertEqual(self.upgrade('state'), 1)
        self.stopped_at_the_ends()                                                      # the same command alone does not go past it

    def test_the_ends_of_before_are_the_old_releases_own(self):
        """By its image, not by the name in farm.env, which is the new one's by then."""
        self.stopped_at_the_ends()
        self.assertEqual((self.farm / 'upgrade' / 'web.before').read_text(encoding='utf-8'), 'WEB_IMAGE=balik-web:r1\n')
        self.ends(r1='2027-01-12')
        self.setUp()
        self.ends(r1='2027-01-12')
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)

    def test_kept_as_floors_it_goes_on(self):
        self.stopped_at_the_ends()
        typed = re.search(r'(?m)^ +docker (compose .* withdrawal_ends compare .* --floor --reason) "<', self.said)[1]
        floors = subprocess.run([str(self.farm / 'bin' / 'docker'), *typed.split(), 'the rule of r2'], env=self.env(), cwd=self.deploy,
                                capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual((floors.returncode, floors.stdout), (0, '1 floors set, 1 of them hold\n'), floors.stderr)
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
        self.assertIn('0 would end earlier', self.said)
        self.assertEqual(self.running(), {'r2': set(OF_THE_FARM)})

    def test_gone_past_by_name_it_goes_on_and_the_record_keeps_who_said_so(self):
        self.stopped_at_the_ends()
        self.assertEqual(self.upgrade('to', 'r2', '--withdrawals-end-earlier', 'the fish health manager: the label says 12 days'), 0,
                         self.said)
        self.assertIn('gone past, as said on the command line: the fish health manager: the label says 12 days', self.said)
        record = (self.farm / 'upgrade' / 'record').read_text(encoding='utf-8')
        self.assertRegex(record, r'(?m)^ends_taken_by=the fish health manager: the label says 12 days$')
        self.assertRegex(record, r'(?m)^ends_taken_at=\d{4}-\d\d-\d\d \d\d:\d\d UTC$')

    def test_it_goes_past_the_lines_that_were_shown_and_no_others(self):
        """Never in advance, never without a word of who, and another release's other ends are asked about again."""
        for words in (('--withdrawals-end-earlier', 'the manager'), ('--withdrawals-end-earlier',), ('--withdrawals-end-earlier', ' ')):
            with self.subTest(words=words):
                self.assertEqual(self.upgrade('to', 'r2', *words), 1)
                self.assertIn('REFUSED: ', self.said)
                self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})
        self.stopped_at_the_ends()
        self.ends(r2='2027-01-02')
        self.stopped_at_the_ends('--withdrawals-end-earlier', 'the manager: the 12th is right')
        self.assertIn('now 2027-01-02', self.said)

    def test_a_release_without_the_command_is_said_to_be_uncompared_and_goes_on(self):
        self.assertEqual(self.upgrade('to', 'r2', WITHOUT_ENDS='r1'), 0, self.said)
        self.assertIn('NOT COMPARED', self.said.split('== 6 start')[0])
        self.assertIn('NOT COMPARED', self.said.split('DONE: the farm runs on r2.')[1])
        self.assertNotIn('withdrawal_ends compare', self.calls)

    def test_a_release_gone_forward_from_while_the_farm_used_it_is_held_against_what_that_one_said(self):
        """r2 ended at its last step, in use since; the next one is compared with r2's ends, and nobody uses them meanwhile."""
        self.ends(r2='2027-01-25')
        self.assertEqual(self.upgrade('to', 'r2', FAILS_AT='functions.sql'), 1)
        self.assertEqual(self.running(), {'r2': set(OF_THE_FARM)})
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)                        # the same one again: nothing is stopped
        self.assertNotIn('compose --env-file farm.env stop', self.calls)
        self.setUp()
        self.ends(broken='2027-01-20', r2='2027-01-22', plain='2027-01-25')
        self.assertEqual(self.upgrade('to', 'plain', FAILS_AT='functions.sql'), 1)
        state = self.state
        self.keep({**state, 'migrations': {**state['migrations'], '2': 11}})
        record = self.farm / 'upgrade' / 'record'
        record.write_text(record.read_text(encoding='utf-8').replace('database=same', 'database=changed'), encoding='utf-8')
        self.stopped_at_the_ends()
        self.assertIn('was 2027-01-25\tnow 2027-01-22', self.said)


class HalfDoneTests(UpgradeCase):
    """The server stops in the middle: what was half done is told from what never began, and is gone on with."""

    def test_a_server_that_stopped_in_an_upgrade_says_so_and_the_same_command_goes_on(self):
        for env, step, asked_again in (({'STOPS_BEFORE': 'agent.sh now'}, '1 backup', True),
                                       ({'STOPS_BEFORE': 'check --deploy'}, '4 images', True),
                                       ({'STOPS_BEFORE': 'pg_switch_wal'}, '5 stop', True),
                                       ({'STOPS_AFTER': ' up -d'}, '6 start', False)):
            with self.subTest(**env):
                self.setUp()
                self.assertEqual(self.upgrade('to', 'r2', **env), -signal.SIGKILL)
                self.assertEqual(self.upgrade('state'), 1)
                self.assertRegex(self.said, f'^the upgrade from r1 to r2 is HALF DONE since .*it stopped in step {step}\n')
                self.assertEqual('must not be started on it' in self.said, not asked_again)
                self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
                self.assertIn(f'which stopped in step {step}', self.said)
                self.assertEqual('clock_timestamp' in self.calls, asked_again)          # the moment, never one after a migration
                self.assertEqual(self.running(), {'r2': set(OF_THE_FARM)})

    def test_one_that_is_under_way_is_not_half_done_and_not_run_twice(self):
        script = self.deploy / 'scripts' / 'upgrade.sh'
        with subprocess.Popen(['sh', str(script), 'to', 'r2'], env=self.env(WAITS_AT='compose --env-file farm.env build'), cwd=self.deploy,
                              stdout=subprocess.DEVNULL, start_new_session=True) as first:
            for _ in range(600):
                if (self.farm / 'waiting').exists():
                    break
                time.sleep(0.05)
            try:
                self.assertEqual(self.upgrade('state'), 0)
                self.assertEqual(self.said, 'the upgrade from r1 to r2 is under way, in step 4 images\n')
                self.assertEqual(self.upgrade('to', 'r2'), 1)
                self.assertIn('it is running already: the upgrade from r1 to r2 is under way, in step 4 images', self.said)
            finally:
                (self.farm / 'go').touch()
            self.assertEqual(first.wait(timeout=60), 0)


class BackTests(UpgradeCase):
    def test_while_no_migration_ran_it_is_the_old_release_again_and_asks_nothing(self):
        for release, env in (('r2', {'FAILS_AT': 'agent.sh ship'}), ('r2', {'FAILS_AT': ' build'}), ('plain', {})):
            with self.subTest(release=release, **env):
                self.setUp()
                self.assertEqual(self.upgrade('to', release, **env), int(bool(env)), self.said)
                self.write_rows(['before', 'since'], 10)
                self.assertEqual(self.upgrade('back'), 0, self.said)
                self.assertIn('BACK: the farm runs on r1.\nNothing was lost.', self.said)
                self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})
                self.assertEqual(self.rows(), ['before', 'since'])
                self.assertEqual((self.deploy / 'farm.env').read_text(encoding='utf-8'), ENV)
                self.assertNotIn('prepare-pitr', self.calls)

    def after_a_day_on_it(self):
        saved = self.farm.with_name(self.farm.name + '-saved')
        if saved.exists():                                                              # the same farm again, not upgraded again
            shutil.rmtree(self.farm)
            shutil.copytree(saved, self.farm)
            return
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)
        self.write_rows(['before', 'a feeding', 'a count'], 12)
        shutil.copytree(self.farm, saved)
        self.addCleanup(shutil.rmtree, saved, ignore_errors=True)

    def test_after_a_migration_it_says_what_is_lost_and_does_nothing_until_that_is_typed(self):
        self.after_a_day_on_it()
        before = self.state
        for typed in ('', 'yes\n', '2026-12-28\n'):
            with self.subTest(typed=typed):
                self.assertEqual(self.upgrade('back', typed=typed), 1)
                self.assertIn('EVERYTHING RECORDED SINCE THEN IS LOST', self.said)
                self.assertIn('    2026-12-28 20:31 UTC' if 'UTC' in self.said else '    2026-12-28 20:31', self.said)
                self.assertIn('entries of the activity log since then: 3\n', self.said)
                self.assertIn('sensor readings since then:             1234\n', self.said)
                self.assertIn('Not typed: nothing was done.', self.said)
                self.assertEqual(self.state, before)
        self.assertEqual(self.upgrade('state'), 0)                                      # and nothing is half done by it

    def test_typed_the_database_is_as_it_was_on_the_release_it_knows_and_what_it_replaced_is_kept(self):
        self.after_a_day_on_it()
        (self.deploy / 'farm.env').write_text((self.deploy / 'farm.env').read_text(encoding='utf-8')
                                              .replace('smtp.example', 'mail.example'), encoding='utf-8')
        self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n'), 0, self.said)
        self.assertEqual(self.rows(), ['before'])
        self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})
        kept = re.search(r'docker volume rm (farm_pgdata-replaced-\S+)', self.said)[1]
        self.assertEqual(self.rows(kept), ['before', 'a feeding', 'a count'])
        self.assertIn('agent.sh now', self.calls)                                       # a base backup of what it now is
        self.assertEqual((self.deploy / 'farm.env').read_text(encoding='utf-8'), ENV.replace('smtp.example', 'mail.example'))
        self.assertEqual(self.upgrade('state'), 0)
        self.assertRegex(self.said, r'^none half done \(the upgrade from r1 to r2 was taken back at ')
        self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n'), 1)
        self.assertIn('already gone back to r1', self.said)
        self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)                        # and forward again another day

    def test_a_server_that_stopped_on_the_way_back_ends_it_the_same(self):
        for at in ('prepare-pitr', 'compose --env-file farm.env stop\n', 'git checkout', 'up -d db', 'pg_is_in_recovery', 'up -d --remove-orphans', 'agent.sh now'):
            with self.subTest(at=at):
                self.after_a_day_on_it()
                self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n', STOPS_BEFORE=at.strip()), -signal.SIGKILL, self.said)
                self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n'), 0, self.said)
                self.assertEqual(self.rows(), ['before'])
                self.assertEqual(self.running(), {'r1': set(OF_THE_FARM)})

    def test_the_folders_exchanged_half_way_are_exchanged_to_the_end(self):
        """The three renames of the data folders, cut after each; Docker, started again, may make a missing one anew, empty."""
        for cut, made_anew in ((0, False), (1, False), (1, True), (2, False), (2, True), (3, False)):
            with self.subTest(cut=cut, made_anew=made_anew):
                self.after_a_day_on_it()
                self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n', STOPS_BEFORE='git checkout'), -signal.SIGKILL)
                live = self.volume('farm_pgdata')
                ready = next((self.farm / 'volumes').glob('farm_pgdata-replaced-*')) / '_data'
                aside = live.with_name('_data.replaced')
                for source, target in ((live, aside), (ready, live), (aside, ready))[:cut]:
                    source.rename(target)
                if made_anew:
                    (live if cut == 1 else ready).mkdir()
                self.assertEqual(self.upgrade('back'), 0, self.said)
                self.assertEqual(self.rows(), ['before'])
                self.assertEqual(self.rows(ready.parent.name), ['before', 'a feeding', 'a count'])

    def test_the_script_that_wrote_the_record_reads_it_whatever_the_checkout_holds_by_then(self):
        self.after_a_day_on_it()
        (self.deploy / 'scripts' / 'upgrade.sh').write_text('echo "a script of another release"\n', encoding='utf-8')
        self.assertEqual(self.upgrade('state', script=self.farm / 'upgrade' / 'upgrade.sh'), 0)
        shutil.copy(SCRIPT, self.deploy / 'scripts' / 'upgrade.sh')
        (self.farm / 'upgrade' / 'upgrade.sh').write_text('echo "the copy was asked: $1"\n', encoding='utf-8')
        for command in ('state', 'back'):
            self.upgrade(command)
            self.assertEqual(self.said, f'the copy was asked: {command}\n')

    def test_what_makes_it_impossible_is_found_before_the_present_data_is_touched(self):
        for change, env, why in (({'base': ''}, {}, 'is no longer on this server'), ({}, {'FULL': '1'}, 'no room for a second copy of the database')):
            with self.subTest(why=why):
                self.after_a_day_on_it()
                self.keep({**self.state, **change})
                if env:
                    df = self.farm / 'bin' / 'df'
                    df.write_text('printf "Filesystem Size Used Available\\n/dev/x 9 9 1 99%% /\\n"\n', encoding='utf-8')
                    df.chmod(0o755)
                self.assertEqual(self.upgrade('back', typed='2026-12-28 20:31\n'), 1)
                self.assertIn(why, self.said)
                self.assertEqual(self.rows(), ['before', 'a feeding', 'a count'])
                self.assertEqual(self.upgrade('to', 'r2'), 0, self.said)                # forward again: nothing was lost
                self.assertEqual(self.rows(), ['before', 'a feeding', 'a count'])
                if env:
                    df.unlink()


class SuperuserPartTests(SimpleTestCase):
    def test_what_only_the_superuser_may_set_is_one_file_for_a_new_farm_and_for_an_upgraded_one(self):
        roles = (BASE / 'deploy' / 'db' / 'sql' / 'roles.sql').read_text(encoding='utf-8')
        script = SCRIPT.read_text(encoding='utf-8')
        for name in re.findall(r'(?m)^\\ir (\S+)$', roles):
            self.assertIn(f'/etc/balik/sql/{name}', script)
        self.assertNotIn('ALTER ROLE balik_app SET', roles)
