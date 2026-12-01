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
# $CATCHUP_ANSWER, the too-old question's $TOO_OLD_ANSWER (when set); with $ALL_BAD every other question is answered as
# a failure; anything else answers ok
for arg in "$@"; do
  case "$arg" in
    SQL=*kept_lost*) printf '%s\\n' "$KEPT_ANSWER"; exit "${KEPT_STATUS:-0}" ;;
    SQL=*probe_day_catch_ups*) printf '%s\\n' "${CATCHUP_ANSWER:-none}"; exit 0 ;;
    --too-old) if [ -n "${TOO_OLD_ANSWER:-}" ]; then printf '%s\\n' "$TOO_OLD_ANSWER"; exit "${TOO_OLD_STATUS:-1}"; fi ;;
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
# curl ... URL: the URL asked, and the body sent with it (--data-binary @-), noted in $PINGS; the URL $CURL_REFUSE is
# refused as a monitor refuses a check deleted or paused there (404: curl -f's exit 22)
url= body=
for arg in "$@"; do url=$arg; case "$arg" in @-) body=$(cat) ;; esac; done
printf '%s\\n' "$url" >> "$PINGS"
[ -z "$body" ] || printf '%s\\n' "$body" | sed 's/^/  | /' >> "$PINGS"
if [ -n "${CURL_REFUSE:-}" ] && [ "$url" = "$CURL_REFUSE" ]; then
  echo 'curl: (22) The requested URL returned error: 404' >&2; exit 22
fi
"""
WAITING = ('ok    kept waiting: WARNING 3 messages kept from a discarded broker session wait to be written (their only '
           'copy): do not stop or restart the ingest until this is 0')
NONE_WAITING = 'ok    kept waiting: no kept message waiting to be written'
MAIN, MAIN_FAIL = 'https://hc-ping.com/main', 'https://hc-ping.com/main/fail'
KEPT, KEPT_FAIL = 'https://hc-ping.com/kept', 'https://hc-ping.com/kept/fail'
TOO, TOO_FAIL = 'https://hc-ping.com/too-old', 'https://hc-ping.com/too-old/fail'
LOSS = '12 0 10 2026-11-30T09:15Z 5'                                  # 2 lost, not acknowledged
REFUSED = 'curl: (22) The requested URL returned error: 404'
TOO_OLD_FOUND = ('FAIL  dev-7 on farm/dev-7: 3 different message(s) refused as too old received in the last 60 min (each '
                 'kept whole as a dead letter, the newest 2026-12-01 10:00 UTC): their readings are not stored')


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
                    'HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK': '', 'HEARTBEAT_TOO_OLD_URL': '', 'HEARTBEAT_TOO_OLD_FAIL_URL': '',
                    'HEARTBEAT_TOO_OLD_MINUTES': '', 'TOO_OLD_ANSWER': '', 'CURL_REFUSE': '',
                    'PATH': f'{self.dir / "bin"}:{os.environ["PATH"]}', 'KEPT_ANSWER': '0 0 0 never 5'}

    def run_heartbeat(self, **env):
        return subprocess.run(['sh', str(HEARTBEAT)], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=120)

    def kept_lines(self, answer, **env):
        done = self.run_heartbeat(KEPT_ANSWER=answer, **env)
        return [line for line in done.stdout.splitlines() if line[6:].startswith(('kept loss:', 'kept waiting:'))]

    @staticmethod
    def named(name, done):
        """The lines of the check NAME (the words before the first ":")."""
        return [line for line in done.stdout.splitlines() if line[6:].split(':')[0] == name]

    def bodies(self):
        return [line[4:] for line in self.pings() if line.startswith('  | ')]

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

    def test_the_status_unknown_warning_ends_once_no_connection_reports(self):
        # REVIEW-followups-4 F4-6: a farm whose only connection is switched off leaves its status row behind, never
        # written again; an hour on, with none waiting at its last, nothing is held back by the warning (an upgrade may
        # stop the ingest). Messages that waited at its last are still said, and what to do when it never reports again.
        self.assertTrue(self.kept_lines('0 0 0 never 3600')[1].startswith(
            'ok    kept waiting: WARNING the ingest\'s status is 3600 s old (status unknown; 0 waited then)'))
        self.assertEqual(self.kept_lines('0 0 0 never 4000')[1],
                         'ok    kept waiting: no status from the ingest for 66 min, none waiting at its last: no '
                         'connection reports, nothing it kept waits')
        self.assertEqual(self.kept_lines('0 3 0 never 4000')[1],
                         'ok    kept waiting: WARNING the ingest has not reported for 66 min (3 waited then): they are '
                         'written only if it reports again (docs/ops/incident.md, the messages the ingest alone held)')
        for answer in ('0 0 0 never 4000', '0 3 0 never 4000'):
            said = ' '.join(line for line in self.kept_lines(answer) if 'do not stop or restart' not in line)
            self.assertNotIn('restart', said)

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

    def test_half_a_check_is_no_check_and_fails_the_main_check_by_name(self):
        # REVIEW-followups-4 F4-1 (a): one address alone would look like a correct setup while a loss quietly went back
        # to holding the main check down; it fails loudly instead, and the loss is said on the main check meanwhile
        for env, line in (
                ({'HEARTBEAT_KEPT_LOSS_URL': KEPT}, 'FAIL  kept loss check: HEARTBEAT_KEPT_LOSS_URL is set but '
                 'HEARTBEAT_KEPT_LOSS_FAIL_URL is not: set both, or neither (meanwhile a loss not acknowledged is said on '
                 'the main check, and holds it down)'),
                ({'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}, 'FAIL  kept loss check: HEARTBEAT_KEPT_LOSS_FAIL_URL is set '
                 'but HEARTBEAT_KEPT_LOSS_URL is not: set both, or neither (meanwhile a loss not acknowledged is said on '
                 'the main check, and holds it down)')):
            with self.subTest(env=env):
                (self.dir / 'pings').unlink(missing_ok=True)
                done = self.run_heartbeat(KEPT_ANSWER=LOSS, **env)
                self.assertEqual(self.named('kept loss check', done), [line])
                self.assertIn('FAIL  kept loss: 2 messages kept', done.stdout)
                self.assertIn('kept loss check', done.stdout.splitlines()[-1])
                self.assertEqual(self.urls(), [MAIN_FAIL])

    def test_an_address_of_the_main_check_is_no_check_of_its_own(self):
        # F4-1 (b): a kept address pasted from the main check pings it up and down in one run (F3-1's race); the same
        # check is told by its address without the query, `/fail` or an exit code (healthchecks.io, Uptime Kuma)
        kuma = 'https://kuma.example/api/push/Tk3n9?status=up&msg=OK'
        for env, said in (
                ({'HEARTBEAT_KEPT_LOSS_URL': MAIN, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL},
                 'HEARTBEAT_KEPT_LOSS_URL names the same check as HEARTBEAT_URL'),
                ({'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': MAIN_FAIL},
                 'HEARTBEAT_KEPT_LOSS_FAIL_URL names the same check as HEARTBEAT_URL'),
                ({'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': f'{MAIN}/1'},
                 'HEARTBEAT_KEPT_LOSS_FAIL_URL names the same check as HEARTBEAT_URL'),
                ({'HEARTBEAT_URL': kuma, 'HEARTBEAT_FAIL_URL': kuma.replace('up&msg=OK', 'down&msg=failing'),
                  'HEARTBEAT_KEPT_LOSS_URL': KEPT,
                  'HEARTBEAT_KEPT_LOSS_FAIL_URL': 'https://kuma.example/api/push/Tk3n9?status=down&msg=kept'},
                 'HEARTBEAT_KEPT_LOSS_FAIL_URL names the same check as HEARTBEAT_URL')):
            with self.subTest(env=env):
                (self.dir / 'pings').unlink(missing_ok=True)
                done = self.run_heartbeat(KEPT_ANSWER=LOSS, **env)
                self.assertEqual(self.named('kept loss check', done), [
                    f'FAIL  kept loss check: {said}: it needs a check of its own (meanwhile a loss not acknowledged is '
                    'said on the main check, and holds it down)'])
                self.assertIn('FAIL  kept loss: 2 messages kept', done.stdout)          # on the main check, the safe side
                self.assertEqual(len(self.urls()), 1)                                    # the main check's ping alone

    def test_no_check_is_said_and_fails_once_required_at_go_live(self):
        done = self.run_heartbeat()
        self.assertEqual(self.named('kept loss check', done), [
            'ok    kept loss check: none yet (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL unset: a loss not '
            'acknowledged is said on the main check, and holds it down; from go-live '
            'HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1 fails here)'])
        done = self.run_heartbeat(HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK='1')
        self.assertEqual(self.named('kept loss check', done), [
            'FAIL  kept loss check: none (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL unset): a loss not '
            'acknowledged is said on the main check, and holds it down'])
        done = self.run_heartbeat(HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK='1', HEARTBEAT_KEPT_LOSS_URL=KEPT,
                                  HEARTBEAT_KEPT_LOSS_FAIL_URL=KEPT_FAIL)
        self.assertEqual(self.named('kept loss check', done), [
            'ok    kept loss check: set (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL, a check of its own)'])

    def test_a_ping_its_monitor_refuses_fails_the_main_check_before_its_ping(self):
        # REVIEW-followups-4 F4-2: a kept check deleted or paused at the monitor (404) would make every later loss silent
        # while the main check stays green: the refusal is a failure of the main check, in the body of its ping
        env = {'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}
        for answer, refused in (('0 0 0 never 5', KEPT), (LOSS, KEPT_FAIL)):
            with self.subTest(refused=refused):
                (self.dir / 'pings').unlink(missing_ok=True)
                done = self.run_heartbeat(KEPT_ANSWER=answer, CURL_REFUSE=refused, **env)
                line = f'FAIL  kept loss check: its monitor did not take the ping ({REFUSED})'
                self.assertEqual(self.named('kept loss check', done)[-1], line)
                self.assertEqual(self.urls(), [refused, MAIN_FAIL])                  # its ping first, then the main one
                self.assertIn(line, self.bodies())
                self.assertIn('kept loss check', done.stdout.splitlines()[-1])

    def test_counts_that_cannot_be_read_fail_the_main_check_and_leave_the_loss_check_unpinged(self):
        env = {'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}
        done = self.run_heartbeat(KEPT_ANSWER='psql: error', KEPT_STATUS='2', **env)
        self.assertIn('FAIL  kept loss: its counts could not be read', done.stdout)
        self.assertEqual(self.urls(), [MAIN_FAIL])          # its own check goes late: its monitor says no ping came


class TooOldCheckTests(HeartbeatCase):
    """REVIEW-followups-4 F4-3: readings refused as too old (a device whose clock went back) fail until a technician
    visits, so they too may have a check of their own (HEARTBEAT_TOO_OLD_URL and HEARTBEAT_TOO_OLD_FAIL_URL), set up and
    pinged as the kept loss's is; without it they fail the main check, as before."""

    def setUp(self):
        super().setUp()
        self.env.update(HEARTBEAT_URL=MAIN, HEARTBEAT_FAIL_URL=MAIN_FAIL, TOO_OLD_ANSWER=TOO_OLD_FOUND)
        self.own = {'HEARTBEAT_TOO_OLD_URL': TOO, 'HEARTBEAT_TOO_OLD_FAIL_URL': TOO_FAIL}

    def test_without_its_own_check_readings_refused_fail_the_main_check(self):
        done = self.run_heartbeat()
        self.assertEqual(self.named('too old', done), [f'FAIL  too old: readings refused: {TOO_OLD_FOUND[6:]}'])
        self.assertEqual(self.named('too old check', done), [
            'ok    too old check: none (HEARTBEAT_TOO_OLD_URL and HEARTBEAT_TOO_OLD_FAIL_URL unset: readings refused as '
            'too old are said on the main check, and hold it down until the device is fixed)'])
        self.assertEqual(self.urls(), [MAIN_FAIL])

    def test_with_its_own_check_they_are_said_there_and_never_fail_the_main_check(self):
        done = self.run_heartbeat(**self.own)
        self.assertEqual(self.named('too old', done), [
            f'ok    too old: WARNING readings refused: {TOO_OLD_FOUND[6:]} (its own check fails)'])
        self.assertEqual(self.urls(), [TOO_FAIL, MAIN_FAIL])          # the main fails here for this container's own
        self.assertEqual(self.bodies()[0], f'FAIL  too old: readings refused: {TOO_OLD_FOUND[6:]}')
        (self.dir / 'pings').unlink()
        self.run_heartbeat(TOO_OLD_ANSWER='ok    no message refused as too old in the last 60 min', TOO_OLD_STATUS='0',
                           **self.own)
        self.assertEqual(self.urls(), [TOO, MAIN_FAIL])

    def test_a_question_not_answered_fails_the_main_check_and_leaves_its_check_unpinged(self):
        done = self.run_heartbeat(TOO_OLD_ANSWER='django.db.utils.OperationalError: the database is starting up',
                                  **self.own)
        self.assertEqual(self.named('too old', done), [
            'FAIL  too old: could not be asked (django.db.utils.OperationalError: the database is starting up)'])
        self.assertEqual(self.urls(), [MAIN_FAIL])

    def test_its_setup_is_checked_as_the_kept_loss_check_is(self):
        kept = {'HEARTBEAT_KEPT_LOSS_URL': KEPT, 'HEARTBEAT_KEPT_LOSS_FAIL_URL': KEPT_FAIL}
        for env, said in (
                ({'HEARTBEAT_TOO_OLD_URL': TOO}, 'HEARTBEAT_TOO_OLD_URL is set but HEARTBEAT_TOO_OLD_FAIL_URL is not: '
                 'set both, or neither'),
                ({**self.own, 'HEARTBEAT_TOO_OLD_FAIL_URL': MAIN_FAIL},
                 'HEARTBEAT_TOO_OLD_FAIL_URL names the same check as HEARTBEAT_URL: it needs a check of its own'),
                ({**kept, 'HEARTBEAT_TOO_OLD_URL': TOO, 'HEARTBEAT_TOO_OLD_FAIL_URL': KEPT_FAIL},
                 'HEARTBEAT_TOO_OLD_FAIL_URL names the same check as HEARTBEAT_KEPT_LOSS_URL: it needs a check of its '
                 'own')):
            with self.subTest(env=env):
                (self.dir / 'pings').unlink(missing_ok=True)
                done = self.run_heartbeat(**env)
                self.assertEqual(self.named('too old check', done), [
                    f'FAIL  too old check: {said} (meanwhile readings refused as too old are said on the main check, '
                    'and hold it down until the device is fixed)'])
                self.assertEqual(self.named('too old', done), [f'FAIL  too old: readings refused: {TOO_OLD_FOUND[6:]}'])
                self.assertNotIn(TOO, self.urls())
                self.assertNotIn(TOO_FAIL, self.urls())
        (self.dir / 'pings').unlink(missing_ok=True)
        done = self.run_heartbeat(CURL_REFUSE=TOO_FAIL, **self.own)
        self.assertEqual(self.named('too old check', done)[-1],
                         f'FAIL  too old check: its monitor did not take the ping ({REFUSED})')

    def test_turned_off_its_check_is_said_unpinged(self):
        done = self.run_heartbeat(HEARTBEAT_TOO_OLD_MINUTES='0', **self.own)
        self.assertEqual(self.named('too old', done), [])
        self.assertEqual(self.named('too old check', done), [
            'FAIL  too old check: set, but HEARTBEAT_TOO_OLD_MINUTES=0 turns the question off: its monitor gets no '
            'ping'])
        self.assertEqual(self.urls(), [MAIN_FAIL])


class TimeLimitTests(SimpleTestCase):
    """REVIEW-followups-4 F4-5: every call the heartbeat makes into the stack has the time limit of `call`, so one that
    hangs is that check's failure, said by name, never a run cut off before both pings."""

    def test_every_call_into_the_stack_goes_through_call(self):
        bare = [line for line in HEARTBEAT.read_text(encoding='utf-8').splitlines()
                if '$COMPOSE ' in line and not line.lstrip().startswith('#') and 'call $COMPOSE ' not in line]
        self.assertEqual(bare, [])


class CheckNameTests(HeartbeatCase):
    """REVIEW-followups-3 F3-2: every check has a name of its own (the words before the first ":" of its line), and the
    last line names every failing check, so one held failure is told apart from the next."""

    def test_with_every_check_failing_no_two_lines_share_a_name(self):
        done = self.run_heartbeat(ALL_BAD='1', KEPT_ANSWER='psql: error', KEPT_STATUS='2',
                                  CATCHUP_ANSWER='2026-11-30 05:00 UTC late', HEARTBEAT_REQUIRE_DEADMAN='1',
                                  HEARTBEAT_KEPT_LOSS_URL=KEPT, HEARTBEAT_TOO_OLD_URL=TOO)
        names = [line[6:].split(':')[0] for line in done.stdout.splitlines() if line.startswith('FAIL  ')]
        self.assertEqual(len(names), len(set(names)), names)
        for name in ('service db', 'service web', 'release', 'jobs loop', 'jobs generate_tasks', 'jobs close_probe_days',
                     'alarms worker', 'alarms dead man', 'docker', 'disk', 'backup', 'timescaledb', 'probe days',
                     'sensors silence', 'kept loss check', 'kept loss', 'sensors storage', 'too old check', 'too old'):
            with self.subTest(name=name):
                self.assertIn(name, names)
        last = done.stdout.splitlines()[-1]
        self.assertTrue(last.startswith('heartbeat: failing: '), last)
        self.assertEqual(last.removeprefix('heartbeat: failing: ').split(', '), sorted(set(names)))
