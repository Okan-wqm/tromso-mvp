"""The backup proves itself (deploy/backup/agent.sh proof, compose service `proof`): the newest dump of the off-server
repository restored into a throwaway database of its own and every table's rows counted against the dump's. Here on
stand-ins for restic, the database's own tools and the disk: when it starts and when it does not, what stops it, what it
leaves behind and what is said of it. The go-live stack runs it on a real repository and a real server (deploy/ci/stack.sh,
step backup)."""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BASE = Path(settings.BASE_DIR)
AGENT = BASE / 'deploy' / 'backup' / 'agent.sh'
COUNTS = 'sites 3\nunits 12\nchunks:sensors_reading 40\n'            # a hypertable's chunks are counted beside the tables
NAME = 'balik-20261227T010203Z.dump'
STAND_INS = {
    # every question to the repository is noted; `restore` puts the dump and what goes with it where it is told
    'restic': f"""#!/bin/sh
echo "restic $1 $2" >> "$ASKED"
case "$1" in
  ls) [ -z "${{UNREADABLE:-}}" ] || {{ echo 'Fatal: wrong password' >&2; exit 1; }}
    echo 'snapshot 1a2b3c4d of [/backups/dumps] at 2026-12-27 02:00:00 by postgres@farm filtered by []:'
    [ -n "${{NO_DUMP:-}}" ] || for name in balik-20261226T010203Z.dump {NAME} {NAME}.counts {NAME}.sha256; do
      echo "-rw-------    70    70 ${{DUMP_BYTES:-1000000}} 2026-12-27 01:02:03 /backups/dumps/$name"; done ;;
  restore) while [ "$1" != --target ]; do shift; done; mkdir -p "$2/backups/dumps"; cd "$2/backups/dumps"
    echo dump > {NAME}; printf '%s' "$COUNTED" > {NAME}.counts; sha256sum {NAME} > {NAME}.sha256 ;;
esac
""",
    # takes its signals as the database server does: whatever its starter's shell ignored
    'docker-entrypoint.sh': """#!/usr/bin/env python3
import os, pathlib, signal, sys, time
def note(line):
    with open(os.environ['ASKED'], 'a') as asked:
        asked.write(line + '\\n')
def end(*_signal):
    note('server ended')
    sys.exit()
signal.signal(signal.SIGQUIT, end)
note('server ' + ' '.join(sys.argv[1:]))
data = pathlib.Path(os.environ['PGDATA'])
data.mkdir(parents=True)
(data / 'postmaster.pid').write_text(f'{os.getpid()}\\n')
print('PostgreSQL init process complete; ready for start up.', flush=True)
while True:
    time.sleep(1)
""",
    'pg_isready': '#!/bin/sh\nexit 0\n',
    'psql': """#!/bin/sh
case "$*" in *'-F '*) cat > /dev/null; printf '%s' "$FOUND" ;; *pg_tables*) echo 0 ;; *) echo "psql ${PGHOST:-the default}" >> "$ASKED" ;; esac
""",
    'pg_restore': '#!/bin/sh\necho "pg_restore $*" >> "$ASKED"\nsleep "${RESTORE_SECONDS:-0}"\n',
    # used and free in KB; once the restore runs, $LATER_USED
    'df': """#!/bin/sh
used=$USED; if [ -n "${LATER_USED:-}" ] && grep -q '^pg_restore' "$ASKED"; then used=$LATER_USED; fi
printf '%s\\n' 'Filesystem 1024-blocks Used Available Capacity Mounted' "/dev/x 100000000 $used $(( 100000000 - used )) 0% /proof"
""",
    'date': '#!/bin/sh\ncase "$*" in *+%H) echo "${HOUR:-01}" ;; *) exec /bin/date "$@" ;; esac\n',
}
DAY = 86400


class ProofCase(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for name in ('bin', 'proof'):
            (self.dir / name).mkdir()
        for name, text in STAND_INS.items():
            (self.dir / 'bin' / name).write_text(text, encoding='utf-8')
            (self.dir / 'bin' / name).chmod(0o755)
        (self.dir / 'meminfo').write_text('MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n', encoding='utf-8')
        text = AGENT.read_text(encoding='utf-8')
        for line, own in (('PROOF=/proof\n', 'proof'), ('MEMINFO=/proc/meminfo\n', 'meminfo'), ('B=/backups\n', 'none')):
            self.assertIn(line, text)
            text = text.replace(line, f'{line.split("=")[0]}={self.dir / own}\n')
        self.agent = self.dir / 'agent.sh'
        self.agent.write_text(text, encoding='utf-8')
        self.state, self.asked = self.dir / 'proof' / 'state', self.dir / 'asked'
        self.asked.touch()
        self.env = {**os.environ, 'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'PGDATABASE': 'farm',
                    'PGHOST': '/var/run/postgresql', 'ASKED': str(self.asked), 'COUNTED': COUNTS, 'FOUND': COUNTS,
                    'USED': '40000000', 'BACKUP_TICK_SECONDS': '1', 'PGPASSWORD_FILE': '', 'BACKUP_HOST_TAG': 'farm-a'}

    def run_agent(self, *args, seconds=60, **env):
        return subprocess.run(['timeout', str(seconds), 'sh', str(self.agent), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=seconds + 60)

    def questions(self):
        return self.asked.read_text(encoding='utf-8')

    def health(self, **env):
        done = self.run_agent('proof-health', **env)
        self.assertEqual(done.stdout.startswith('ok '), done.returncode == 0, done.stdout + done.stderr)
        return done.returncode == 0, done.stdout.strip()

    def nothing_left(self):
        """No throwaway database, no dump: only the proof's own marks."""
        self.assertFalse((self.dir / 'proof' / 'work').exists())
        started, ended = (len(re.findall(f'(?m)^server {word}', self.questions())) for word in ('postgres', 'ended'))
        self.assertEqual(started, ended, self.questions())


class ProofTests(ProofCase):
    def test_the_newest_dump_of_the_repository_is_restored_and_counted_in_a_server_of_its_own(self):
        done = self.run_agent('proof')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        asked = self.questions()
        self.assertRegex(asked, r'(?m)^pg_restore --dbname=farm \S+/proof/work/\S+/' + re.escape(NAME))
        self.assertIn('listen_addresses=', asked)                                      # reached by nobody over a network
        self.assertEqual(set(re.findall(r'(?m)^psql (.*)$', asked)), {'/var/run/postgresql'})
        self.nothing_left()
        well, said = self.health()
        self.assertTrue(well)
        for word in ('2026-12-27 01:02 UTC', '2 tables', '15 rows', '0 h ago'):
            self.assertIn(word, said)

    def test_a_restored_database_that_lacks_a_row_is_a_failure_and_says_so(self):
        done = self.run_agent('proof', FOUND=COUNTS.replace('12', '11'))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('-units 12', done.stdout)
        self.nothing_left()
        well, said = self.health()
        self.assertFalse(well)
        self.assertIn('row counts differ', said)
        self.assertIn('-units 12 +units 11', said)
        self.assertIn('never proven', said)
        self.assertEqual(self.run_agent('proof').returncode, 0)                        # the next one clears it
        self.assertTrue(self.health()[0])

    def test_without_room_or_memory_it_is_not_started_and_says_what_it_needs(self):
        cases = (({'USED': '79000000'}, ('GB', '80 %')), ({'USED': '90000000'}, ('90 %',)),
                 ({'DUMP_BYTES': '20000000000'}, ('GB', '80 %')), ({'HEARTBEAT_DISK_PERCENT': '41'}, ('GB', '41 %')))
        for env, words in cases:
            with self.subTest(env=env):
                self.asked.write_text('', encoding='utf-8')
                self.assertNotEqual(self.run_agent('proof', **env).returncode, 0)
                self.assertNotIn('restic restore', self.questions())
                self.assertNotIn('server', self.questions())
                for word in ('not started', *words):
                    self.assertIn(word, self.health()[1])
        (self.dir / 'meminfo').write_text('MemAvailable: 900000 kB\n', encoding='utf-8')
        self.assertNotEqual(self.run_agent('proof').returncode, 0)
        self.assertIn('memory', self.health()[1])
        self.assertNotIn('server', self.questions())

    def test_a_disk_that_fills_up_meanwhile_stops_it_and_it_gives_the_room_back(self):
        done = self.run_agent('proof', RESTORE_SECONDS='600', LATER_USED='80500000')
        self.assertNotEqual(done.returncode, 0)
        self.nothing_left()
        said = self.health()[1]
        self.assertIn('stopped', said)
        self.assertIn('80 %', said)

    def test_a_repository_that_cannot_be_read_or_holds_no_dump_is_a_failure(self):
        for env, word in (({'UNREADABLE': '1'}, 'wrong password'), ({'NO_DUMP': '1'}, 'no dump')):
            with self.subTest(env=env):
                self.assertNotEqual(self.run_agent('proof', **env).returncode, 0)
                self.assertIn(word, self.health()[1])

    def test_a_second_one_by_hand_leaves_the_one_under_way_alone(self):
        first = subprocess.Popen(['sh', str(self.agent), 'proof'], env={**self.env, 'RESTORE_SECONDS': '6'},
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(first.stdout.close)
        while 'pg_restore' not in self.questions():
            time.sleep(0.1)
        second = self.run_agent('proof')
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('under way', second.stdout)
        self.assertFalse((self.state / 'proof.failed').exists())
        self.assertEqual(first.wait(60), 0, first.stdout.read())
        self.assertTrue(self.health()[0])


class ProofTimeTests(ProofCase):
    """Once a week at its set hour; after a failure the next night; what is overdue is said."""

    def mark(self, name, ago):
        self.state.mkdir(exist_ok=True)
        at = int(time.time()) - ago
        (self.state / name).write_text(f'{at}\n', encoding='utf-8')
        if name == 'proof.ok':
            (self.state / 'proof.said').write_text('the dump of a day\n', encoding='utf-8')
            os.utime(self.state / 'proof.said', (at, at))

    def runs(self, **env):
        """Whether the loop begins a proof within some of its rounds (a second each); one that it begins is waited for."""
        self.asked.write_text('', encoding='utf-8')
        marks = [self.state / f'proof.{end}' for end in ('ok', 'failed')]
        before = [path.stat().st_mtime_ns if path.exists() else 0 for path in marks]
        loop = subprocess.Popen(['sh', str(self.agent), 'proof-run'], env={**self.env, **env}, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            for _ in range(40):
                time.sleep(0.1)
                if self.questions():
                    while [path.stat().st_mtime_ns if path.exists() else 0 for path in marks] == before:
                        time.sleep(0.1)
                    return True
            return False
        finally:
            loop.terminate()
            loop.wait(30)

    def test_it_runs_at_its_hour_when_a_week_has_passed_and_not_again_that_night(self):
        self.assertFalse(self.runs())                                 # a new server: its first backup is under way
        self.mark('proof.since', 3 * 3600)
        self.assertFalse(self.runs(HOUR='02'))
        self.assertTrue(self.runs(HOUR='08', BACKUP_PROOF_HOUR='08'))
        self.assertFalse(self.runs())
        for ago, due in ((6 * DAY, False), (7 * DAY - 600, True), (8 * DAY, True)):
            with self.subTest(ago=ago):
                self.mark('proof.ok', ago)
                self.assertEqual(self.runs(), due)
        for ago, due in ((3600, False), (DAY - 600, True)):
            with self.subTest(failed=ago):
                self.mark('proof.ok', 2 * DAY)
                self.mark('proof.failed', ago)
                self.assertEqual(self.runs(), due)
        self.mark('proof.ok', 30 * DAY)
        self.assertFalse(self.runs(BACKUP_PROOF_DAYS='0'))

    def test_what_is_overdue_never_done_or_switched_off_is_said(self):
        self.mark('proof.since', 3600)
        well, said = self.health()
        self.assertTrue(well)
        self.assertIn('none yet', said)
        self.assertIn('01:00 UTC', said)
        self.assertIn('BACKUP_PROOF_HOUR=25', self.run_agent('proof-run', seconds=5, BACKUP_PROOF_HOUR='25').stdout)
        self.mark('proof.since', 3 * DAY)
        self.assertEqual(self.health()[0], False)
        self.mark('proof.ok', 8 * DAY)
        self.assertTrue(self.health()[0])
        self.mark('proof.ok', 10 * DAY)
        well, said = self.health()
        self.assertFalse(well)
        self.assertIn('overdue', said)
        well, said = self.health(BACKUP_PROOF_DAYS='0')
        self.assertTrue(well)
        self.assertIn('WARNING', said)

    def test_the_age_is_the_proofs_own_also_before_its_end_is_marked(self):
        self.assertEqual(self.run_agent('proof').returncode, 0)
        (self.state / 'proof.ok').write_text(f'{int(time.time()) - 8 * DAY}\n', encoding='utf-8')      # the one before it
        self.assertTrue(self.health()[1].endswith('(2 tables, 15 rows), 0 h ago'), self.health()[1])

    def test_a_start_clears_what_a_killed_container_left(self):
        (self.dir / 'proof' / 'work' / 'data').mkdir(parents=True)
        self.run_agent('proof-run', seconds=3, HOUR='12')
        self.assertFalse((self.dir / 'proof' / 'work').exists())


class ProofServiceTests(SimpleTestCase):
    def test_it_can_reach_neither_the_farms_database_nor_the_backups_on_the_server(self):
        text = (BASE / 'deploy' / 'compose.yml').read_text(encoding='utf-8')
        service = re.search(r'(?ms)^  proof:\n(.*?)(?=^  \w[\w-]*:\n)', text)[1]
        self.assertEqual(re.findall(r'networks: \[(.*)\]', service), ['egress'])
        self.assertEqual(re.findall(r'(?m)^      - ([\w-]+:/\S+)$', service), ['backup-proof:/proof'])
        self.assertEqual(re.findall(r'secrets: \[(.*)\]', service), ['restic_password, backup_ca'])
        self.assertRegex(service, r'memory: 1g')

    def test_the_heartbeats_limit_of_the_disk_is_the_proofs_too(self):
        text = (BASE / 'deploy' / 'compose.yml').read_text(encoding='utf-8')
        self.assertIn('HEARTBEAT_DISK_PERCENT: ${HEARTBEAT_DISK_PERCENT:-80}', text)
