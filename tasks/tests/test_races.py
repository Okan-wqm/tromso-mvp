"""Two people at the same moment, with two real transactions on two connections (the audit of 26.12.2026, COM-5, COM-10,
COM-V1). Saving a recurring task plans it again, which removes the planned tasks nobody has touched: one somebody starts,
ticks or writes a note on meanwhile stays, whichever of the two came first. A checklist saved while a line is ticked is
refused and keeps the tick. An action on a task, or on a line, that has gone meanwhile is refused in words."""
import threading
import time

from django.contrib.messages import get_messages
from django.db import connection, connections, transaction
from django.test import Client, TransactionTestCase
from django.urls import reverse

from core.testing import NoMidnightInside
from farm.models import ProductionDepartment, Site
from farm.stock.dates import site_today
from farm.tests.helpers import rows_data
from farm.tests.test_stock import make_unit

from .. import services
from ..models import Status, Task, TaskChecklistItem, TaskSeries
from ..resources import TaskChecklist
from . import SUPERVISOR, WORKER, person

WAIT = 20       # seconds: a ceiling, never a measure


def somebody_waits():
    """Whether a session of this database waits for a lock now (the server's answer is kept for a transaction unless it is
    asked anew)."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_stat_clear_snapshot()')
        cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                       "AND wait_event_type = 'Lock'")
        return cursor.fetchone()[0] > 0


class RaceTestCase(NoMidnightInside, TransactionTestCase):
    serialized_rollback = True      # the rows migrations write come back for later tests

    def setUp(self):
        self.boss = person('boss', *SUPERVISOR)
        self.ali = person('ali', *WORKER)
        site = Site.objects.create(name='Bergen', code='BG', timezone='Europe/Oslo')
        hall = ProductionDepartment.objects.create(site=site, name='Hall A', code='HA')
        self.unit = make_unit('T-01', hall)
        self.today = site_today(site)

    def one_after_the_other(self, first, second):
        """`first` runs in a transaction that stays open until `second`, begun meanwhile, waits for one of its locks (or
        has ended without waiting). Returns what each gave: its result, or the exception it raised."""
        done, ready, ended = {}, threading.Event(), threading.Event()

        def run_first():
            try:
                with transaction.atomic():
                    result = first()
                    ready.set()
                    limit = time.monotonic() + WAIT
                    while not ended.is_set() and not somebody_waits() and time.monotonic() < limit:
                        time.sleep(0.02)
                done['first'] = result
            except Exception as error:      # noqa: BLE001 - the outcome is what the test is about
                done['first'] = error
            finally:
                ready.set()
                connections.close_all()

        def run_second():
            ready.wait(WAIT)
            try:
                done['second'] = second()
            except Exception as error:      # noqa: BLE001
                done['second'] = error
            finally:
                ended.set()
                connections.close_all()
        threads = [threading.Thread(target=job) for job in (run_first, run_second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2 * WAIT)
        return done['first'], done['second']

    def page(self, user, name, *args, **data):
        """Posts to a page of Tasks as `user`, on a connection of the calling thread: the answer's status, and what it
        says."""
        client = Client(raise_request_exception=False)
        client.force_login(user)
        response = client.post(reverse(f'tasks:{name}', args=args), data)
        said = [str(message) for message in get_messages(response.wsgi_request)]
        return response.status_code, ' '.join(said) or response.content.decode()


class PlannedAgainTests(RaceTestCase):
    def setUp(self):
        super().setUp()
        self.series = TaskSeries(title='Oxygen round', frequency='daily', starts_on=self.today)
        self.series.set_place(self.unit)
        self.series.save()
        self.series.assignees.set([self.ali])
        services.materialise(self.series)
        self.days = Task.objects.filter(series=self.series).count()
        self.task = Task.objects.get(series=self.series, occurrence_date=self.today)
        self.line = TaskChecklistItem.objects.create(task=self.task, text='Read the probe')

    def work(self):
        """What a person may do with a planned task, and how it shows afterwards."""
        return {
            'start': (lambda: services.start(self.ali, self.task),
                      lambda: Task.objects.get(pk=self.task.pk).status == Status.IN_PROGRESS),
            'tick': (lambda: services.tick(self.ali, self.line, True),
                     lambda: TaskChecklistItem.objects.get(pk=self.line.pk).done_by == self.ali),
            'note': (lambda: services.add_note(self.ali, self.task, 'Two dead fish'),
                     lambda: self.task.notes.filter(body='Two dead fish').exists()),
        }

    def kept(self, name):
        """The recurring task saved while Ali does `name` with today's task: his work stands and no day is lost or twice."""
        do, shows = self.work()[name]
        first, second = self.one_after_the_other(do, lambda: services.replan(self.boss, self.series))
        self.assertNotIsInstance(first, Exception)
        self.assertIsNone(second)
        self.assertTrue(shows())
        self.assertEqual(Task.objects.filter(series=self.series).count(), self.days)
        self.assertEqual(Task.objects.filter(series=self.series, occurrence_date=self.today).count(), 1)

    def test_a_task_started_while_its_recurring_task_is_saved_stays_started(self):
        self.kept('start')

    def test_a_line_ticked_while_the_recurring_task_is_saved_stays_ticked(self):
        self.kept('tick')

    def test_a_note_written_while_the_recurring_task_is_saved_stays(self):
        self.kept('note')

    def test_an_action_on_a_task_that_goes_meanwhile_is_refused_in_words(self):
        for name, args, data in (('task_start', (), {}), ('task_complete', (), {'note': 'Done'}),
                                 ('task_note', (), {'body': 'Two dead fish'}), ('task_tick', (self.line.pk,), {'done': '1'})):
            with self.subTest(action=name):
                task = Task.objects.get(series=self.series, occurrence_date=self.today)
                line = TaskChecklistItem.objects.filter(task=task).first() or TaskChecklistItem.objects.create(
                    task=task, text='Read the probe')
                first, second = self.one_after_the_other(
                    lambda: services.replan(self.boss, self.series),
                    lambda: self.page(self.ali, name, task.pk, *([line.pk] if args else []), **data))
                self.assertIsNone(first)
                self.assertNotIsInstance(second, Exception)
                status, said = second
                self.assertIn(status, (200, 302))
                self.assertIn('This task is no longer there', said)
                self.assertFalse(Task.objects.filter(pk=task.pk).exists())


class ChecklistTests(RaceTestCase):
    def setUp(self):
        super().setUp()
        self.task = Task(title='Clean the filter', due_date=self.today)
        self.task.set_place(self.unit)
        self.task.save()
        self.task.assignees.set([self.ali])
        self.lines = [TaskChecklistItem.objects.create(task=self.task, text=text) for text in ('Probe', 'Net')]

    def test_a_list_saved_while_a_line_is_ticked_is_refused_and_the_tick_stays(self):
        rows = rows_data('checklist', [{'text': 'Probe'}, {'text': 'Net'}, {'text': 'Light'}], record=self.task)
        first, second = self.one_after_the_other(
            lambda: services.tick(self.ali, self.lines[0], True),
            lambda: self.page(self.boss, 'task_checklist', self.task.pk, **rows))
        self.assertNotIsInstance(first, Exception)
        self.assertEqual(second[0], 422)
        self.assertIn('The checklist has been started: its lines can no longer be changed.', second[1])
        self.assertEqual(list(self.task.checklist.values_list('text', 'done_by')), [('Probe', self.ali.pk), ('Net', None)])

    def test_a_line_ticked_while_its_list_is_saved_is_refused_in_words(self):
        def save_the_list():
            task = Task.objects.select_for_update(of=('self',)).get(pk=self.task.pk)
            TaskChecklist.save(self.boss, task, [{'text': 'Probe'}, {'text': 'Light'}], 'Task')
        first, second = self.one_after_the_other(
            save_the_list, lambda: self.page(self.ali, 'task_tick', self.task.pk, self.lines[0].pk, done='1'))
        self.assertIsNone(first)
        self.assertEqual(second[0], 302)
        self.assertIn('This line is no longer on the checklist', second[1])
        self.assertEqual(list(self.task.checklist.values_list('text', 'done_by')), [('Probe', None), ('Light', None)])
