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
# $CATCHUP_ANSWER; with $ALL_BAD every other question is answered as a failure; anything else answers ok
for arg in "$@"; do
  case "$arg" in
    SQL=*kept_lost*) printf '%s\\n' "$KEPT_ANSWER"; exit "${KEPT_STATUS:-0}" ;;
    SQL=*probe_day_catch_ups*) printf '%s\\n' "${CATCHUP_ANSWER:-none}"; exit 0 ;;
  esac
done
if [ -n "${ALL_BAD:-}" ]; then
  case "$*" in
    *"ps -a"*) printf '%s\\n' 'db running unhealthy 0' 'web exited  1' 'release exited  1'; exit 0 ;;
    *"jobs.sh health"*) echo "the jobs' loop has not come round for 900 s (limit 600 s); failing: generate_tasks: exit 3, at 2026-12-01T10:00:00Z; close_probe_days: timed out after 300 s, at 2026-12-01T10:05:00Z"; exit 1 ;;
    *alarm_worker_health*) echo 'The alarms are NOT being checked'; exit 1 ;;
    *printenv*) exit 0 ;;
    *"agent.sh health"*) echo 'the last dump is overdue'; exit 1 ;;
    *SQL=*) echo 'not an answer'; exit 0 ;;
    *sensors_storage*) echo 'a retention job deletes readings'; exit 1 ;;
  esac
fi
echo ok
"""
CURL = """#!/bin/sh
# curl ... URL: the URL asked, and the body sent with it (--data-binary @-), noted in $PINGS
url= body=
for arg in "$@"; do url=$arg; case "$arg" in @-) body=$(cat) ;; esac; done
printf '%s\\n' "$url" >> "$PINGS"
[ -z "$body" ] || printf '%s\\n' "$body" | sed 's/^/  | /' >> "$PINGS"
"""
WAITING = ('ok    kept waiting: WARNING 3 messages kept from a discarded broker session wait to be written (their only '
           'copy): do not stop or restart the ingest until this is 0')
NONE_WAITING = 'ok    kept waiting: no kept message waiting to be written'
MAIN, MAIN_FAIL = 'https://hc-ping.com/main', 'https://hc-ping.com/main/fail'
KEPT, KEPT_FAIL = 'https://hc-ping.com/kept', 'https://hc-ping.com/kept/fail'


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
                    'HEARTBEAT_KEPT_LOSS_URL': '', 'HEARTBEAT_KEPT_LOSS_FAIL_URL': '', 'PINGS': str(self.dir / 'pings'),
                    'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'KEPT_ANSWER': '0 0 0 never 5'}

    def run_heartbeat(self, **env):
        return subprocess.run(['sh', str(HEARTBEAT)], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=120)

    def kept_lines(self, answer, **env):
        done = self.run_heartbeat(KEPT_ANSWER=answer, **env)
        return [line for line in done.stdout.splitlines() if line[6:].startswith('kept ')]

    def pings(self):
        path = self.dir / 'pings'
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def urls(self):
        return [line for line in self.pings() if not line.startswith('  | ')]


class KeptLossTests(HeartbeatCase):
    """REVIEW-followups-1 F1-1, REVIEW-followups-2 F2-1: the messages the ingest alone held and lost, as its status rows
    keep them across its restarts (`sensors_ingest_status.kept_lost`), against the last total a person acknowledged
    (`sensors_kept_loss_acks`, manage.py ack_kept_loss or the Sensors overview). A loss not acknowledged fails until it
    is, never cleared by time or by a restart; messages waiting to be written are said on a line of their own in every
    case, and nothing ever advises a restart. The answer: lost, waiting, acknowledged, the last loss's time, and the age
    in seconds of the ingest's newest status (-1: none yet)."""

    def test_nothing_lost_nothing_waiting(self):
        self.assertEqual(self.kept_lines('0 0 0 never 5'), [
            'ok    kept loss: no message kept from a discarded broker session lost (0 since the installation)',
            NONE_WAITING])

    def test_a_loss_not_acknowledged_fails_and_says_how_to_acknowledge_it(self):
        self.assertEqual(self.kept_lines('12 0 10 2026-11-30T09:15Z 5')[0],
                         'FAIL  kept loss: 2 messages kept from a discarded broker session were lost before they were '
                         'written since the last acknowledgement (12 since the installation, the last at '
                         '2026-11-30T09:15Z): a gap in the readings no broker redelivers; the ingest\'s log names each '
                         'loss. Once looked at, acknowledge it on the Sensors overview or with manage.py ack_kept_loss')

    def test_an_acknowledged_loss_passes_and_a_new_one_fails_again(self):
        self.assertEqual(self.kept_lines('12 0 12 2026-11-30T09:15Z 5')[0],
                         'ok    kept loss: no message kept from a discarded broker session lost since the last '
                         'acknowledgement (12 since the installation, the last at 2026-11-30T09:15Z, acknowledged)')
        self.assertTrue(self.kept_lines('13 0 12 2026-11-30T11:40Z 5')[0].startswith('FAIL  kept loss: 1 messages kept'))

    def test_no_time_window_clears_a_loss(self):
        self.assertTrue(self.kept_lines('4 0 0 2025-01-01T00:00Z 5')[0].startswith('FAIL  kept loss: 4 messages kept'))

    def test_messages_waiting_are_said_and_no_restart_is_ever_advised(self):
        self.assertEqual(self.kept_lines('0 3 0 never 5')[1], WAITING)
        lines = self.kept_lines('2 3 0 2026-11-30T09:15Z 5')       # a loss AND messages waiting: both said
        self.assertTrue(lines[0].startswith('FAIL  kept loss: 2 messages kept'))
        self.assertEqual(lines[1], WAITING)
        for answer in ('0 0 0 never 5', '2 3 0 2026-11-30T09:15Z 5', '0 3 0 never 5', '0 0 0 never 400'):
            said = ' '.join(line for line in self.kept_lines(answer) if 'do not stop or restart' not in line)
            self.assertNotIn('restart', said)

    def test_a_status_older_than_90_s_is_never_taken_for_none_waiting(self):
        # REVIEW-followups-3 F3-4: a commit longer than 90 s (a slow database, the backlog case) holds the writer, and its
        # rows grow old: what waits is not known now, so the restart the line exists to prevent is not invited
        self.assertEqual(self.kept_lines('0 0 0 never 400')[1],
                         'ok    kept waiting: WARNING the ingest\'s status is 400 s old (status unknown; 0 waited then): '
                         'do not stop or restart the ingest until it reports again')
        self.assertEqual(self.kept_lines('0 0 0 never -1')[1],
                         'ok    kept waiting: no status of the ingest yet')

    def test_an_answer_that_cannot_be_read_fails(self):
        for answer, status in (('psql: error: connection refused', '2'), ('', '0'), ('x 0 0 never 5', '0'),
                               ('1 2 3 never', '0')):
            with self.subTest(answer=answer):
                self.assertEqual(self.kept_lines(answer, KEPT_STATUS=status),
                                 [f'FAIL  kept loss: its counts could not be read ({answer})'])


class KeptLossCheckTests(HeartbeatCase):
    """REVIEW-followups-3 F3-1: the one failure held on purpose until a person acknowledges it, the kept loss, has a
    monitor check of its own (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL): its success or its failure is
    pinged there at every run, and the main check never carries it, so it can never hide another failure. Without that
    check configured, the kept loss fails the main check (the safe side). Nothing pings up and then down to alert again."""

    def setUp(self):
        super().setUp()
        self.env.update(HEARTBEAT_URL=MAIN, HEARTBEAT_FAIL_URL=MAIN_FAIL)

    def test_without_its_own_check_a_loss_fails_the_main_check(self):
        done = self.run_heartbeat(KEPT_ANSWER='12 0 10 2026-11-30T09:15Z 5')
        self.assertIn('FAIL  kept loss: 2 messages kept', done.stdout)
        self.assertIn('kept loss', done.stdout.splitlines()[-1])
        self.assertEqual(self.urls(), [MAIN_FAIL])                       # one ping, never an up before a down

    def test_with_its_own_check_a_loss_is_said_there_and_never_fails_the_main_check(self):
        env = {'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}
        done = self.run_heartbeat(KEPT_ANSWER='12 0 10 2026-11-30T09:15Z 5', **env)
        self.assertNotIn('FAIL  kept loss', done.stdout)
        self.assertIn('ok    kept loss: WARNING 2 messages kept', done.stdout)        # said, on its own check
        self.assertNotIn('kept loss', done.stdout.splitlines()[-1])
        self.assertEqual(self.urls(), [KEPT_FAIL, MAIN_FAIL])          # the main fails here for this container's own
        body = [line[4:] for line in self.pings() if line.startswith('  | ')]
        self.assertTrue(body[0].startswith('FAIL  kept loss: 2 messages kept'), body)
        (self.dir / 'pings').unlink()
        self.run_heartbeat(KEPT_ANSWER='12 0 12 2026-11-30T09:15Z 5', **env)  # acknowledged: its check is well again
        self.assertEqual(self.urls(), [KEPT, MAIN_FAIL])

    def test_half_a_check_is_no_check(self):
        done = self.run_heartbeat(KEPT_ANSWER='12 0 10 2026-11-30T09:15Z 5', HEARTBEAT_KEPT_LOSS_URL=KEPT)
        self.assertIn('FAIL  kept loss: 2 messages kept', done.stdout)
        self.assertEqual(self.urls(), [MAIN_FAIL])

    def test_counts_that_cannot_be_read_fail_the_main_check_and_leave_the_loss_check_unpinged(self):
        env = {'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}
        done = self.run_heartbeat(KEPT_ANSWER='psql: error', KEPT_STATUS='2', **env)
        self.assertIn('FAIL  kept loss: its counts could not be read', done.stdout)
        self.assertEqual(self.urls(), [MAIN_FAIL])          # its own check goes late: its monitor says no ping came


class CheckNameTests(HeartbeatCase):
    """REVIEW-followups-3 F3-2: every check has a name of its own (the words before the first ":" of its line), and the
    last line names every failing check, so one held failure is told apart from the next."""

    def test_with_every_check_failing_no_two_lines_share_a_name(self):
        done = self.run_heartbeat(ALL_BAD='1', KEPT_ANSWER='psql: error', KEPT_STATUS='2',
                                  CATCHUP_ANSWER='2026-11-30 05:00 UTC late', HEARTBEAT_REQUIRE_DEADMAN='1')
        names = [line[6:].split(':')[0] for line in done.stdout.splitlines() if line.startswith('FAIL  ')]
        self.assertEqual(len(names), len(set(names)), names)
        for name in ('service db', 'service web', 'release', 'jobs loop', 'jobs generate_tasks', 'jobs close_probe_days',
                     'alarms worker', 'alarms dead man', 'docker', 'disk', 'backup', 'timescaledb', 'probe days',
                     'sensors silence', 'kept loss', 'sensors storage', 'too old'):
            with self.subTest(name=name):
                self.assertIn(name, names)
        last = done.stdout.splitlines()[-1]
        self.assertTrue(last.startswith('heartbeat: failing: '), last)
        self.assertEqual(last.removeprefix('heartbeat: failing: ').split(', '), sorted(set(names)))
