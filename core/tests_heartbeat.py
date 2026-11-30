"""The farm server's heartbeat (deploy/scripts/heartbeat.sh) on canned answers: `COMPOSE` is a stand-in that answers each
check's question as the stack would, and `curl` one that notes each ping, so a branch the go-live stack never reaches
(its state is always well) is run here. What is looked at is the lines the heartbeat prints for the check under test
and the pings it sends; the other checks answer whatever the stand-in says (in this container several fail, the same
way every run). The go-live stack runs the same script on the real stack (deploy/ci/stack.sh, step heartbeat)."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

HEARTBEAT = Path(settings.BASE_DIR) / 'deploy' / 'scripts' / 'heartbeat.sh'
STAND_IN = """#!/bin/sh
# docker compose ... : the database's answers to the kept messages' and the catch-up's questions are $KEPT_ANSWER and
# $CATCHUP_ANSWER; anything else answers ok
for arg in "$@"; do
  case "$arg" in
    SQL=*kept_lost*) printf '%s\\n' "$KEPT_ANSWER"; exit "${KEPT_STATUS:-0}" ;;
    SQL=*probe_day_catch_ups*) printf '%s\\n' "${CATCHUP_ANSWER:-none}"; exit 0 ;;
  esac
done
echo ok
"""
CURL = """#!/bin/sh
# curl ... URL: the URL asked, and the body sent with it (--data-binary @-), noted in $PINGS
url= body=
for arg in "$@"; do url=$arg; case "$arg" in @-) body=$(cat) ;; esac; done
printf '%s\\n' "$url" >> "$PINGS"
[ -z "$body" ] || printf '%s\\n' "$body" | sed 's/^/  | /' >> "$PINGS"
"""
WAITING = ('ok    ingest: WARNING 3 messages kept from a discarded broker session wait to be written (their only copy): '
           'do not stop or restart the ingest until this is 0')
NONE_WAITING = 'ok    ingest: no kept message waiting to be written'


class HeartbeatCase(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / 'bin').mkdir()
        for name, text in (('compose', STAND_IN), ('bin/curl', CURL)):
            (self.dir / name).write_text(text, encoding='utf-8')
            (self.dir / name).chmod(0o755)
        self.env = {**os.environ, 'COMPOSE': f'sh {self.dir / "compose"}', 'ENV_FILE': str(self.dir / 'none.env'),
                    'SECRETS_DIR': str(self.dir), 'HEARTBEAT_URL': '', 'HEARTBEAT_FAIL_URL': '',
                    'HEARTBEAT_STATE_FILE': str(self.dir / 'failing'), 'PINGS': str(self.dir / 'pings'),
                    'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'KEPT_ANSWER': '0 0 0 never'}

    def run_heartbeat(self, **env):
        return subprocess.run(['sh', str(HEARTBEAT)], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=120)

    def ingest_lines(self, answer, **env):
        done = self.run_heartbeat(KEPT_ANSWER=answer, **env)
        return [line for line in done.stdout.splitlines() if line[6:].startswith('ingest:')]

    def urls(self):
        path = self.dir / 'pings'
        lines = path.read_text(encoding='utf-8').splitlines() if path.exists() else []
        return [line for line in lines if not line.startswith('  | ')]

    def bodies(self):
        path = self.dir / 'pings'
        return [line[4:] for line in path.read_text(encoding='utf-8').splitlines() if line.startswith('  | ')]


class IngestKeptTests(HeartbeatCase):
    """REVIEW-followups-1 F1-1, REVIEW-followups-2 F2-1: the messages the ingest alone held and lost, as its status rows
    keep them across its restarts (`sensors_ingest_status.kept_lost`), against the last total a person acknowledged
    (`sensors_kept_loss_acks`, manage.py ack_kept_loss or the Sensors overview). A loss not acknowledged fails the
    heartbeat until it is, never cleared by time or by a restart; messages waiting to be written are said on a line of
    their own in every case, and nothing ever advises a restart. The answer: lost, waiting, acknowledged, the last
    loss's time."""

    def test_nothing_lost_nothing_waiting(self):
        self.assertEqual(self.ingest_lines('0 0 0 never'), [
            'ok    ingest: no message kept from a discarded broker session lost (0 since the installation)',
            NONE_WAITING])

    def test_a_loss_not_acknowledged_fails_and_says_how_to_acknowledge_it(self):
        self.assertEqual(self.ingest_lines('12 0 10 2026-11-30T09:15Z'), [
            'FAIL  ingest: 2 messages kept from a discarded broker session were lost before they were written since the '
            'last acknowledgement (12 since the installation, the last at 2026-11-30T09:15Z): a gap in the readings no '
            'broker redelivers; the ingest\'s log names each loss. Once looked at, acknowledge it on the Sensors '
            'overview or with manage.py ack_kept_loss',
            NONE_WAITING])

    def test_an_acknowledged_loss_passes_and_a_new_one_fails_again(self):
        self.assertEqual(self.ingest_lines('12 0 12 2026-11-30T09:15Z')[0],
                         'ok    ingest: no message kept from a discarded broker session lost since the last '
                         'acknowledgement (12 since the installation, the last at 2026-11-30T09:15Z, acknowledged)')
        self.assertTrue(self.ingest_lines('13 0 12 2026-11-30T11:40Z')[0].startswith(
            'FAIL  ingest: 1 messages kept from a discarded broker session were lost before they were written since '
            'the last acknowledgement (13 since the installation'))

    def test_no_time_window_clears_a_loss(self):
        # an old loss not acknowledged still fails (REVIEW-followups-2 F2-1: acknowledged, never cleared by the clock)
        self.assertTrue(self.ingest_lines('4 0 0 2025-01-01T00:00Z')[0].startswith('FAIL  ingest: 4 messages kept'))

    def test_messages_waiting_are_said_and_no_restart_is_ever_advised(self):
        self.assertEqual(self.ingest_lines('0 3 0 never')[1], WAITING)
        lines = self.ingest_lines('2 3 0 2026-11-30T09:15Z')       # a loss AND messages waiting: both said
        self.assertTrue(lines[0].startswith('FAIL  ingest: 2 messages kept'))
        self.assertEqual(lines[1], WAITING)
        for answer in ('0 0 0 never', '2 3 0 2026-11-30T09:15Z', '0 3 0 never', '5 0 5 2026-11-30T09:15Z'):
            said = ' '.join(line for line in self.ingest_lines(answer) if 'do not stop or restart' not in line)
            self.assertNotIn('restart', said)

    def test_an_answer_that_cannot_be_read_fails(self):
        for answer, status in (('psql: error: connection refused', '2'), ('', '0'), ('x 0 0 never', '0'),
                               ('1 2 3', '0')):
            with self.subTest(answer=answer):
                self.assertEqual(self.ingest_lines(answer, KEPT_STATUS=status),
                                 [f'FAIL  ingest: its counts could not be read ({answer})'])


class FailureAlertTests(HeartbeatCase):
    """REVIEW-followups-2 F2-1: one failure held for long (a kept loss not yet acknowledged) must not hide the next. The
    heartbeat's last line names every failing check, the failing lines go to HEARTBEAT_FAIL_URL as the body, and when a
    check fails that did not fail at the last run (HEARTBEAT_STATE_FILE keeps the names), the success address is asked
    first, so a monitor that alerts only when its state changes (healthchecks.io, Uptime Kuma: down while already down
    says nothing) goes up and down again and alerts for the new failure."""

    def setUp(self):
        super().setUp()
        self.env.update(HEARTBEAT_URL='https://monitor.invalid/ping/abc',
                        HEARTBEAT_FAIL_URL='https://monitor.invalid/ping/abc/fail')

    def test_a_new_failing_check_alerts_again_and_a_held_one_does_not(self):
        lost = '12 0 10 2026-11-30T09:15Z'
        first = self.run_heartbeat(KEPT_ANSWER=lost)
        self.assertEqual(first.returncode, 1)
        self.assertIn('ingest', first.stdout.splitlines()[-1])
        self.assertEqual(self.urls(), ['https://monitor.invalid/ping/abc/fail'])   # no state yet: one alert
        self.assertTrue(any(body.startswith('FAIL  ingest: 2 messages kept') for body in self.bodies()))

        (self.dir / 'pings').unlink()
        held = self.run_heartbeat(KEPT_ANSWER=lost)
        self.assertEqual(self.urls(), ['https://monitor.invalid/ping/abc/fail'])   # nothing new: no second alert
        self.assertNotIn('newly failing', held.stdout)

        (self.dir / 'pings').unlink()
        new = self.run_heartbeat(KEPT_ANSWER=lost, CATCHUP_ANSWER='2026-11-30 05:00 UTC late')
        self.assertEqual(self.urls(), ['https://monitor.invalid/ping/abc', 'https://monitor.invalid/ping/abc/fail'])
        last = new.stdout.splitlines()[-1]
        self.assertIn('ingest', last)
        self.assertIn('newly failing: probe days', last)
        self.assertIn('newly failing: probe days', self.bodies())

    def test_the_last_line_names_every_failing_check(self):
        done = self.run_heartbeat(KEPT_ANSWER='12 0 10 2026-11-30T09:15Z',
                                  CATCHUP_ANSWER='2026-11-30 05:00 UTC late')
        failing = {line[6:].split(':')[0] for line in done.stdout.splitlines() if line.startswith('FAIL  ')}
        self.assertIn('probe days', failing)
        last = done.stdout.splitlines()[-1]
        self.assertTrue(last.startswith('heartbeat: failing: '), last)
        self.assertEqual(set(last.removeprefix('heartbeat: failing: ').split('; newly')[0].split(', ')), failing)
