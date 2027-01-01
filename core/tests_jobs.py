"""The server's jobs loop (deploy/web/jobs.sh, the compose service `jobs`) as the jobs container runs it: sh and
coreutils' timeout in the image the suite runs in (the web image's own base), its jobs a stand-in `python` first on
the PATH that passes, fails, hangs or ignores SIGTERM as a file of the test says; the loop turns every second here
(JOBS_*_SECONDS 1), its state in a folder of the test's own. What it says is read as the container's health check and
the heartbeat (deploy/scripts/heartbeat.sh) read it: `jobs.sh health`. On the production stack the same is proved
with a real job failing for a real reason (deploy/ci/stack.sh, step heartbeat)."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core.testing import until

JOBS = Path(settings.BASE_DIR) / 'deploy' / 'web' / 'jobs.sh'
WAIT = 60                      # seconds a turn may take on a loaded runner (each is about a second here)
STAND_IN = """#!/bin/sh
# python manage.py JOB ...: notes the job, then does what a file named after it says, else passes
job=$2
case "${3:-}" in --check) echo "$job --check" ;; *) echo "$job" ;; esac >> "$STAND_IN/ran"
[ ! -f "$STAND_IN/say.$job" ] || cat "$STAND_IN/say.$job"
if [ -f "$STAND_IN/hang.$job" ]; then echo $$ > "$STAND_IN/pids.$job"; exec sleep 600; fi
if [ -f "$STAND_IN/stubborn.$job" ]; then
  trap '' TERM
  sleep 600 &
  echo "$$ $!" > "$STAND_IN/pids.$job"
  wait
fi
[ -f "$STAND_IN/fail.$job" ] && exit 3
exit 0
"""
WHOLE = 'must be a whole number of seconds of at least 1'
NOT_GOING = "the jobs' loop has not said it is going (just started, or a failure it could not write down: see its log)"


def running(pid):
    """Whether process `pid` still runs (a zombie, ended and not yet reaped by whoever inherited it, does not)."""
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state not in ('Z', 'X')
CHECKS = ['check_stock', 'check_inventory', 'check_withdrawal --check', 'check_hr', 'check_reports', 'check_experiments']
FIRST_TURN = ['sensor_broker_sync', 'generate_tasks', 'close_probe_days', 'sensors_housekeeping', 'clearsessions']


class JobsLoopTests(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for name in ('bin', 'state', 'stand-in'):
            (self.dir / name).mkdir()
        python = self.dir / 'bin' / 'python'
        python.write_text(STAND_IN, encoding='utf-8')
        python.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}',
                    'STAND_IN': str(self.dir / 'stand-in'), 'JOBS_STATE_DIR': str(self.dir / 'state'),
                    'JOBS_TURN_SECONDS': '1', 'JOBS_BROKER_SECONDS': '1', 'JOBS_TASKS_SECONDS': '1',
                    'JOBS_TIMEOUT_SECONDS': '2', 'BACKUP_PROOF_HOUR': self.hour(12)}
        self.env.pop('SENSORS_BROKER_EXTRA', None)

    @staticmethod
    def hour(ahead):
        """The hour of the day (UTC) that many hours from now: the checks of the records keep out of the proof's hours."""
        return str((datetime.now(timezone.utc).hour + ahead) % 24)

    def tell(self, what, job):
        (self.dir / 'stand-in' / f'{what}.{job}').touch()

    def untell(self, what, job):
        (self.dir / 'stand-in' / f'{what}.{job}').unlink()

    def ran(self):
        path = self.dir / 'stand-in' / 'ran'
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def checked(self):
        return [job for job in self.ran() if job.startswith('check_')]

    def start(self, **env):
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        loop = subprocess.Popen(['sh', str(JOBS)], env={**self.env, **env}, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        loop.log = log
        self.addCleanup(self.end, loop)
        return loop

    def end(self, loop):
        if loop.poll() is None:
            os.killpg(loop.pid, signal.SIGKILL)       # the loop and whatever job it runs
            loop.wait()

    def output(self, loop):
        loop.log.seek(0)
        return loop.log.read().decode()

    def health(self, **env):
        done = subprocess.run(['sh', str(JOBS), 'health'], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=WAIT)
        return done.returncode, done.stdout.strip()

    def gone(self, job):
        """The stand-in's processes of `job` (itself and its child) ended: the whole job, not only its first process."""
        pids = (self.dir / 'stand-in' / f'pids.{job}').read_text(encoding='utf-8').split()
        self.assertTrue(pids)
        until(lambda: not any(running(pid) for pid in pids), WAIT, f'the processes of {job} ({pids}) ended')

    def failing(self, job):
        """What the health check says once it names `job` as failing."""
        def said():
            code, text = self.health()
            return text if code == 1 and f'{job}: ' in text else None
        return until(said, WAIT, f'the health check naming {job} as failing')

    def test_a_failing_job_is_named_the_others_still_run_and_its_next_success_clears_it(self):
        self.assertEqual(self.health(), (1, NOT_GOING))
        self.tell('fail', 'close_probe_days')
        loop = self.start()
        self.assertRegex(self.failing('close_probe_days'),
                         r'^failing: close_probe_days: exit 3, at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        until(lambda: self.ran().count('sensor_broker_sync') >= 2, WAIT, 'a second turn')
        self.assertEqual(self.ran()[:5], FIRST_TURN)             # the jobs after it in its turn ran
        self.assertIn('jobs: ERROR: close_probe_days failed: exit 3', self.output(loop))
        self.untell('fail', 'close_probe_days')
        until(lambda: self.health() == (0, 'ok'), WAIT, 'the health check ok again after a run that passed')
        self.assertEqual(list((self.dir / 'state').glob('jobs.failed.*')), [])

    def test_a_job_that_hangs_is_ended_at_its_time_counted_as_failed_and_the_loop_goes_on(self):
        self.tell('hang', 'generate_tasks')
        loop = self.start()
        self.assertIn('generate_tasks: timed out after 2 s, at ', self.failing('generate_tasks'))
        self.gone('generate_tasks')
        until(lambda: self.ran().count('sensor_broker_sync') >= 2, WAIT, 'a second turn past the hanging job')
        self.assertEqual(self.ran()[:5], FIRST_TURN)
        self.assertIn('jobs: ERROR: generate_tasks failed: timed out after 2 s', self.output(loop))
        self.untell('hang', 'generate_tasks')
        until(lambda: self.health() == (0, 'ok'), WAIT, 'the health check ok again once the job passes')

    def test_the_records_checks_run_once_a_day_one_a_turn_and_the_other_jobs_between_them(self):
        loop = self.start()
        until(lambda: len(self.checked()) == len(CHECKS), WAIT, 'the six checks')
        turns = self.ran().count('sensor_broker_sync')
        until(lambda: self.ran().count('sensor_broker_sync') >= turns + 3, WAIT, 'three turns more')
        self.assertEqual(self.checked(), CHECKS)                 # each once, in its order, and not again the same day
        between = ' '.join(self.ran()).split('check_')[2:]       # what ran between one check and the next
        self.assertTrue(all('sensor_broker_sync' in each for each in between), self.ran())
        self.assertIsNone(loop.poll())

    def test_the_records_checks_keep_out_of_the_proofs_hours_and_wait_for_a_backup(self):
        for env in ({'BACKUP_PROOF_HOUR': self.hour(0)}, {'BACKUP_PROOF_HOUR': self.hour(-1), 'BACKUP_PROOF_MINUTES': '180'}):
            with self.subTest(env=env):
                loop = self.start(**env)
                until(lambda: self.ran().count('sensor_broker_sync') >= 3, WAIT, 'three turns in the proof\'s hours')
                self.assertEqual(self.checked(), [])
                self.end(loop)
                (self.dir / 'stand-in' / 'ran').unlink()
        (self.dir / 'stand-in' / 'say.backup_under_way').write_text('a backup is being taken (pg_dump)\n', encoding='utf-8')
        loop = self.start()
        until(lambda: self.ran().count('sensor_broker_sync') >= 3, WAIT, 'three turns beside the backup')
        self.assertEqual(self.checked(), [])
        self.assertEqual(self.output(loop).count("the records' checks wait: a backup is being taken (pg_dump)"), 1)
        self.untell('say', 'backup_under_way')
        until(lambda: len(self.checked()) == len(CHECKS), WAIT, 'the checks once the backup is done')

    def test_a_records_check_has_a_time_of_its_own_and_the_loop_is_well_while_it_waits_for_it(self):
        self.tell('hang', 'check_stock')
        own = {'JOBS_TIMEOUT_SECONDS': '2', 'JOBS_STALE_SECONDS': '13', 'JOBS_CHECK_TIMEOUT_SECONDS': '18'}
        self.start(**own)
        until(lambda: (self.dir / 'stand-in' / 'pids.check_stock').exists(), WAIT, 'the check under way')
        alive = self.dir / 'state' / 'jobs.alive'
        past = until(lambda: time.time() - alive.stat().st_mtime > 14 and self.health(**own), WAIT, 'the check past the staleness')
        self.assertEqual(past, (0, 'ok'))                        # 14 s without a turn, and the loop is not said to be stuck
        found = until(lambda: self.health(**own)[0] and self.health(**own)[1], WAIT, 'the check ended at its own time')
        self.assertIn('check_stock: timed out after 18 s, at ', found)
        self.assertFalse((self.dir / 'state' / 'jobs.waits').exists())

    def test_a_closing_of_probe_days_past_its_time_names_its_step_as_the_cause_and_the_cure(self):
        # Review 4, R4-7: a step of the probe days' catch-up longer than the time limit is rolled back at every turn
        # and never gets through; the log says so beside the time-out (the command names each step before it begins),
        # not only "timed out", so the cure (a longer limit) is in the log.
        self.tell('hang', 'close_probe_days')
        loop = self.start()
        self.assertIn('close_probe_days: timed out after 2 s, at ', self.failing('close_probe_days'))
        self.gone('close_probe_days')
        until(lambda: 'jobs: ERROR: close_probe_days failed: timed out after 2 s' in self.output(loop), WAIT,
              'the time-out in the log')
        # the cause read from the job's own last line: a step not done, a wait for the lock (REVIEW-followups-1 F1-5),
        # or a hang between steps
        self.assertIn('jobs: close_probe_days: its last line above says where it was cut. A "closing ..." with no '
                      '"done in": that step did not end within JOBS_TIMEOUT_SECONDS (2 s) and was rolled back; a step '
                      'that never fits is begun again at every turn and never gets through: raise JOBS_TIMEOUT_SECONDS. '
                      '"waiting for the closing\'s lock": another closing held it (a manual close_probe_days). A step '
                      'already "done in": it hung before the next one began (the database)', self.output(loop))

    def test_a_job_that_ignores_sigterm_is_killed_after_the_grace_and_counted_as_failed(self):
        self.tell('stubborn', 'sensors_housekeeping')
        loop = self.start()
        self.assertIn('sensors_housekeeping: killed (its 2 s up and SIGTERM not heeded within 10 s, or out of memory)',
                      self.failing('sensors_housekeeping'))
        self.gone('sensors_housekeeping')
        until(lambda: 'clearsessions' in self.ran(), WAIT, 'the job after the killed one')
        self.assertIsNone(loop.poll())

    def test_a_loop_that_stops_coming_round_is_unhealthy_and_says_so_beside_the_failing_jobs(self):
        state = self.dir / 'state'
        (state / 'jobs.alive').touch()
        self.assertEqual(self.health(), (0, 'ok'))
        stale = (state / 'jobs.alive').stat().st_mtime - 601
        os.utime(state / 'jobs.alive', (stale, stale))
        code, said = self.health()
        self.assertEqual(code, 1)
        self.assertRegex(said, r"^the jobs' loop has not come round for 6\d\d s \(limit 600 s\)$")
        (state / 'jobs.failed.generate_tasks').write_text('generate_tasks: exit 1, at 2026-11-28T10:00:00Z\n',
                                                          encoding='utf-8')
        self.assertEqual(self.health()[1].split('; ', 1)[1], 'failing: generate_tasks: exit 1, at 2026-11-28T10:00:00Z')

    def test_a_failure_that_cannot_be_written_down_turns_the_health_check_red_at_once(self):
        # Where the marker is written beside itself first stands a folder: the write fails as a full or read-only
        # folder makes it fail (for root too). Never "ok" with a failure unsaid; said again once the job passes.
        (self.dir / 'state' / '.jobs.failed.close_probe_days.tmp').mkdir()
        self.tell('fail', 'close_probe_days')
        loop = self.start()
        until(lambda: 'the failure of close_probe_days could not be written' in self.output(loop), WAIT,
              'the loop saying it could not write the failure down')
        self.assertEqual(self.health(), (1, NOT_GOING))
        until(lambda: self.ran().count('close_probe_days') >= 3, WAIT, 'two more turns of the failing job')
        self.assertEqual(self.health(), (1, NOT_GOING))           # never said well while the failure is unsaid
        self.untell('fail', 'close_probe_days')
        until(lambda: self.health() == (0, 'ok'), WAIT, 'the health check ok once the job passes')

    def test_a_marker_read_empty_still_names_its_job(self):
        state = self.dir / 'state'
        (state / 'jobs.alive').touch()
        (state / 'jobs.failed.generate_tasks').write_text('', encoding='utf-8')
        self.assertEqual(self.health(), (1, 'failing: generate_tasks: failed (its marker says no more)'))

    def test_timings_that_make_no_sense_are_refused_at_the_start_and_by_the_health_check(self):
        cases = [
            ({'JOBS_TIMEOUT_SECONDS': '590'},
             "JOBS_TIMEOUT_SECONDS (590) and the kill's grace (10) must end inside JOBS_STALE_SECONDS (600)"),
            ({'JOBS_TIMEOUT_SECONDS': '700', 'JOBS_STALE_SECONDS': '600'},
             "JOBS_TIMEOUT_SECONDS (700) and the kill's grace (10) must end inside JOBS_STALE_SECONDS (600)"),
            ({'JOBS_TURN_SECONDS': '600'}, 'JOBS_TURN_SECONDS (600) must be shorter than JOBS_STALE_SECONDS (600)'),
            # review 4, R4-8: four fifths of 1 s in whole seconds is a budget of 0, which the closing refuses every hour
            ({'JOBS_TIMEOUT_SECONDS': '1'}, 'JOBS_TIMEOUT_SECONDS (1) must be at least 2: the closing of probe days '
                                            'is given four fifths of it, in whole seconds'),
            ({'JOBS_BROKER_SECONDS': '0'}, f"JOBS_BROKER_SECONDS {WHOLE}, not '0'"),
            ({'JOBS_TASKS_SECONDS': '08'}, f"JOBS_TASKS_SECONDS {WHOLE}, not '08'"),        # no octal, no leading 0
            ({'JOBS_STALE_SECONDS': 'ten'}, f"JOBS_STALE_SECONDS {WHOLE}, not 'ten'"),
            ({'JOBS_CHECK_TIMEOUT_SECONDS': '0'}, f"JOBS_CHECK_TIMEOUT_SECONDS {WHOLE}, not '0'"),
            ({'BACKUP_PROOF_HOUR': '24'}, 'BACKUP_PROOF_HOUR (24) is not an hour of the day (0 to 23)'),
            ({'BACKUP_PROOF_MINUTES': '3h'}, 'BACKUP_PROOF_MINUTES (3h) is not a number of minutes'),
            ({'BACKUP_PROOF_MINUTES': '1440'}, "BACKUP_PROOF_MINUTES (1440) leave no hour of the day for the records' checks"),
        ]
        for env, why in cases:
            with self.subTest(env=env):
                loop = self.start(**env)
                self.assertEqual(loop.wait(timeout=WAIT), 1)
                self.assertIn(f'jobs: refused to start: {why}', self.output(loop))
                self.assertEqual(self.health(**env), (1, f"the jobs' timings make no sense: {why}"))
        self.assertEqual(self.ran(), [])                          # no job ran on any of them

    def test_an_empty_setting_is_its_default(self):
        """compose passes a setting farm.env leaves out as empty: the loop takes its default, never refuses."""
        self.start(JOBS_TIMEOUT_SECONDS='', JOBS_STALE_SECONDS='')
        until(lambda: self.health(JOBS_TIMEOUT_SECONDS='', JOBS_STALE_SECONDS='') == (0, 'ok'), WAIT, 'a first turn')

    def test_sigterm_during_a_job_ends_the_job_and_then_the_loop(self):
        # A stop of the container: the job under way is passed SIGTERM at once (not waited for to its time limit, which
        # Docker's grace would cut with a SIGKILL of everything), and the loop ends with 0 once the job has ended.
        self.tell('hang', 'generate_tasks')
        loop = self.start(JOBS_TIMEOUT_SECONDS='300')
        until(lambda: (self.dir / 'stand-in' / 'pids.generate_tasks').exists(), WAIT, 'the job under way')
        os.kill(loop.pid, signal.SIGTERM)
        self.assertEqual(loop.wait(timeout=WAIT), 0)
        self.assertIn('jobs: stopped; generate_tasks was ended with the loop', self.output(loop))
        self.gone('generate_tasks')

    def test_sigterm_ends_the_loop_between_its_turns_and_an_unknown_argument_is_refused(self):
        loop = self.start()
        until(lambda: self.health() == (0, 'ok'), WAIT, 'a first turn')
        os.kill(loop.pid, signal.SIGTERM)
        self.assertEqual(loop.wait(timeout=WAIT), 0)
        done = subprocess.run(['sh', str(JOBS), 'now'], env=self.env, capture_output=True, text=True, timeout=WAIT)
        self.assertEqual((done.returncode, done.stderr.strip()), (2, 'usage: jobs.sh [health]'))
