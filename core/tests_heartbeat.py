"""The farm server's heartbeat (deploy/scripts/heartbeat.sh) on canned answers: `COMPOSE` is a stand-in that answers each
check's question as the stack would, so a branch the go-live stack never reaches (its state is always well) is run
here. What is looked at is the lines the heartbeat prints for the check under test; the others answer whatever the
stand-in says. The go-live stack runs the same script on the real stack (deploy/ci/stack.sh, step heartbeat)."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

HEARTBEAT = Path(settings.BASE_DIR) / 'deploy' / 'scripts' / 'heartbeat.sh'
STAND_IN = """#!/bin/sh
# docker compose ... : the database's answer to the kept messages' question is $KEPT_ANSWER; anything else answers ok
for arg in "$@"; do
  case "$arg" in
    SQL=*kept_lost*) printf '%s\\n' "$KEPT_ANSWER"; exit "${KEPT_STATUS:-0}" ;;
  esac
done
echo ok
"""


class IngestKeptTests(SimpleTestCase):
    """REVIEW-followups-1 F1-1 and F1-4: the messages the ingest alone holds, as its status rows keep them across its
    restarts (sensors_ingest_status: `kept_lost` since the installation, `kept_lost_at` its last growth, `kept_unwritten`
    now). A loss within HEARTBEAT_KEPT_LOST_HOURS fails the heartbeat whatever restarted since; messages waiting to be
    written are said on a line of their own in every case, and nothing ever advises a restart."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        stand_in = self.dir / 'compose'
        stand_in.write_text(STAND_IN, encoding='utf-8')
        stand_in.chmod(0o755)
        self.env = {**os.environ, 'COMPOSE': f'sh {stand_in}', 'ENV_FILE': str(self.dir / 'none.env'),
                    'SECRETS_DIR': str(self.dir), 'HEARTBEAT_URL': '', 'HEARTBEAT_FAIL_URL': ''}

    def ingest_lines(self, answer, **env):
        done = subprocess.run(['sh', str(HEARTBEAT)], env={**self.env, 'KEPT_ANSWER': answer, **env},
                              capture_output=True, text=True, timeout=120)
        return [line for line in done.stdout.splitlines() if line[6:].startswith('ingest:')]

    def test_nothing_lost_nothing_waiting(self):
        self.assertEqual(self.ingest_lines('0 0 never old'), [
            'ok    ingest: no message kept from a discarded broker session lost in the last 24 h (0 since the '
            'installation)',
            'ok    ingest: no kept message waiting to be written'])

    def test_a_loss_within_the_window_fails_whatever_restarted_since(self):
        self.assertEqual(self.ingest_lines('12 0 2026-11-30T09:15Z recent'), [
            'FAIL  ingest: 12 messages kept from a discarded broker session were lost before they were written since '
            'the installation, the last at 2026-11-30T09:15Z, within the last 24 h (HEARTBEAT_KEPT_LOST_HOURS): a gap '
            'in the readings no broker redelivers; the ingest\'s log names each loss',
            'ok    ingest: no kept message waiting to be written'])

    def test_an_older_loss_is_said_and_passes(self):
        self.assertEqual(self.ingest_lines('12 0 2026-11-20T09:15Z old', HEARTBEAT_KEPT_LOST_HOURS='48'), [
            'ok    ingest: no message kept from a discarded broker session lost in the last 48 h (12 since the '
            'installation, the last at 2026-11-20T09:15Z)',
            'ok    ingest: no kept message waiting to be written'])

    def test_messages_waiting_are_said_and_no_restart_is_ever_advised(self):
        waiting = ('ok    ingest: WARNING 3 messages kept from a discarded broker session wait to be written (their '
                   'only copy): do not stop or restart the ingest until this is 0')
        self.assertEqual(self.ingest_lines('0 3 never old')[1], waiting)
        lines = self.ingest_lines('2 3 2026-11-30T09:15Z recent')       # a loss AND messages waiting: both said
        self.assertTrue(lines[0].startswith('FAIL  ingest: 2 messages kept'))
        self.assertEqual(lines[1], waiting)
        for answer in ('0 0 never old', '2 3 2026-11-30T09:15Z recent', '0 3 never old'):
            self.assertNotIn('restart the ingest', ' '.join(line for line in self.ingest_lines(answer)
                                                            if 'do not stop or restart' not in line))

    def test_an_answer_that_cannot_be_read_fails(self):
        for answer, status in (('psql: error: connection refused', '2'), ('', '0'), ('x 0 never old', '0')):
            with self.subTest(answer=answer):
                self.assertEqual(self.ingest_lines(answer, KEPT_STATUS=status),
                                 [f'FAIL  ingest: its counts could not be read ({answer})'])
