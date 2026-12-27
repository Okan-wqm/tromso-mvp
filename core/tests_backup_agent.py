"""The backup agent (deploy/backup/agent.sh), on stand-ins for the database's own tools and restic. When the disk it
writes to is full: what a failed dump leaves behind, and that it is tried again. A full disk is what a farm's server runs
into sooner or later, and the go-live stack never does (deploy/ci/stack.sh runs the same script on a real server). The
marks are what the loop goes by: on a full disk a mark is made with no text in it, and its file's own time counts."""
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

AGENT = Path(settings.BASE_DIR) / 'deploy' / 'backup' / 'agent.sh'
STAND_INS = {
    # the counts (-F) or the session that holds the dump's snapshot open until it is told to commit
    'psql': """#!/bin/sh
case "$*" in *-F*) cat > /dev/null; echo 'sites 3'; exit 0 ;; esac
while read -r line; do
  case "$line" in *pg_export_snapshot*) echo 00000003-0000001B-1 ;; *"'locked'"*) echo locked ;; COMMIT*) exit 0 ;; esac
done
""",
    'pg_dump': """#!/bin/sh
for arg in "$@"; do case "$arg" in --file=*) file=${arg#--file=} ;; esac; done
echo 'the first part of a dump' > "$file"
[ -z "${DISK_FULL:-}" ] || { echo 'pg_dump: error: could not write to file: No space left on device' >&2; exit 1; }
""",
    'pg_basebackup': """#!/bin/sh
for arg in "$@"; do case "$arg" in --pgdata=*) dir=${arg#--pgdata=} ;; esac; done
mkdir "$dir" && echo 'the first part of a base backup' > "$dir/base.tar.gz"
[ -z "${DISK_FULL:-}" ] || exit 1
""",
    'pg_restore': '#!/bin/sh\nexit 0\n',
    'restic': '#!/bin/sh\nexit 0\n',
}
QUARTER = 900                                       # a failed job is tried again after 15 minutes


class AgentCase(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for name in ('bin', 'backups/state', 'backups/dumps', 'backups/base', 'wal', 'media'):
            (self.dir / name).mkdir(parents=True)
        for name, text in STAND_INS.items():
            (self.dir / 'bin' / name).write_text(text, encoding='utf-8')
            (self.dir / 'bin' / name).chmod(0o755)
        # the same script on folders of the test's own
        text = AGENT.read_text(encoding='utf-8')
        for line, own in (('B=/backups\n', 'backups'), ('WAL=/wal-archive\n', 'wal'), ('MEDIA=/media-ro\n', 'media')):
            self.assertIn(line, text)
            text = text.replace(line, f'{line.split("=")[0]}={self.dir / own}\n')
        self.agent = self.dir / 'agent.sh'
        self.agent.write_text(text, encoding='utf-8')
        self.state, self.dumps, self.bases = (self.dir / 'backups' / name for name in ('state', 'dumps', 'base'))
        self.env = {**os.environ, 'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'PGDATABASE': 'farm',
                    'BACKUP_TICK_SECONDS': '1', 'PGPASSWORD_FILE': ''}

    def run_agent(self, *args, seconds=60, **env):
        """The agent's answer; the loop (`run`) is ended after `seconds` (exit 124)."""
        return subprocess.run(['timeout', str(seconds), 'sh', str(self.agent), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=seconds + 60)


class FullDiskTests(AgentCase):
    def mark(self, name, text='', ago=0):
        """A mark as a full disk leaves it (no text), or with its text, made `ago` seconds ago."""
        path = self.state / name
        path.write_text(text, encoding='utf-8')
        at = time.time() - ago
        os.utime(path, (at, at))

    def others_done(self, *names):
        for name in names:
            self.mark(f'{name}.ok', f'{int(time.time())}\n')

    def finished(self):
        return sorted(path.name for path in self.dumps.glob('*.dump'))

    def test_a_dump_or_a_base_backup_that_fails_leaves_nothing_half_written(self):
        for job, folder in (('dump', self.dumps), ('base', self.bases)):
            with self.subTest(job):
                done = self.run_agent(job, DISK_FULL='1')
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(list(folder.iterdir()), [], done.stdout + done.stderr)
                self.assertTrue((self.state / f'{job}.failed').exists())
        self.assertIn('failed last', self.run_agent('health').stdout)

    def test_a_dump_that_succeeds_leaves_the_dump_its_counts_and_its_checksum(self):
        done = self.run_agent('dump')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        [name] = self.finished()
        self.assertEqual(sorted(path.name for path in self.dumps.iterdir()), [name, f'{name}.counts', f'{name}.sha256'])
        self.assertEqual((self.dumps / f'{name}.sha256').read_text(encoding='utf-8').split()[1], name)
        self.assertEqual([path.name for path in self.state.iterdir()], ['dump.ok'])

    def test_a_failure_marked_on_a_full_disk_is_tried_again_after_a_quarter_of_an_hour(self):
        self.others_done('base', 'ship', 'check', 'prunecheck')
        self.mark('dump.failed', ago=QUARTER - 60)
        done = self.run_agent('run', seconds=4)
        self.assertEqual((self.finished(), done.returncode), ([], 124), done.stdout + done.stderr)
        self.mark('dump.failed', ago=QUARTER + 60)
        done = self.run_agent('run', seconds=6)
        self.assertEqual((len(self.finished()), done.returncode, done.stderr), (1, 124, ''), done.stdout)
        self.assertFalse((self.state / 'dump.failed').exists())

    def test_a_success_marked_on_a_full_disk_counts_from_its_files_time_and_the_loop_goes_on(self):
        self.others_done('base', 'check', 'prunecheck')
        self.mark('dump.ok', ago=3600)              # an hour ago: a daily dump is not due
        self.mark('ship.ok')                        # just now: not due
        done = self.run_agent('run', seconds=4)
        self.assertEqual((done.returncode, done.stderr, self.finished()), (124, '', []), done.stdout)
        self.assertNotIn('ship to the repository', done.stdout)
        self.mark('dump.ok', ago=25 * 3600)
        self.run_agent('run', seconds=6)
        self.assertEqual(len(self.finished()), 1)

    def test_the_start_clears_what_a_killed_container_left_and_a_dump_by_hand_leaves_the_loops_alone(self):
        left = [self.dumps / 'balik-20260101T000000Z.dump.part', self.dumps / 'balik-20260101T000000Z.dump.counts.part',
                self.bases / 'balik-20260101T000000Z.part']
        left[0].write_text('half', encoding='utf-8')
        left[1].write_text('half', encoding='utf-8')
        left[2].mkdir()
        self.assertEqual(self.run_agent('dump').returncode, 0)
        self.assertTrue(all(path.exists() for path in left), 'one of them may be the dump the loop is writing now')
        self.others_done('dump', 'base', 'ship', 'check', 'prunecheck')
        self.run_agent('run', seconds=3)
        self.assertFalse(any(path.exists() for path in left))
        self.assertEqual(len(self.finished()), 1)


class RestoreToAMomentTests(AgentCase):
    def test_a_restore_goes_to_its_own_moment_never_to_an_earlier_restores(self):
        """docs/ops/upgrade.md: going back leaves the moment in the data folder's settings, and every base backup after it
        carries them. A later restore to the end of the WAL would stop at that moment, without a word."""
        base = self.dir / 'basebackup'
        base.mkdir()
        (self.dir / 'postgresql.auto.conf').write_text("recovery_target_time = '2026-11-23 09:55:00+00'\n", encoding='utf-8')
        with tarfile.open(base / 'base.tar.gz', 'w:gz') as tar:
            tar.add(self.dir / 'postgresql.auto.conf', 'postgresql.auto.conf')
        with tarfile.open(base / 'pg_wal.tar.gz', 'w:gz'):
            pass
        for target in ('', '2026-12-24 08:00:00+00'):
            with self.subTest(target=target):
                data = self.dir / f'data{len(target)}'
                done = self.run_agent('prepare-pitr', str(base), str(self.dir / 'wal'), str(data), *([target] if target else []))
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                settings_ = (data / 'postgresql.auto.conf').read_text(encoding='utf-8').splitlines()
                said = [line for line in settings_ if line.startswith('recovery_target_time')]
                self.assertEqual(said[-1], f"recovery_target_time = '{target}'")      # the last one counts
