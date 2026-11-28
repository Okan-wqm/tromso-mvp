"""The alarm worker repairs the alarms' two queues itself (review 3 follow-up; review 4): on a thread of its own, never in
a pass (worker.check_round, its default check services.repair_queues), at once when it takes the lead and then once
every worker.QUEUE_CHECK_EVERY, each statement bounded by worker.QUEUE_CHECK_TIMEOUT, a failure tried again after a
back-off. The check is the one of alarms.W001 and W002 (alarms.checks.queue_holds); a queue out of step, by what passed
the database's triggers by (a TRUNCATE, a disabled trigger), is repaired from what it stands for by a repair row's
trigger (alarms 0027, as the owner: the statements W001 and W002 print), and the next pass says it by the alarm system's
own critical alarm, to the holders of Oversee too; a check that fails (cut off, or a repair that did not repair) is said
by the critical alarm of the step 'queues'. A clean state writes nothing and raises nothing, and no pass waits for a
check."""
import os
import threading
import time
from datetime import timedelta
from importlib import import_module
from unittest import mock, skipUnless

from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from core.models import AuditLog
from sensors.models import AlarmEvent, AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import checks, engine, routing, services, worker
from ..health import OWN_HEALTH
from ..models import OPEN, Alarm, AlarmQueueRepair
from . import RECORDING, AlarmsCase, AlarmsWorld
from .test_worker import make, unlock_all

REPAIRED = routing.QUEUES_REPAIRED
HELD = 4_261_000_123            # an advisory lock the test holds to keep a check in the database (no other's key)


def rows(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


def immediately(*statements):
    """Statements that wait for the test's own pending key checks otherwise (TRUNCATE, ALTER TABLE)."""
    rows('SET CONSTRAINTS ALL IMMEDIATE')
    for statement in statements:
        rows(statement)


def _fail():
    raise RuntimeError('the check failed')


class RepairWorld(AlarmsWorld):
    def setUp(self):
        super().setUp()
        self.addCleanup(unlock_all)
        self.channel = make_channel(make_device(make_connection(), make_format(), self.bergen), 'flow_m3_h')
        self.rule = AlarmRule.objects.create(kind='low', severity='warning', channel=self.channel, threshold=10)

    def open(self, name):
        return services.open_alarm(source='system', farm_wide=True, parameter=name, severity='warning', at=self.now,
                                   summary=name, site=self.bergen)

    def worker(self, run_pass=None, check=None):
        """A worker that holds the lead, its check the real one unless given; its loop is the test's to drive."""
        made = make(1, run_pass=run_pass or engine.run_once, check=check)
        self.assertTrue(made._lead())
        return made

    def held(self):
        return [checks.queue_holds(queue) for queue in checks.QUEUES]

    def said(self):
        return Alarm.objects.filter(source='system', parameter=REPAIRED)

    def step_alarm(self):
        return Alarm.objects.filter(source='system', parameter='step_failed', summary__contains='"queues"')

    def open_alarm_ids(self):
        return {alarm_id for (alarm_id,) in rows('SELECT alarm_id FROM alarm_open')}


class QueueRepairTests(RepairWorld, AlarmsCase):
    def test_a_clean_state_is_checked_and_nothing_is_written_or_raised(self):
        self.open('fine')
        made = self.worker()
        self.assertTrue(made.check_round())
        made._pass()
        self.assertEqual((AlarmQueueRepair.objects.count(), self.said().count(), self.step_alarm().count()), (0, 0, 0))
        self.assertEqual(self.held(), [([], []), ([], [])])

    def test_a_truncated_queue_is_repaired_by_the_check_and_said_by_the_next_pass_to_oversee(self):
        made_alarms = [self.open(f'open{number}') for number in range(2)]
        immediately('TRUNCATE alarm_open')                            # what a superuser's TRUNCATE leaves
        self.assertEqual(self.held()[0], ([made_alarms[0].pk, made_alarms[1].pk], []))
        made = self.worker()
        made._pass()                                                  # a pass never checks: nothing repaired
        self.assertFalse(AlarmQueueRepair.objects.exists())
        self.assertTrue(made.check_round())
        self.assertEqual(self.held(), [([], []), ([], [])])
        self.assertLessEqual({made_alarms[0].pk, made_alarms[1].pk}, self.open_alarm_ids())
        repair = AlarmQueueRepair.objects.get()
        self.assertEqual((repair.rows_repaired, repair.found), (2, 'alarm_open: 2 missing'))
        self.assertTrue(AuditLog.objects.filter(entity_label='Alarm queues repaired',
                                                severity=AuditLog.Severity.CRITICAL).exists())
        self.assertFalse(self.said().exists())
        made._pass()                                                  # the next pass says it
        alarm = self.said().get()
        self.assertEqual((alarm.severity, alarm.unit_id, alarm.system_id), ('critical', None, None))   # farm-wide
        self.assertIn('2 row(s) repaired', alarm.summary)
        self.assertIn(REPAIRED, routing.TO_OVERSEERS)                 # to every holder of Oversee besides the rules
        self.assertIn(REPAIRED, OWN_HEALTH)                           # never snoozed
        self.assertEqual(made._repaired, 0)                           # said once

    def test_an_event_a_disabled_trigger_left_out_is_queued_then_mirrored(self):
        immediately('ALTER TABLE sensors_alarm_event DISABLE TRIGGER trg_sensors_alarm_event_unmirrored')
        event = AlarmEvent.objects.create(rule=self.rule, channel_no=self.channel.channel_no, opened_at=self.now,
                                          peak=4)
        immediately('ALTER TABLE sensors_alarm_event ENABLE TRIGGER trg_sensors_alarm_event_unmirrored')
        made = self.worker()
        made._pass()
        self.assertFalse(Alarm.objects.filter(sensor_event=event).exists())   # missed by the mirror: not queued
        self.assertTrue(made.check_round())
        self.assertEqual(AlarmQueueRepair.objects.get().found, 'alarm_unmirrored_events: 1 missing')
        made._pass()
        self.assertTrue(Alarm.objects.filter(sensor_event=event).exists())
        self.assertTrue(self.said().exists())

    def test_a_wrong_row_and_a_missing_one_in_the_two_queues_are_repaired_at_once(self):
        cleared = self.open('cleared')
        immediately('ALTER TABLE alarm_clearances DISABLE TRIGGER trg_alarm_clearances_open')
        services.clear(cleared, self.now, 'returned')
        immediately('ALTER TABLE alarm_clearances ENABLE TRIGGER trg_alarm_clearances_open')
        AlarmEvent.objects.create(rule=self.rule, channel_no=self.channel.channel_no, opened_at=self.now, peak=4)
        immediately('TRUNCATE alarm_unmirrored_events')
        self.assertEqual([[len(ids) for ids in held] for held in self.held()], [[0, 1], [1, 0]])
        self.assertEqual(services.repair_queues(self.now, worker.QUEUE_CHECK_TIMEOUT), 2)
        self.assertEqual(AlarmQueueRepair.objects.get().found, 'alarm_open: 1 wrong; alarm_unmirrored_events: 1 missing')
        self.assertEqual(self.held(), [([], []), ([], [])])

    def test_a_repair_that_does_not_repair_fails_rolls_back_is_said_and_is_tried_again(self):
        """Review 4, M2: the repair's trigger set aside; the check again after the repair finds the queue still out of
        step, so the check fails whole (no repair row, no log entry), the next pass raises the critical alarm of the
        step 'queues', and the check is tried again after its back-off, which repairs once the trigger is back."""
        kept = self.open('kept')
        immediately('ALTER TABLE alarm_queue_repairs DISABLE TRIGGER trg_alarm_queue_repairs_repair',
                    'TRUNCATE alarm_open')
        made = self.worker()
        with self.assertRaisesMessage(RuntimeError, 'still out of step after their repair: alarm_open'), \
                self.assertLogs('alarms.worker', level='ERROR'):
            made.check_round()
        self.assertFalse(AlarmQueueRepair.objects.exists())
        self.assertFalse(AuditLog.objects.filter(entity_label='Alarm queues repaired').exists())
        self.assertTrue(made._check_failing)
        summary = made._pass()
        self.assertIn('queues', summary.failed_steps)
        self.assertEqual(self.step_alarm().get().severity, 'critical')
        self.assertFalse(made.check_round())                          # not before its back-off
        immediately('ALTER TABLE alarm_queue_repairs ENABLE TRIGGER trg_alarm_queue_repairs_repair')
        made.clock.now += worker.QUEUE_CHECK_RETRY
        self.assertTrue(made.check_round())
        self.assertIn(kept.pk, self.open_alarm_ids())
        self.assertFalse(made._check_failing)
        self.assertNotIn('queues', made._pass().failed_steps)
        self.assertTrue(self.said().exists())

    def test_a_check_cut_off_by_its_timeout_is_said_never_silent(self):
        """Review 4, M1: each statement of the check is bounded (QUEUE_CHECK_TIMEOUT); one that runs over is cut off,
        the check fails, and the next pass raises the critical alarm of the step 'queues'."""
        slow = checks.Queue('alarm_open', '0025_open_alarms', 'alarms.W001',
                            lambda cursor: cursor.execute('SELECT pg_sleep(2)') or ([], []), ('', ''), ('', ''))
        made = self.worker()
        with mock.patch.object(checks, 'QUEUES', (slow,)), mock.patch.object(worker, 'QUEUE_CHECK_TIMEOUT', 0.05), \
                self.assertRaisesMessage(DatabaseError, 'statement timeout'), \
                self.assertLogs('alarms.worker', level='ERROR'):
            made.check_round()
        self.assertIn('queues', made._pass().failed_steps)
        self.assertEqual(self.step_alarm().get().severity, 'critical')

    def test_the_repair_runs_exactly_the_statements_w001_and_w002_print_and_only_for_a_row(self):
        body = import_module('alarms.migrations.0027_queue_repairs').REPAIR
        (source,) = rows("SELECT prosrc FROM pg_proc WHERE proname = 'alarm_queues_repair'")[0]
        for queue in checks.QUEUES:
            for _said, statement in (queue.missing, queue.stale):
                with self.subTest(statement=statement):
                    self.assertIn(statement, body)
                    self.assertIn(statement, source)
        self.assertEqual(len([line for line in body.splitlines() if line.strip()]), 4)
        self.assertEqual(rows("SELECT has_function_privilege('public', 'public.alarm_queues_repair()', 'EXECUTE')"),
                         [(False,)])
        # Review 4, L4: a ROW trigger, so an insert of no row repairs nothing.
        self.open('kept')
        immediately('TRUNCATE alarm_open')
        rows('INSERT INTO alarm_queue_repairs (repaired_at, rows_repaired, found) SELECT now(), 1, %s WHERE false',
             ['nothing'])
        self.assertEqual(self.open_alarm_ids(), set())

    def test_the_repairs_are_history(self):
        """Review 4, L3: a trigger refuses every change and delete, as on the alarms' other history."""
        self.open('kept')
        immediately('TRUNCATE alarm_open')
        services.repair_queues(self.now, worker.QUEUE_CHECK_TIMEOUT)
        for statement in ("UPDATE alarm_queue_repairs SET found = 'x'", 'DELETE FROM alarm_queue_repairs'):
            with self.subTest(statement=statement), self.assertRaisesMessage(DatabaseError, 'append-only'), \
                    transaction.atomic():
                rows(statement)


class ScheduleTests(RepairWorld, AlarmsCase):
    """The queues' thread's schedule and what the pass is handed (worker.check_round, worker._pass), on the worker's
    clock, which the test holds."""

    def test_at_once_under_the_lead_then_every_hour_and_after_a_failure_a_doubling_back_off(self):
        results = []
        check = mock.Mock(side_effect=lambda: results.pop(0)())
        made = self.worker(check=check)
        start = made.clock.now

        def at(seconds):
            made.clock.now = start + seconds
            try:
                return made.check_round()
            except RuntimeError:
                return 'failed'
        every, retry = worker.QUEUE_CHECK_EVERY, worker.QUEUE_CHECK_RETRY
        results += [lambda: 0]
        self.assertEqual(at(0), True)                                 # at once under the lead
        self.assertEqual([at(1), at(every - 1)], [False, False])
        results += [_fail, _fail, lambda: 0]
        with self.assertLogs('alarms.worker', level='ERROR'):
            self.assertEqual(at(every), 'failed')
            self.assertEqual(at(every + retry - 1), False)
            self.assertEqual(at(every + retry), 'failed')             # then twice the wait
            self.assertEqual(at(every + 3 * retry - 1), False)
        self.assertEqual(at(every + 3 * retry), True)
        self.assertEqual(check.call_count, 4)

    def test_a_lead_taken_again_checks_at_once(self):
        """Review 4, L5: after the worker lost its session and took the lock again, its first look checks."""
        check = mock.Mock(return_value=0)
        made = self.worker(check=check)
        self.assertTrue(made.check_round())
        self.assertFalse(made.check_round())
        made.leading = False                                          # a new session: the lock taken again
        self.assertTrue(made._lead())
        self.assertTrue(made.check_round())
        self.assertEqual(check.call_count, 2)

    def test_a_repair_is_kept_until_a_pass_whose_supervision_passed_said_it(self):
        """Review 4, L1: as the stretch with no pass (`_unchecked`)."""
        summaries = [engine.Summary(failed_steps=['supervision']), engine.Summary(), engine.Summary()]
        made = self.worker(run_pass=mock.Mock(side_effect=summaries), check=mock.Mock(return_value=3))
        made.check_round()
        for _pass in range(3):
            made._pass()
        calls = made.run_pass.call_args_list
        self.assertEqual([call.kwargs.get('repaired') for call in calls], [3, 3, None])
        self.assertEqual([call.kwargs['outside'] for call in calls], [{'queues': False}] * 3)

    def test_a_pass_without_the_queues_thread_never_judges_its_step(self):
        """Review 4, L2: `manage.py run_alarms` runs a pass without the worker's thread, so it says nothing of the step
        'queues' and never clears the worker's alarm of it."""
        engine.run_once(self.now, outside={'queues': True})
        self.assertTrue(self.step_alarm().filter(OPEN).exists())
        for hours in (1, 2, 3):
            engine.run_once(self.now + timedelta(hours=hours))        # far past the off-delay
        self.assertTrue(self.step_alarm().filter(OPEN).exists())


@override_settings(ALARM_TRANSPORTS=RECORDING)
class NotInThePassTests(RepairWorld, TransactionTestCase):
    """Review 4, M1: a check under way, on the queues' own thread and connection, never stands between a value and its
    alarm: a pass runs whole, its alarm raised, while the check is held in the database (on a lock the test holds)."""
    serialized_rollback = True

    def test_a_pass_runs_whole_while_a_check_is_under_way(self):
        began, ended = threading.Event(), threading.Event()

        def scan(cursor):
            cursor.execute("SELECT set_config('lock_timeout', '0', true)")
            began.set()
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [HELD])    # held until the test lets it go
            return [], []
        slow = checks.Queue('alarm_open', '0025_open_alarms', 'alarms.W001', scan, ('', ''), ('', ''))

        def check():
            try:
                return services.repair_queues(timezone.now(), worker.QUEUE_CHECK_TIMEOUT)
            finally:
                ended.set()
        made = self.worker(check=check)
        rows('SELECT pg_advisory_lock(%s)', [HELD])
        self.addCleanup(rows, 'SELECT pg_advisory_unlock_all()')
        with mock.patch.object(checks, 'QUEUES', (slow,)):
            thread = threading.Thread(target=made._checker, daemon=True)
            thread.start()
            self.assertTrue(began.wait(30))                             # (a ceiling, never a measure)
            self.sample(5.5)                                            # a critical pH
            summary = engine.run_once()
            self.assertFalse(summary.failed_steps)
            self.assertTrue(Alarm.objects.filter(severity='critical', source='water_limit').exists())
            self.assertFalse(ended.is_set())                            # the check is still in the database
            rows('SELECT pg_advisory_unlock(%s)', [HELD])
            self.assertTrue(ended.wait(30))
            made._done.set()
            thread.join(30)


@skipUnless(os.environ.get('ALARM_LOAD') == '1', 'the timed check of the queues runs when asked: ALARM_LOAD=1')
@override_settings(ALARM_TRANSPORTS=RECORDING)
class TimedTests(RepairWorld, TransactionTestCase):
    """Review 4, M1, measured (ALARM_LOAD=1; run on CI by a throwaway branch, its log kept in the notes): beside a
    history of 1,000,000 alarms, each cleared, and 1,000,000 sensor events, each mirrored by its alarm, cleared, the
    queues' check and a repair run on their thread while the worker's passes go on; no pass takes longer than the
    owner's 10 s, and the check's own time is printed."""
    serialized_rollback = True
    HISTORY = 1_000_000
    PROMISE = 10                # seconds: the owner's, from a value to its alarm

    def grow(self):
        rows("INSERT INTO sensors_alarm_event (rule_id, channel_no, opened_at, closed_at, peak) SELECT %s, %s, "
             "now() - interval '400 days' + n * interval '1 second', now() - interval '400 days' + n * interval "
             "'1 second' + interval '1 minute', 4 FROM generate_series(1, %s) n",
             [self.rule.pk, self.channel.channel_no, self.HISTORY])
        rows("INSERT INTO alarms (source, sensor_event_id, parameter, severity, opened_at, summary) SELECT "
             "'sensor_rule', e.id, '', 'warning', e.opened_at, 'old event' FROM sensors_alarm_event e")
        rows("INSERT INTO alarms (source, parameter, severity, opened_at, summary) SELECT 'system', 'old', 'warning', "
             "now() - interval '400 days', 'old ' || n FROM generate_series(1, %s) n", [self.HISTORY])
        rows("INSERT INTO alarm_clearances (alarm_id, cleared_at, cause) SELECT a.id, a.opened_at + interval '1 hour', "
             "'returned' FROM alarms a WHERE NOT EXISTS (SELECT 1 FROM alarm_clearances c WHERE c.alarm_id = a.id)")
        rows('VACUUM ANALYZE alarms, alarm_clearances, sensors_alarm_event, alarm_open, alarm_unmirrored_events')

    def test_the_passes_keep_the_promise_while_the_check_and_a_repair_run(self):
        self.grow()
        kept = self.open('kept')
        rows('TRUNCATE alarm_open')                                     # so the check finds work and repairs
        made = self.worker()
        took = {}

        def check():
            started = time.monotonic()
            try:
                return services.repair_queues(timezone.now(), worker.QUEUE_CHECK_TIMEOUT)
            finally:
                took['check'] = time.monotonic() - started
        made.check = check
        thread = threading.Thread(target=made._checker, daemon=True)
        thread.start()
        passes = []
        while thread.is_alive() and 'check' not in took:
            started = time.monotonic()
            engine.run_once()
            passes.append(time.monotonic() - started)
        made._done.set()
        thread.join(worker.QUEUE_CHECK_TIMEOUT * 10)
        print(f'\n[timed] the check and its repair: {took.get("check", 0):.1f} s; {len(passes)} passes meanwhile, the '
              f'longest {max(passes, default=0):.2f} s')
        self.assertIn(kept.pk, self.open_alarm_ids())
        self.assertLess(max(passes, default=0), self.PROMISE)
