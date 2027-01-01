"""`deploy/scripts/go-live.sh`: what is missing before a farm goes live, in one command. The list is
docs/ops/GO-LIVE-CHECKLIST.md and nothing else: a point a command can answer names the command in a mark nobody sees on the
page (`<!-- machine: ... -->`), and every other point is said to be looked at by a person. Run here on stand-ins for the
stack, the host's own tools and curl; the go-live stack runs it on the real ones (deploy/ci/stack.sh)."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from .tests_heartbeat import CURL, STAND_IN

BASE = Path(settings.BASE_DIR)
CHECKLIST = (BASE / 'docs' / 'ops' / 'GO-LIVE-CHECKLIST.md').read_text(encoding='utf-8')
SCRIPT = (BASE / 'deploy' / 'scripts' / 'go-live.sh')
SERVICES = ('db', 'web', 'jobs', 'alarms', 'proxy', 'mosquitto', 'ingest', 'backup', 'proof')
COMPOSE = """#!/bin/sh
# every question put to the stack is noted; the go-live command's own are answered here, the heartbeat's by its stand-in
echo "$1 $2 " >> "$ASKED"
case "$*" in
  *check_stock*) echo "${STOCK:-The records add up.}"; exit "${STOCK_STATUS:-0}" ;;
  *check_inventory*) echo 'The store adds up.' ;;
  *'check_withdrawal --check'*) echo 'No live delivery lies inside a medicine withdrawal.' ;;
  *check_hr*) echo "${HR:-The HR records agree.}"; exit "${HR_STATUS:-0}" ;;
  *check_reports*) echo 'The reports add up.' ;;
  *check_experiments*) echo 'The experiments add up.' ;;
  *'check --database default'*) echo "${DATABASE:-System check identified no issues (0 silenced).}"; exit "${DATABASE_STATUS:-0}" ;;
  *'manage.py shell'*) echo "${FACTS:-admins 1
channels push}" ;;
  *SQL=*sensors_reading*) echo 2 ;;
  *SQL=*timescaledb_information*) echo 'found 0' ;;
  *) exec sh "$HEARTBEATS" "$@" ;;
esac
"""
TOOLS = {
    'curl': """#!/bin/sh
case "$*" in
  *hc-ping*) exec sh "$PINGER" "$@" ;;
  *https://*) printf '%s\\r\\n' "HTTP/2 ${PAGE:-200}" 'strict-transport-security: max-age=1' "${CSP-content-security-policy: x}" ;;
  *http://*) echo "${REDIRECT:-301 https://farm.test/}" ;;
esac
""",
    'docker': """#!/bin/sh
case "$*" in version*) echo "${ENGINE:-28.1.1}" ;; 'compose version'*) echo 2.40.0 ;; info*) echo /var/lib/docker ;; esac
""",
    'df': '#!/bin/sh\nprintf \'%s\\n\' head "/dev/x 100 40 60 40% /"\n',
    'openssl': '#!/bin/sh\nexit 0\n',
    'timedatectl': '#!/bin/sh\necho "${CLOCK:-yes}"\n',
    'apt-config': '#!/bin/sh\necho "APT::Periodic::Unattended-Upgrade \\"${UPDATES:-1}\\";"\n',
    'systemctl': '#!/bin/sh\necho "${UNIT:-enabled}"; [ "${UNIT:-enabled}" = enabled ]\n',
    'sshd': '#!/bin/sh\nprintf \'%s\\n\' "permitrootlogin ${ROOT_LOGIN:-no}" "passwordauthentication no" "kbdinteractiveauthentication no"\n',
    'iptables': '#!/bin/sh\nexit "${NO_RULE:-0}"\n',
}
ENV = """SITE_HOST=farm.test
HTTPS_BIND=10.8.0.1
HTTP_BIND=10.8.0.1
MQTT_BIND_ADDRESS=10.8.0.1
DJANGO_HSTS_SECONDS=31536000
EMAIL_HOST=smtp.farm.test
HEARTBEAT_URL=https://hc-ping.com/5b1d8c2e-3f4a-4b6c-9d7e-1a2b3c4d5e6f
HEARTBEAT_FAIL_URL=https://hc-ping.com/5b1d8c2e-3f4a-4b6c-9d7e-1a2b3c4d5e6f/fail
HEARTBEAT_KEPT_LOSS_URL=https://hc-ping.com/7c2e9d3f-4a5b-4c6d-8e7f-2b3c4d5e6f70
HEARTBEAT_KEPT_LOSS_FAIL_URL=https://hc-ping.com/7c2e9d3f-4a5b-4c6d-8e7f-2b3c4d5e6f70/fail
HEARTBEAT_REQUIRE_DEADMAN=1
HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1
"""


def points():
    """[(the words of the point, the commands its mark names)] of the checklist, in its order."""
    found = []
    for text in re.findall(r'(?ms)^- \[ \] (.*?)(?=^- \[ \] |^## |^\s*$|\Z)', CHECKLIST):
        mark = re.search(r'<!-- machine: (.*?) -->', text, re.S)
        words = ' '.join(re.sub(r'<!--.*?-->', '', text, flags=re.S).split())
        found.append((words, [each.strip() for each in mark[1].split(';')] if mark else ['person']))
    return found


class ChecklistTests(SimpleTestCase):
    def test_every_command_a_point_names_is_there_and_every_one_there_is_named_by_a_point(self):
        named = {each.split()[0] for _words, commands in points() for each in commands} - {'person'}
        there = set(re.findall(r'(?m)^say_(\w+)\(\)', SCRIPT.read_text(encoding='utf-8')))
        self.assertEqual(named, there)
        self.assertEqual(CHECKLIST.count('<!-- machine:'), sum(commands != ['person'] for _words, commands in points()))

    def test_a_mark_stands_at_the_end_of_its_point(self):
        for text in re.findall(r'(?ms)^- \[ \] (.*?)(?=^- \[ \] |^## |^\s*$|\Z)', CHECKLIST):
            if '<!--' in text:
                with self.subTest(point=text[:60]):
                    self.assertRegex(text, r'<!-- machine: [^>]+ -->\s*\Z')


class GoLiveTests(SimpleTestCase):
    """A server where everything a command can see is as it must be, and then one thing at a time that is not."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        scripts, ops = self.dir / 'farm' / 'deploy' / 'scripts', self.dir / 'farm' / 'docs' / 'ops'
        web = self.dir / 'farm' / 'deploy' / 'web'
        for folder in (scripts, ops, web, self.dir / 'bin', self.dir / 'secrets' / 'tls', self.dir / 'secrets' / 'mqtt',
                       self.dir / 'secrets' / 'mqtt-ca'):
            folder.mkdir(parents=True)
        (self.dir / 'secrets').chmod(0o700)
        for name in ('go-live.sh', 'heartbeat.sh', 'docker-user-rules.sh'):
            shutil.copy(BASE / 'deploy' / 'scripts' / name, scripts / name)
        shutil.copy(BASE / 'deploy' / 'web' / 'jobs.sh', web / 'jobs.sh')
        self.write(scripts / 'check-roles.sh', 'echo "${ROLES:-every role holds}"; [ -z "${ROLES:-}" ]\n')
        self.write(ops / 'GO-LIVE-CHECKLIST.md', CHECKLIST)
        for name, text in {**TOOLS, 'compose': COMPOSE, 'heartbeats': STAND_IN, 'pinger': CURL}.items():
            self.write(self.dir / 'bin' / name, text)
        for name in ('tls/fullchain.pem', 'mqtt/server.crt', 'email_password', 'backup.env'):
            self.write(self.dir / 'secrets' / name, 'x\n')
        self.settings = self.dir / 'farm' / 'deploy' / 'farm.env'
        self.write(self.settings, f'{ENV}SECRETS_DIR={self.dir / "secrets"}\n', 0o600)

    @staticmethod
    def write(path, text, mode=0o755):
        path.write_text(text, encoding='utf-8')
        path.chmod(mode)

    def run_it(self, **env):
        ps = '\n'.join([f'{name} running healthy 0' for name in SERVICES] + ['release exited  0'])
        own = {**os.environ, 'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'COMPOSE': f'sh {self.dir / "bin/compose"}',
               'HEARTBEATS': str(self.dir / 'bin' / 'heartbeats'), 'PINGER': str(self.dir / 'bin' / 'pinger'),
               'PINGS': str(self.dir / 'pings'), 'ASKED': str(self.dir / 'asked'), 'PS_ANSWER': ps, 'KEPT_ANSWER': '0 0 0 never 5'}
        return subprocess.run(['sh', str(self.dir / 'farm' / 'deploy' / 'scripts' / 'go-live.sh')], env={**own, **env},
                              capture_output=True, text=True, timeout=180)

    def change(self, old, new):
        text = self.settings.read_text(encoding='utf-8')
        self.assertIn(old, text)
        self.write(self.settings, text.replace(old, new), 0o600)

    def missing(self, **env):
        done = self.run_it(**env)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        return [line[6:] for line in done.stdout.split('\n== Missing')[0].splitlines() if line.startswith('FAIL  ')]

    def test_with_nothing_missing_only_what_a_person_looks_at_is_left_and_no_point_is_passed_over(self):
        done = self.run_it()
        self.assertEqual([line for line in done.stdout.splitlines() if line.startswith('FAIL')], [])
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        looked = [line[6:] for line in done.stdout.splitlines() if line.startswith('look  ')]
        wanted = [words for words, commands in points() if 'person' in commands]
        self.assertEqual(len(looked), len(wanted))
        for said, words in zip(looked, wanted, strict=True):
            plain = re.sub(r'\[([^]]*)\]\([^)]*\)', r'\1', words).replace('**', '').replace('`', '')
            self.assertTrue(plain.startswith(said.removesuffix(' ...')), (said, plain))
        self.assertIn(f'go-live: nothing missing that a command can see, {len(wanted)} points left for a person', done.stdout)

    def test_each_thing_missing_is_named_with_its_place_in_the_list(self):
        for env, line in (({'CLOCK': 'no'}, 'the clock is not synchronised'), ({'UPDATES': '0'}, 'unattended security upgrades'),
                          ({'ROOT_LOGIN': 'yes'}, 'permitrootlogin yes'), ({'ENGINE': '26.1.0'}, 'Docker Engine 26.1.0'),
                          ({'ROLES': 'FAIL  balik_app was allowed: DROP'}, 'balik_app was allowed: DROP'),
                          ({'STOCK': 'Unit 3: 5 fish missing', 'STOCK_STATUS': '1'}, 'check_stock: Unit 3: 5 fish missing'),
                          ({'HR': 'Two contracts on one day', 'HR_STATUS': '1'}, 'check_hr: Two contracts on one day'),
                          ({'DATABASE': '?: (core.W007) 2 usernames', 'DATABASE_STATUS': '1'}, 'core.W007'),
                          ({'PAGE': '502'}, '502'), ({'CSP': ''}, 'Content-Security-Policy'),
                          ({'REDIRECT': '200 '}, 'http'), ({'FACTS': 'admins 3\nchannels push'}, '3 platform admins'),
                          ({'FACTS': 'admins 1\nchannels '}, 'no notification channel'), ({'FACTS': 'Traceback'}, 'could not be asked'),
                          ({'UNIT': 'disabled'}, 'balik-heartbeat.timer'), ({'NO_RULE': '1'}, 'DOCKER-USER has no'),
                          ({'PS_ANSWER': 'db running healthy 0'}, 'service web: not there')):
            with self.subTest(env=env):
                found = self.missing(**env)
                self.assertTrue(any(line in each for each in found), found)

    def test_what_the_settings_and_the_secrets_lack_is_named(self):
        secrets = self.dir / 'secrets'
        for old, new, line in (('smtp.farm.test', 'smtp.example.com', 'example'), ('31536000', '3600', 'DJANGO_HSTS_SECONDS'),
                               ('HEARTBEAT_REQUIRE_DEADMAN=1\n', '', 'HEARTBEAT_REQUIRE_DEADMAN'),
                               ('MQTT_BIND_ADDRESS=10.8.0.1', 'MQTT_BIND_ADDRESS=0.0.0.0', 'MQTT_BIND_ADDRESS'),
                               ('HTTP_BIND=10.8.0.1', 'HTTP_BIND=10.8.0.1\nPUBLIC_ACCESS_ACCEPTED=1', 'PUBLIC_ACCESS_ACCEPTED')):
            with self.subTest(new=new):
                before = self.settings.read_text(encoding='utf-8')
                self.change(old, new)
                found = self.missing()
                self.write(self.settings, before, 0o600)
                self.assertTrue(any(line in each for each in found), found)
        self.settings.chmod(0o644)
        secrets.chmod(0o755)
        (secrets / 'backup.env').write_text('', encoding='utf-8')
        (secrets / 'mqtt-ca' / 'ca.key').write_text('x', encoding='utf-8')
        found = ' '.join(self.missing())
        for line in ('farm.env is readable for others', 'is not 0700', 'backup.env is empty', 'ca.key is still on this server'):
            self.assertIn(line, found)

    def test_a_tool_that_does_not_answer_is_missing_and_never_passed_over(self):
        for name in ('sshd', 'timedatectl', 'systemctl'):
            self.write(self.dir / 'bin' / name, '#!/bin/sh\nexit 127\n')
        found = ' '.join(self.missing())
        for line in ('sshd could not be asked', 'the clock', 'balik-docker-user'):
            self.assertIn(line, found)

    def test_every_line_of_the_heartbeat_is_said_once_and_no_monitor_is_asked(self):
        done = self.run_it()
        said = [line for line in done.stdout.splitlines() if line.startswith('ok    ')]
        for name in ('service db', 'release exited', 'disk 40 %', 'timescaledb', 'probe days', 'kept waiting', 'sensors silence',
                     'alarms dead man', 'certificate tls/', 'backup:'):
            with self.subTest(name=name):
                self.assertEqual(sum(line[6:].startswith(name) for line in said), 1)
        self.assertFalse((self.dir / 'pings').exists())

    def test_every_check_of_the_records_that_the_jobs_run_each_day_is_asked_here_too(self):
        said = self.run_it().stdout
        checks = re.search(r'^CHECKS="(.+)"$', (BASE / 'deploy' / 'web' / 'jobs.sh').read_text(encoding='utf-8'), re.M)[1].split()
        self.assertEqual(len(checks), 6)
        for name in checks:
            self.assertIn(f'ok    {name}: ', said)
        self.assertIn('ok    check_hr: The HR records agree.', said)

    def test_it_only_asks(self):
        self.run_it()
        for line in (self.dir / 'asked').read_text(encoding='utf-8').splitlines():
            with self.subTest(line=line[:80]):
                self.assertRegex(line, r'^(ps -a|exec -T) ')
