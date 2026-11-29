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

from django.db import DatabaseError, OperationalError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings

from core.models import AuditLog
from sensors.models import AlarmEvent, AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import checks, engine, routing, services, sources, worker
from ..health import OWN_HEALTH
from ..models import OPEN, Alarm, AlarmQueueRepair
from . import RECORDING, AlarmsCase, AlarmsWorld
from .test_worker import make, other_session, unlock_all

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
        made._pass()
        self.assertEqual((self.said().count(), sources._unsaid_repairs()), (1, (0, None)))   # said once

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
        self.assertEqual(services.repair_queues(worker.QUEUE_CHECK_TIMEOUT), 2)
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
        with self.assertLogs('alarms.worker', level='ERROR') as logged:
            self.assertIsNone(made.checker_round())
        self.assertIn('still out of step after their repair: alarm_open', str(logged.records[0].exc_info[1]))
        self.assertFalse(AlarmQueueRepair.objects.exists())
        self.assertFalse(AuditLog.objects.filter(entity_label='Alarm queues repaired').exists())
        self.assertTrue(made._queues_failed)
        summary = made._pass()
        self.assertIn('queues', summary.failed_steps)
        self.assertEqual(self.step_alarm().get().severity, 'critical')
        self.assertFalse(made.check_round())                          # not before its back-off
        immediately('ALTER TABLE alarm_queue_repairs ENABLE TRIGGER trg_alarm_queue_repairs_repair')
        made.clock.now += worker.QUEUE_CHECK_RETRY
        self.assertTrue(made.check_round())
        self.assertIn(kept.pk, self.open_alarm_ids())
        self.assertFalse(made._queues_failed)
        self.assertNotIn('queues', made._pass().failed_steps)
        self.assertTrue(self.said().exists())

    def test_a_check_cut_off_by_its_timeout_is_said_never_silent(self):
        """Review 4, M1: each statement of the check is bounded (QUEUE_CHECK_TIMEOUT); one that runs over is cut off,
        the check fails, and the next pass raises the critical alarm of the step 'queues'."""
        slow = checks.Queue('alarm_open', '0025_open_alarms', 'alarms.W001',
                            lambda cursor: cursor.execute('SELECT pg_sleep(2)') or ([], []), ('', ''), ('', ''))
        made = self.worker()
        with mock.patch.object(checks, 'QUEUES', (slow,)), mock.patch.object(worker, 'QUEUE_CHECK_TIMEOUT', 0.05), \
                self.assertLogs('alarms.worker', level='ERROR') as logged:
            self.assertIsNone(made.checker_round())
        self.assertIsInstance(logged.records[0].exc_info[1], DatabaseError)
        self.assertIn('statement timeout', str(logged.records[0].exc_info[1]))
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
        services.repair_queues(worker.QUEUE_CHECK_TIMEOUT)
        for statement in ("UPDATE alarm_queue_repairs SET found = 'x'", 'DELETE FROM alarm_queue_repairs'):
            with self.subTest(statement=statement), self.assertRaisesMessage(DatabaseError, 'append-only'), \
                    transaction.atomic():
                rows(statement)


class ScheduleTests(RepairWorld, AlarmsCase):
    """The queues' thread's schedule and what the pass is handed (worker.check_round, worker.checker_round,
    worker._pass), on the worker's clock, which the test holds."""

    def test_at_once_under_the_lead_then_every_hour_and_after_failures_a_back_off_doubling_to_the_hour(self):
        results = []
        check = mock.Mock(side_effect=lambda: results.pop(0)())
        made = self.worker(check=check)
        start = made.clock.now
        every, retry = worker.QUEUE_CHECK_EVERY, worker.QUEUE_CHECK_RETRY
        results.append(lambda: 0)
        self.assertIs(made.checker_round(), True)                     # at once under the lead
        made.clock.now = start + every - 1
        self.assertIs(made.checker_round(), False)
        made.clock.now = start + every
        waits = []
        with self.assertLogs('alarms.worker', level='ERROR'):
            for _failure in range(8):
                results.append(_fail)
                self.assertIsNone(made.checker_round())
                waits.append(made._check_next - made.clock.now)       # counted from the end of the failed check
                made.clock.now += waits[-1] - 1
                self.assertIs(made.checker_round(), False)            # never before its back-off
                made.clock.now += 1
        self.assertEqual(waits, [retry, 2 * retry, 4 * retry, 8 * retry, 16 * retry, 32 * retry, every, every])
        results.append(lambda: 0)
        self.assertIs(made.checker_round(), True)
        self.assertEqual((made._check_next - made.clock.now, made._check_failures), (every, 0))

    def test_the_back_off_is_counted_from_the_end_of_the_failed_check(self):
        """Review 5, L3: a check that failed after running a while is not tried again at once."""
        made = self.worker()

        def slow_failure():
            made.clock.now += worker.QUEUE_CHECK_TIMEOUT              # it ran into its timeout
            raise RuntimeError('cut off')
        made.check = slow_failure
        with self.assertLogs('alarms.worker', level='ERROR'):
            made.checker_round()
        self.assertEqual(made._check_next - made.clock.now, worker.QUEUE_CHECK_RETRY)

    def test_a_lead_taken_again_checks_at_once_unless_it_is_backing_off(self):
        """Review 4, L5; review 5, L4: after the worker lost its session and took the lock again, its first look checks;
        a session that keeps dropping does not hurry a check that is backing off."""
        check = mock.Mock(return_value=0)
        made = self.worker(check=check)
        self.assertTrue(made.check_round())
        self.assertFalse(made.check_round())
        made.leading = False                                          # a new session: the lock taken again
        self.assertTrue(made._lead())
        self.assertTrue(made.check_round())
        self.assertEqual(check.call_count, 2)
        check.side_effect = RuntimeError('the database is away')
        made.clock.now += worker.QUEUE_CHECK_EVERY
        with self.assertLogs('alarms.worker', level='ERROR'):
            self.assertIsNone(made.checker_round())
        made.leading = False
        self.assertTrue(made._lead())
        self.assertFalse(made.check_round())                          # still backing off
        self.assertTrue(made._queues_failed)                          # and still said as failed
        self.assertEqual(check.call_count, 3)

    def test_under_a_new_lead_the_queues_are_not_looked_at_until_its_first_check(self):
        """Review 5, L2: a worker that takes the lead hands the pass None for the queues until its first check."""
        made = self.worker(run_pass=mock.Mock(return_value=engine.Summary()), check=mock.Mock(return_value=0))
        made._pass()
        made.check_round()
        made._pass()
        self.assertEqual([call.kwargs['outside'] for call in made.run_pass.call_args_list],
                         [{'queues': None}, {'queues': False}])

    def test_another_check_under_way_is_waited_for_never_doubled(self):
        """Review 5, L4: one check at a time (services.QUEUES_LOCK), whichever worker runs it."""
        made = self.worker(check=mock.Mock(return_value=None))       # repair_queues: another check holds the lock
        self.assertFalse(made.check_round())
        self.assertIsNone(made._queues_failed)
        self.assertEqual(made._check_next - made.clock.now, worker.QUEUE_CHECK_RETRY)

    def test_a_connection_that_cannot_be_opened_fails_the_check_never_silently(self):
        """Review 5, M1: the opening of the thread's connection is in the round: logged, said as failed, backed off."""
        made = self.worker(check=mock.Mock(return_value=0))
        with mock.patch.object(connections['default'], 'is_usable', return_value=False), \
                mock.patch.object(connections['default'], 'close'), \
                mock.patch.object(made, '_session', side_effect=OperationalError('too many clients already')), \
                self.assertLogs('alarms.worker', level='ERROR') as logged:
            self.assertIsNone(made.checker_round())
        self.assertIn('could not check its queues', logged.output[0])
        self.assertTrue(made._queues_failed)
        self.assertEqual(made.check.call_count, 0)
        self.assertIn('queues', made._pass().failed_steps)

    def test_a_connection_cut_while_it_idled_is_opened_again_never_a_false_alarm(self):
        """Review 5, M2: asked before each check whether it still works; one that does not is closed and opened again
        (its session set), and the check passes."""
        made = self.worker(check=mock.Mock(return_value=0))
        opened = []
        made.reset.reset_mock()
        with mock.patch.object(connections['default'], 'is_usable', return_value=False), \
                mock.patch.object(made, '_session', side_effect=lambda: opened.append(1)):
            self.assertIs(made.checker_round(), True)
        self.assertEqual((made._queues_failed, opened, made.reset.call_count), (False, [1], 1))   # closed, opened

    def test_a_check_that_never_ends_is_said_as_failed(self):
        """Review 6, N1: no check ended for QUEUE_CHECK_EVERY + QUEUE_CHECK_STALL since the lead was taken, or since
        the last one ended: the pass says the step 'queues' failed (a thread hung, the lock held by another), once
        logged; a check that ends puts it right."""
        made = self.worker(run_pass=mock.Mock(return_value=engine.Summary()), check=mock.Mock(return_value=0))
        bound = worker.QUEUE_CHECK_EVERY + worker.QUEUE_CHECK_STALL
        made.clock.now += bound
        self.assertIsNone(made.queues_said())                         # (not yet: the lead's first check under way)
        made.clock.now += 1
        with self.assertLogs('alarms.worker', level='ERROR') as logged:
            self.assertIs(made.queues_said(), True)
            self.assertIs(made.queues_said(), True)
        self.assertEqual(len(logged.output), 1)
        self.assertIn('has not finished a check of its queues', logged.output[0])
        made._pass()
        self.assertEqual(made.run_pass.call_args.kwargs['outside'], {'queues': True})
        self.assertTrue(made.check_round())
        self.assertIs(made.queues_said(), False)
        made.clock.now += bound + 1                                   # the next one never ends either
        with self.assertLogs('alarms.worker', level='ERROR'):
            self.assertIs(made.queues_said(), True)

    def test_another_check_under_way_again_and_again_is_said_as_a_warning(self):
        """Review 6, N1: from the QUEUE_CHECK_BUSY_SAID-th look in a row on."""
        made = self.worker(check=mock.Mock(return_value=None))
        for _look in range(worker.QUEUE_CHECK_BUSY_SAID - 1):
            self.assertFalse(made.check_round())
            made.clock.now += worker.QUEUE_CHECK_RETRY
        with self.assertLogs('alarms.worker', level='WARNING') as logged:
            self.assertFalse(made.check_round())
        self.assertIn(f'another check of its queues under way {worker.QUEUE_CHECK_BUSY_SAID} times', logged.output[0])

    def test_a_repair_is_said_from_its_row_whatever_became_of_the_worker(self):
        """Review 5, L1: a repair whose worker stopped before its next pass is said by the next pass that runs, once."""
        self.open('kept')
        immediately('TRUNCATE alarm_open')
        self.assertEqual(services.repair_queues(worker.QUEUE_CHECK_TIMEOUT), 1)   # (the worker then gone)
        engine.run_once(self.now)                                     # any pass: the next worker's, or run_alarms
        self.assertIn('1 row(s) repaired', self.said().get().summary)
        self.assertEqual(sources._unsaid_repairs(), (0, None))
        engine.run_once(self.now + timedelta(minutes=1))
        self.assertEqual(self.said().count(), 1)

    def test_a_second_repair_after_the_first_was_said_is_said_again(self):
        """Review 6, N2: the repairs are stamped by the database inside the locked transaction, so a later repair is
        always newer than the one said, whatever the workers' clocks."""
        kept = self.open('kept')
        immediately('TRUNCATE alarm_open')
        services.repair_queues(worker.QUEUE_CHECK_TIMEOUT)
        engine.run_once(self.now)
        first = self.said().get()
        for hours in (1, 2):                                          # past its off-delay: it clears
            engine.run_once(self.now + timedelta(hours=hours))
        self.assertFalse(self.said().filter(OPEN).exists())
        immediately(f'DELETE FROM alarm_open WHERE alarm_id = {kept.pk}')
        self.assertEqual(services.repair_queues(worker.QUEUE_CHECK_TIMEOUT), 1)
        engine.run_once(self.now + timedelta(hours=3))
        second = self.said().filter(OPEN).get()
        self.assertNotEqual(second.pk, first.pk)
        self.assertIn('1 row(s) repaired', second.summary)

    def test_before_the_first_check_under_a_lead_the_queues_alarm_is_neither_raised_nor_cleared(self):
        """Review 5, L2: the pass could not look; an old alarm of the step stays open until a check says otherwise, and
        none is raised."""
        engine.run_once(self.now, outside={'queues': True})
        self.assertTrue(self.step_alarm().filter(OPEN).exists())
        for hours in (1, 2, 3):
            engine.run_once(self.now + timedelta(hours=hours), outside={'queues': None})
        self.assertTrue(self.step_alarm().filter(OPEN).exists())
        for hours in (4, 5, 6):
            engine.run_once(self.now + timedelta(hours=hours), outside={'queues': False})
        self.assertFalse(self.step_alarm().filter(OPEN).exists())
        engine.run_once(self.now + timedelta(hours=7), outside={'queues': None})
        self.assertFalse(self.step_alarm().filter(OPEN).exists())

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
                return services.repair_queues(worker.QUEUE_CHECK_TIMEOUT)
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

    def test_an_open_event_a_pass_holds_for_update_is_repaired_once_the_pass_lets_it_go(self):
        """Review 5, L5: the queue's key to its event is checked at the repair's commit (the keys are deferred), so a
        repair of an open event waits for a pass that holds the event FOR UPDATE (sensors/alarms.py), never the pass
        for the repair, and repairs once the pass has ended."""
        event = AlarmEvent.objects.create(rule=self.rule, channel_no=self.channel.channel_no, opened_at=self.now,
                                          peak=4)
        rows('TRUNCATE alarm_unmirrored_events')                        # what a superuser's TRUNCATE leaves
        repaired = []

        def repair():
            try:
                rows("SET application_name = 'queues-repair-test'")     # (so the test asks of this backend alone)
                repaired.append(services.repair_queues(worker.QUEUE_CHECK_TIMEOUT))
            finally:
                connection.close()

        def waiting():
            """Review 6, N3: this test's own database and repair, never another backend of the server."""
            return rows("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = "
                        "current_database() AND application_name = 'queues-repair-test'")[0][0]
        with other_session() as pass_:
            pass_.execute('BEGIN')
            pass_.execute('SELECT id FROM sensors_alarm_event WHERE id = %s FOR UPDATE', [event.pk])
            thread = threading.Thread(target=repair, daemon=True)
            thread.start()
            ceiling = time.monotonic() + 30                             # (a ceiling, never a measure)
            while not waiting() and time.monotonic() < ceiling:
                time.sleep(0.05)
            self.assertTrue(waiting(), 'the repair never waited for the pass')
            self.assertEqual(repaired, [])                              # it waits: the pass goes on
            pass_.execute('COMMIT')
            thread.join(30)
        self.assertEqual(repaired, [1])
        self.assertEqual(rows('SELECT event_id FROM alarm_unmirrored_events'), [(event.pk,)])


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
                return services.repair_queues(worker.QUEUE_CHECK_TIMEOUT)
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
