"""The alarm worker (manage.py run_alarm_worker; the compose service `alarms`): the one process that keeps the alarms
checked, a pass of alarms/engine.py at a time, for as long as it runs.

- **One active worker.** It holds a session-level advisory lock (`LOCK`); a second worker started beside it waits as a
  hot standby and takes over within a tick of the first one's session ending (stopped, killed, its connection lost).
  The database ends a dead client's session by TCP keepalives the worker sets on its own session (`_session`), so a
  worker cut off from the network does not keep the lock for the kernel's two hours.
- **When it passes.** At once when it starts; within a tick of anything an alarm reads changing (alarms/changes.py: a
  value the ingest committed, a record written through the platform), so a value's alarm is open within the tick plus
  two passes of its commit (the owner's 10 s); and at least every `sweep` seconds, for what time alone moves (a value
  going stale, the delays, escalation).
- **The outbox on a thread of its own.** A pass only queues the notifications; the sender thread goes through the outbox
  every tick (alarms/outbox.py: due ones handed to their transport, failed ones tried again, at least once, never
  lost), on its own database connection, so a transport that is slow or down never delays a pass. Only the worker that
  holds the lock sends. A round that fails (not a transport's refusal: the outbox itself unreadable) is the step
  'send' of the next pass's supervision: a critical alarm of the alarm system until a round passes again.
- **The queues' check on a thread of its own.** The alarms' two queues (alarm_open, alarm_unmirrored_events) are
  checked against what they stand for and repaired (services.repair_queues), never in a pass and never under its lock:
  at once when the worker takes the lead, then every `QUEUE_CHECK_EVERY`, each statement cut off after
  `QUEUE_CHECK_TIMEOUT`, one check at a time across workers (services.QUEUES_LOCK). Its connection is its own, asked
  before each check whether it still works and opened again when it does not. A check that fails, the opening of its
  connection included, is logged, is the step 'queues' of the next pass's supervision (a critical alarm), and is tried
  again after `QUEUE_CHECK_RETRY` from its end, doubled for each failure in a row up to the hour, and no check ended
  for the hour plus `QUEUE_CHECK_STALL` (a hung check) is said as failed too; until the first check
  under a lead the pass cannot say the queues hold, so their alarm is neither raised nor cleared. A repair is said by
  the next pass from its own row (alarms.AlarmQueueRepair), whatever became of the worker after it. The outbox's
  thread and this one share their loop (`_beside`).
- **The gap said.** A worker that takes the lock after a stretch longer than `stale_after` with no pass (it was
  stopped, killed, or the database was away) has its first pass raise a critical alarm of the alarm system naming the
  stretch (alarms/sources.py supervise), so the people are told afterwards what nobody checked; while it lasts the
  pages say it (alarms/watch.py).
- **The dead man off the server** (go-live): with `deadman_url` set, after each pass with no failed step, at most every
  `deadman_every` seconds, the worker asks that address on a thread of its own (`deadman_timeout`); a service on
  another network calls the on-call phone when the asks stop (the server, its power or network, the database or the
  worker gone; the ingest silent, or not connected to its broker: `_ingest_works`). Off by default: the address is the deployment's.
- **Its own row** (alarms.AlarmWorkerStatus, `alarm_worker_status`): running or stopped, when it last finished a pass and
  a pass with no failed step, how long the pass took, what failed, after how long without a pass the alarms count as
  unchecked (`stale_after`), and the outbox: how many notifications wait and since when. The pages and the health check
  read it (alarms/watch.py), on the database's clock.
- **What stops it, and what it survives.** The database unreachable: the connection is closed and tried again after
  the tick, doubled each time up to `backoff_max`; unreachable for `db_down_exit` seconds: the process exits with 1 and
  Docker starts it again (`restart: unless-stopped`). A pass that fails whole (a step's failure is the engine's: logged,
  alarmed, the other steps go on): logged and counted; `max_failures` in a row: exit 1. A pass still running after
  `hang_exit` seconds (a hang the statement timeout did not end): the watchdog thread ends the process with 1. SIGTERM
  or SIGINT: the pass under way finishes, the row says stopped, the lock is let go, exit 0. The intervals are counted on
  the monotonic clock, so a server clock that jumps neither stops nor hurries the passes.
The timings are the deployment's (settings.ALARM_WORKER), refused at start when they make no sense (`Timing`)."""
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import InterfaceError, OperationalError, connection
from django.db.models import F
from django.db.models.functions import Now
from django.utils import timezone

from core import elapsed

from . import changes as changes_, engine, outbox, rules, services, watch
from .models import AlarmWorkerStatus, Severity, WorkerState

logger = logging.getLogger(__name__)
LOCK = 4_261_607_202          # the worker's session-level advisory lock (one active worker); engine.LOCK is the steps'
DEFAULT_NAME = 'alarms'
MS = 1000                     # milliseconds in a second: the database's settings are in ms
# The worker's check of the alarms' two queues against what they stand for, and their repair (alarms/services.py
# repair_queues), on a thread of its own, never in a pass (review 4, M1): it reads the whole history, twice at most per
# table it compares. Once an hour, and at once when the worker takes the lead: an hour bounds how long an alarm a
# superuser's write kept out of a queue goes untold. Each of its statements is cut off after QUEUE_CHECK_TIMEOUT, so a
# history too long for it fails the check, which the pass says (the critical alarm of the step 'queues'), never hangs
# the worker; a failed check is tried again after QUEUE_CHECK_RETRY, doubled after each failure in a row, up to the hour.
QUEUE_CHECK_EVERY = 3600       # seconds
QUEUE_CHECK_TIMEOUT = 60       # seconds a statement of the check may take
QUEUE_CHECK_RETRY = 60         # seconds before a failed check is tried again (the first time)
# How long past QUEUE_CHECK_EVERY no check may end before the pass says the step 'queues' failed (review 6, N1): a check
# that never ends (its thread hung, its lock held by a session with no timeout) is loud; the margin holds a slow
# check's statements (QUEUE_CHECK_TIMEOUT each) and a back-off's last wait.
QUEUE_CHECK_STALL = 900        # seconds
QUEUE_CHECK_BUSY_SAID = 3      # looks in a row finding another check under way before it is said as a warning
# The TCP keepalives of the worker's session, as shares of its stale_after: the first probe after a third of it idle, then
# one every ninth, three of them; so the database ends a dead worker's session, and lets its lock go to a standby,
# within two thirds of stale_after: before the pages call the alarms unchecked.
KEEPALIVE = {'idle': 3, 'interval': 9, 'count': 3}
DATABASE_DOWN = (OperationalError, InterfaceError)


def _fit(field, text):
    return str(text)[:AlarmWorkerStatus._meta.get_field(field).max_length]


@dataclass(frozen=True)
class Timing:
    """settings.ALARM_WORKER, checked: a worker never starts on nonsense (a sweep shorter than the tick, a staleness the
    passes cannot keep up with)."""

    tick: float
    sweep: float
    stale_after: int
    db_down_exit: float
    backoff_max: float
    max_failures: int
    hang_exit: float
    statement_timeout: float
    lock_timeout: float
    send_timeout: float
    send_round: float = 0
    deadman_url: str = ''
    deadman_every: float = 0
    deadman_timeout: float = 0

    def __post_init__(self):
        problems = []
        if not self.tick > 0:
            problems.append('tick must be above 0')
        if not self.sweep >= self.tick:
            problems.append('sweep must be at least the tick')
        if not self.stale_after > self.sweep:
            problems.append('stale_after must be longer than the sweep')
        if not self.backoff_max >= self.tick:
            problems.append('backoff_max must be at least the tick')
        if not self.db_down_exit > 0 or not self.max_failures >= 1:
            problems.append('db_down_exit must be above 0 and max_failures at least 1')
        if not self.hang_exit > self.statement_timeout > 0 or not self.lock_timeout > 0:
            problems.append('hang_exit must be longer than statement_timeout, both and lock_timeout above 0')
        if not self.send_timeout > 0 or self.send_round < 0:
            problems.append('send_timeout must be above 0, send_round not below 0')
        if self.deadman_url and not (self.deadman_url.startswith('https://') and self.deadman_every > 0
                                     and self.deadman_timeout > 0):
            problems.append('deadman_url must be https, deadman_every and deadman_timeout above 0')
        if problems:
            raise ImproperlyConfigured(f'settings.ALARM_WORKER: {"; ".join(problems)}.')

    @classmethod
    def from_settings(cls, **overrides):
        return cls(**{**settings.ALARM_WORKER, **overrides})


def _reset():
    """Closes the default connection after a database error: the next statement opens a new one."""
    try:
        connection.close()
    except Exception:
        logger.warning('Closing the alarm worker\'s broken connection failed; a new one is opened all the same.',
                       exc_info=True)
        connection.connection = None


def _ping(url, timeout):
    """The dead man's ask: a GET; a failure is logged, never raised (the service notices the silence)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as answer:  # an https address from the settings
            answer.read(1)
    except Exception as error:
        logger.warning('The alarm worker could not reach its dead man (%s).', type(error).__name__)


class Worker:
    """One alarm worker: `run()` until `stop` is set (0) or until it must be started again (1). The pass, the look, the
    outbox's round, the clock, the reset of a broken connection and the process's end are given in for the tests; by
    default the engine's pass, alarms.changes.token, alarms.outbox.send_due, the monotonic clock, connection.close and
    os._exit. `send=False`: no sender thread; `check=False`: no queues' thread (the check of the alarms' queues,
    services.repair_queues by default)."""

    def __init__(self, name=DEFAULT_NAME, timing=None, *, run_pass=None, changes=None, send=None, check=None,
                 clock=time.monotonic, stop=None, reset=_reset, exit_now=os._exit, ping=None):
        self.name = name
        self.timing = timing or Timing.from_settings()
        self.run_pass = run_pass or engine.run_once
        self.changes = changes or changes_.token
        self.send = ((lambda stop: outbox.send_due(timeout=self.timing.send_timeout, stop=stop,
                                                   round_seconds=self.timing.send_round or None))
                     if send is None else send)
        self.check = (lambda: services.repair_queues(QUEUE_CHECK_TIMEOUT)) if check is None else check
        self.clock = clock
        self.stop = stop or threading.Event()
        self.reset = reset
        self.exit_now = exit_now
        self.leading = False
        self._standby_said = False
        self._pass_started = None
        self._looped_at = None                 # when the loop last came round (the watchdog's)
        self._pid = None                       # the database backend that holds the lock
        self._done = threading.Event()         # the watchdog's and the sender's: set when the loop ends
        self._send_failing = False             # the sender's last round failed: the pass supervises it as 'send'
        self._unchecked = None                 # (from, to) of the stretch with no pass before this worker took over
        # The queues' thread's last check (the pass supervises it as 'queues'): None, none yet under this lead (the pass
        # could not look); False, it passed; True, it failed.
        self._queues_failed = None
        self._check_failures = 0               # its checks that failed in a row (the back-off)
        self._check_busy = 0                   # its looks in a row that found another check under way
        self._checked_at = None                # when its last check ended (the monotonic clock), passed or failed
        self._led_at = None                    # when this worker last took the lead (the monotonic clock)
        self._stall_said = False               # a check that never ends was logged
        self._check_next = None                # when its next check is due (the monotonic clock); None: at once
        self._led = 0                          # how many times this worker took the lead (the queues' thread reads it)
        self._check_led = None                 # the lead the queues' thread last checked under
        self.ping = ping or _ping
        self._pinged = None                    # when the dead man was last asked (the monotonic clock)
        self._cut = {}                         # {connection id: since when it is found not connected (that clock)}
        self.spawn = lambda target, args: threading.Thread(target=target, args=args, daemon=True,
                                                           name=f'alarm-worker-dead-man-{name}').start()

    # ---- the loop -------------------------------------------------------------------------------------------------------
    def run(self):
        threads = [threading.Thread(target=self._watch, name=f'alarm-worker-watchdog-{self.name}', daemon=True)]
        if self.send:
            threads.append(threading.Thread(target=self._sender, name=f'alarm-worker-sender-{self.name}', daemon=True))
        if self.check:
            threads.append(threading.Thread(target=self._checker, name=f'alarm-worker-queues-{self.name}', daemon=True))
        for thread in threads:
            thread.start()
        try:
            return self._loop()
        finally:
            self._done.set()                   # the sender ends its round at the next group
            for thread in threads:
                thread.join(self.timing.send_timeout + self.timing.tick)
                if thread.is_alive():
                    logger.error('The alarm worker %r leaves its thread %s behind as it stops.', self.name, thread.name)
            self._finish()

    def _loop(self):
        last_pass, seen, down_since, tries, failures = None, None, None, 0, 0
        while not self.stop.is_set():
            self._looped_at = self.clock()
            try:
                if self.leading and not self._holds():
                    logger.warning('The alarm worker %r is on a new database session: it takes the lock again.',
                                   self.name)
                    self.leading = False
                if not self._lead():
                    self.stop.wait(self.timing.tick)
                    continue
                token = self.changes()                # read before the pass it stands for (alarms/changes.py)
                if last_pass is None or token != seen or self.clock() - last_pass >= self.timing.sweep:
                    last_pass, seen = self.clock(), token
                    self._pass()
                    failures = 0
                else:
                    self._status(heartbeat_at=Now())
                down_since, tries = None, 0
            except DATABASE_DOWN as error:
                self._lost(error)
                now = self.clock()
                down_since = now if down_since is None else down_since
                if now - down_since >= self.timing.db_down_exit:
                    logger.critical('The alarm worker %r has not reached the database for %.0f s; it exits to be started '
                                    'again.', self.name, now - down_since)
                    return 1
                self.stop.wait(min(self.timing.backoff_max, self.timing.tick * 2 ** tries))
                tries += 1
                continue
            except Exception as error:
                failures += 1
                logger.exception('An alarm pass of the worker %r failed whole (%d in a row).', self.name, failures)
                self._failed(error)
                if failures >= self.timing.max_failures:
                    logger.critical('The alarm worker %r failed %d passes in a row; it exits to be started again.',
                                    self.name, failures)
                    return 1
            self.stop.wait(self.timing.tick)
        return 0

    def _pass(self):
        self._pass_started = self.clock()
        try:
            outside = {'send': self._send_failing} if self.send else {}
            if self.check:
                outside['queues'] = self.queues_said()        # the queues' thread, supervised as the sender is
            extra = {'outside': outside} if outside else {}
            if self._unchecked is not None:
                extra['unchecked'] = self._unchecked
            summary = self.run_pass(**extra)
            if 'supervision' not in summary.failed_steps:
                self._unchecked = None             # said: the supervision step that raises it passed
        finally:
            took = self.clock() - self._pass_started
            self._pass_started = None
        fields = {'heartbeat_at': Now(), 'last_pass_at': Now(), 'last_pass_ms': round(took * MS),
                  'failed_steps': _fit('failed_steps', ', '.join(summary.failed_steps)), 'consecutive_failures': 0}
        if not summary.failed_steps:
            fields['last_ok_pass_at'] = Now()
        self._status(**fields)
        if summary.opened or summary.cleared or summary.failed_steps:
            logger.info('Alarm pass: %s', summary)
        if not summary.failed_steps:
            self._dead_man()
        return summary

    def _ingest_works(self):
        """Whether the ingest works, where there is one (sensors.read.ingest_state). A connection that is not connected
        to its broker (XCK-4) counts as one whose heartbeat is missing does: once it has been so for as long as a
        heartbeat may be missing, and the critical alarms' "Raise after" on top, so a reconnect of seconds stops no ask.
        Since when is counted here, from the first pass that found it (the ingest writes no time); a worker that starts
        counts from its first look."""
        from sensors import read
        found, now = read.ingest_state(timezone.now()), self.clock()
        self._cut = {pk: self._cut.get(pk, now) for pk in found.cut}
        if found.reason in (read.NEVER, read.DOWN):
            return False
        if not self._cut:
            return True
        allowed = read.INGEST_DEAD_AFTER + rules.current().on_delay(Severity.CRITICAL)
        return now - min(self._cut.values()) <= allowed.total_seconds()

    def _dead_man(self):
        """Asks the off-server dead man's address, at most every `deadman_every` seconds, on a thread of its own."""
        timing = self.timing
        if not timing.deadman_url:
            return
        ingest_works = self._ingest_works()              # at each pass, not only when an ask is due: it counts the time
        if self._pinged is not None and self.clock() - self._pinged < timing.deadman_every:
            return
        # all it vouches for: the alarms checked and sent (alarms/watch.py), and the ingest
        if not (watch.state(self.name).checked and ingest_works):
            logger.warning('The alarm worker %r does not ask its dead man: something it vouches for does not hold.',
                           self.name)
            return
        self._pinged = self.clock()
        self.spawn(self.ping, (timing.deadman_url, timing.deadman_timeout))

    # ---- the lock, the session and the row -----------------------------------------------------------------------------
    def _lead(self):
        """Whether this worker is the active one: it holds the lock (taken now if free; its session set up and its row
        written as running), or another worker does and this one stands by."""
        if self.leading:
            return True
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s), pg_backend_pid()', [LOCK])
            got, pid = cursor.fetchone()
        if not got:
            if not self._standby_said:
                logger.info('Another alarm worker holds the lock; %r stands by.', self.name)
                self._standby_said = True
            return False
        self._session()
        before = watch.state(self.name)
        if before.age is not None and elapsed.since(before.row.last_pass_at, before.row.db_now) > timedelta(
                seconds=self.timing.stale_after):
            self._unchecked = (min(before.row.last_pass_at, before.row.db_now), before.row.db_now)
            logger.warning('The alarm worker %r takes over after %.0f s with no alarm pass.', self.name,
                           before.age.total_seconds())
        services.worker_running(
            self.name, host=_fit('host', socket.gethostname()), pid=os.getpid(), started_at=Now(), heartbeat_at=Now(),
            consecutive_failures=0, last_error='', stale_after_seconds=self.timing.stale_after)
        self.leading, self._standby_said, self._pid = True, False, pid
        self._led += 1                         # the queues' thread checks at once under a lead taken (again)
        self._led_at = self.clock()
        logger.info('The alarm worker %r checks the alarms (pid %d).', self.name, os.getpid())
        return True

    def _holds(self):
        """Whether the lock is still this worker's: the default connection is the session that took it (a connection
        opened again after an error inside a pass is a new session, without the lock or the session's settings)."""
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_backend_pid()')
            return cursor.fetchone()[0] == self._pid

    def _session(self):
        """The worker's own session: named, its statements and lock waits bounded, an idle transaction ended, and a dead
        peer found within about half a minute either way (TCP keepalives), so a lost worker's lock is let go."""
        timing = self.timing
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('application_name', 'alarm-worker', false), "
                           "set_config('statement_timeout', %s, false), set_config('lock_timeout', %s, false), "
                           "set_config('idle_in_transaction_session_timeout', %s, false), "
                           "set_config('tcp_keepalives_idle', %s, false), "
                           "set_config('tcp_keepalives_interval', %s, false), "
                           "set_config('tcp_keepalives_count', %s, false)",
                           [str(round(timing.statement_timeout * MS)), str(round(timing.lock_timeout * MS)),
                            str(round(timing.hang_exit * MS)), str(round(timing.stale_after / KEEPALIVE['idle'])),
                            str(max(1, round(timing.stale_after / KEEPALIVE['interval']))), str(KEEPALIVE['count'])])

    def _status(self, **fields):
        services.worker_status(self.name, **fields)

    def _failed(self, error):
        try:
            self._status(heartbeat_at=Now(), consecutive_failures=F('consecutive_failures') + 1,
                         last_error=_fit('last_error', watch.error_said(f'{type(error).__name__}: {error}')))
        except Exception:
            logger.warning('The alarm worker %r could not write its failure on its row.', self.name, exc_info=True)

    def _lost(self, error):
        logger.error('The alarm worker %r lost the database (%s: %s); it tries again.', self.name,
                     type(error).__name__, _fit('last_error', error))
        self.leading = False                 # the session and its lock are gone with the connection
        self.reset()

    def _finish(self):
        """Stopped: the row says so and the lock is let go (best effort: a database that is gone has let it go)."""
        if not self.leading:
            return
        try:
            self._status(state=WorkerState.STOPPED, heartbeat_at=Now())
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [LOCK])
        except Exception:
            logger.warning('The alarm worker %r could not say it stopped.', self.name, exc_info=True)
        self.leading = False
        logger.info('The alarm worker %r stopped.', self.name)

    # ---- the threads beside the passes --------------------------------------------------------------------------------
    def _beside(self, round_):
        """The loop of a thread beside the passes (the outbox's, the queues'): `round_` (`sender_round`,
        `checker_round`) every tick while this worker holds the lead, on the thread's own connection, never under the
        pass's lock, so neither delays a pass. The thread's own connection is closed when the thread ends, whatever
        `reset` the worker was given (a test's keeps the main thread's connection, which is not this one: CI run
        46264088609 found a thread's session left open after its test); within the loop a connection is closed to be
        opened again through `reset`."""
        try:
            while not self._done.wait(self.timing.tick):
                if self.leading:
                    round_()
        finally:
            connection.close()

    def beside_round(self, work, failed, said):
        """One round of a thread beside the passes: `work()`'s result, or None when anything of it raised, the opening
        of its connection included (review 5, M1: a thread that cannot reach the database is a failure, never a
        silence): logged ("the alarm worker ... `said`"), the connection closed to be opened again, and `failed(error)`
        told, which is what the next pass says of that thread and when it tries again."""
        try:
            return work()
        except Exception as error:
            logger.exception('The alarm worker %r %s; it tries again.', self.name, said)
            self.reset()
            failed(error)
            return None

    def _sender(self):
        """The outbox's thread: a round that fails is the step 'send' of the next pass's supervision."""
        self._beside(self.sender_round)

    def sender_round(self):
        """One round of the outbox's thread (`send_round`), as the thread runs it."""
        def work():
            if connection.connection is None:       # none yet, or closed after a failure: its session set again
                self._session()
            self.send_round()
            self._send_failing = False

        def failed(_error):
            self._send_failing = True
        return self.beside_round(work, failed, 'could not go through the outbox')

    def send_round(self):
        """One round through the outbox, its figures written on the worker's row."""
        delivery = self.send(self._done.is_set)
        self._status(last_send_at=Now(), outbox_waiting=max(0, delivery.backlog - delivery.sent),
                     outbox_oldest_at=delivery.oldest, undeliverable=delivery.undeliverable,
                     undeliverable_since=delivery.undeliverable_since)
        if delivery.sent or delivery.failed:
            logger.info('Outbox: %s', delivery)
        return delivery

    # ---- the queues' check ----------------------------------------------------------------------------------------------
    def _checker(self):
        """The queues' thread: a check that fails is the step 'queues' of the next pass's supervision, tried again after
        its back-off (`check_failed`)."""
        self._beside(self.checker_round)

    def checker_round(self):
        """One round of the queues' thread (`check_round`), as the thread runs it."""
        return self.beside_round(self.check_round, self.check_failed, 'could not check its queues')

    def check_round(self):
        """The check (services.repair_queues by default) when it is due: at once under a lead taken (again), unless it
        is backing off after failures (review 5, L4: a session that keeps dropping does not hurry it), then every
        QUEUE_CHECK_EVERY. Until this lead's first check is done the pass cannot say the queues hold (None: their alarm
        neither raised nor cleared, review 5, L2). Its connection is asked whether it still works before each check and
        opened again when it does not (review 5, M2: one idle for an hour, cut by a database restarted or an idle
        timeout, never fails a check as a false alarm; a database that cannot be reached still fails it). Returns
        whether it checked: False when not due, or when another check (another worker's, across a change of lead) is
        under way, then looked at again after QUEUE_CHECK_RETRY (a warning from the QUEUE_CHECK_BUSY_SAID-th time in a
        row on; the pass says a check that never ends, `queues_said`)."""
        now = self.clock()
        if self._check_led != self._led:
            self._check_led = self._led
            if not self._check_failures:
                self._queues_failed, self._check_next = None, now
        if self._check_next is not None and now < self._check_next:
            return False
        if connection.connection is None or not connection.is_usable():
            self.reset()                           # none yet, or cut while it idled: opened again, never a false alarm
            self._session()
        repaired = self.check()
        if repaired is None:
            self._check_busy += 1
            if self._check_busy >= QUEUE_CHECK_BUSY_SAID:
                logger.warning('The alarm worker %r found another check of its queues under way %d times in a row.',
                               self.name, self._check_busy)
            self._check_next = self.clock() + QUEUE_CHECK_RETRY
            return False
        self._check_busy, self._check_failures, self._queues_failed = 0, 0, False
        self._checked_at = self._check_next = self.clock()
        self._check_next += QUEUE_CHECK_EVERY
        if repaired:
            logger.critical('The alarm worker %r found its queues out of step and repaired %d row(s).', self.name,
                            repaired)
        return True

    def check_failed(self, _error):
        """A check that failed: said by the next pass ('queues'), tried again QUEUE_CHECK_RETRY after it ended, doubled
        for each failure in a row, never later than QUEUE_CHECK_EVERY (review 5, L3: counted from its end, so a check
        cut off by its timeout is not tried again at once)."""
        self._check_failures += 1
        self._queues_failed = True
        self._checked_at = self.clock()
        self._check_next = self._checked_at + min(QUEUE_CHECK_EVERY,
                                                  QUEUE_CHECK_RETRY * 2 ** (self._check_failures - 1))

    def queues_said(self):
        """What the pass is handed of the queues' thread: True (failed) when its last check failed, or when no check
        has ended for QUEUE_CHECK_EVERY + QUEUE_CHECK_STALL since the later of the last one's end and the lead's taking
        (review 6, N1: a check that never ends, a thread hung, the lock held by another, is loud, never a silence);
        None before this lead's first check; False when the last one passed."""
        since = max((moment for moment in (self._checked_at, self._led_at) if moment is not None), default=None)
        if since is not None and self.clock() - since > QUEUE_CHECK_EVERY + QUEUE_CHECK_STALL:
            if not self._stall_said:
                logger.error('The alarm worker %r has not finished a check of its queues for %.0f s.', self.name,
                             self.clock() - since)
                self._stall_said = True
            return True
        self._stall_said = False
        return self._queues_failed

    # ---- the watchdog ---------------------------------------------------------------------------------------------------
    def _watch(self):
        while not self._done.wait(self.timing.tick):
            self.check_hang()

    def check_hang(self):
        """Ends the process (1) when a pass has run, or the loop has not come round, for longer than `hang_exit`:
        whatever it waits for, Docker's restart is a surer way out. Returns whether it did. The log is flushed, never
        shut down (a handler's lock the hung thread holds would hang the exit too)."""
        started = self._pass_started if self._pass_started is not None else self._looped_at
        if started is None or self.clock() - started < self.timing.hang_exit:
            return False
        logger.critical('The alarm worker %r has not come round for %.0f s (a pass or a wait that hangs); the process '
                        'exits to be started again.', self.name, self.clock() - started)
        for stream in (sys.stderr, sys.stdout):
            try:
                stream.flush()
            except Exception:
                pass
        self.exit_now(1)
        return True
