"""A task that ends in a record of the farm (package 10, C3): the task says which record that is (chosen, never guessed from its
category), leads to the farm's own form with its unit filled in, and says whether such a record was made on its days. Opening
the form finishes nothing; a record that was made leads back to the task's Complete dialog, so the person says there whether
that was all. A task marked done without its record says so. All of it worked out on read, in both looks."""
from datetime import timedelta
from decimal import Decimal
from html import unescape

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.audit import AuditLog
from core.island_props import props_of
from farm import recording
from farm.models import FeedingRecord, StockOperation, Tank
from farm.stock.dates import start_of
from farm.tests.helpers import may_record, point_of, stock_fish
from farm.water import services as water_services

from .. import places, services
from ..models import Status, Task, TaskSeries
from . import TasksTestCase, form_data, person
from .test_series import series_data

LIST = reverse('tasks:task_list')
NEW = reverse('tasks:task_create')
LOOKS = ('classic', 'next')
RECORDS = ('view_stockoperation', 'add_stockoperation')


def shown(day):
    return day.strftime('%d.%m.%Y')


class RecordTestCase(TasksTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.hand = person('hand', 'view_task', 'view_tank', *RECORDS, first_name='Per', last_name='Hand')
        cls.batch = stock_fish(cls.stocker, cls.t1)

    def make_task(self, given=0, **fields):
        """A task given `given` days ago."""
        fields.setdefault('assignees', [self.hand])
        fields.setdefault('record_kind', 'mortality')
        task = super().make_task(**fields)
        Task.objects.filter(pk=task.pk).update(created_at=timezone.now() - timedelta(days=given))
        task.refresh_from_db()
        return task

    def dead(self, day=None, user=None, unit=None):
        from farm.stock import services as stock
        return stock.record_mortality(user or self.stocker, unit=unit or self.t1, batch=self.batch, day=day or self.today,
                                      count=2, cause='disease')

    def daily(self):
        """{day: task} of a daily routine that began two days ago."""
        series = TaskSeries(title='Collect the dead', frequency='daily', starts_on=self.day(-2), record_kind='mortality')
        series.set_place(self.t1)
        series.save()
        series.assignees.set([self.hand])
        services.materialise(series)
        return {task.occurrence_date: task for task in Task.objects.filter(series=series)}

    def drawer(self, task, user=None, look='classic'):
        self.client.force_login(user or self.hand)
        page = self.client.get(f'{LIST}?task={task.pk}&ui={look}')
        self.assertEqual(page.status_code, 200)
        html = unescape(page.content.decode())
        opens = html.index('id="drawer-title"')
        return html[opens:html.index('</aside>', opens)], page.context

    def dialog(self, task, user=None, look='classic'):
        """What the Complete dialog asks and says, in the look's own page."""
        self.client.force_login(user or self.hand)
        html = self.client.get(f"{reverse('tasks:task_complete', args=[task.pk])}?ui={look}").content.decode()
        if look == 'next':
            return str(props_of(html, 'record-form'))
        html = unescape(html)
        return html[html.index('Mark “'):html.index('Completion note')]


class TheKindIsChosenTests(RecordTestCase):
    def data(self, place, **fields):
        return form_data(site=places.site_key(place), location=places.token(place), due_date=self.today.isoformat(),
                         assignees=[self.ali.pk], **fields)

    def test_it_is_chosen_kept_logged_and_cleared(self):
        self.client.force_login(self.boss)
        self.client.post(NEW, self.data(self.t1, title='Weigh them', record_kind='weighing'))
        task = Task.objects.get(title='Weigh them')
        self.assertEqual(task.record_kind, 'weighing')
        log = AuditLog.objects.get(entity_id=str(task.pk), action='create')
        self.assertEqual(log.changes['What is recorded'][1]['msgid'], 'Weighing')
        self.client.post(reverse('tasks:task_edit', args=[task.pk]), self.data(self.t1, title='Weigh them', version='1',
                                                                                       record_kind=''))
        task.refresh_from_db()
        self.assertEqual(task.record_kind, '')

    def test_a_task_without_one_says_and_asks_nothing_of_it(self):
        task = self.make_task(title='Clean the probe', record_kind='', category='water_quality')
        for look in LOOKS:
            drawer, context = self.drawer(task, look=look)
            self.assertNotIn('ecorded', drawer)
            self.assertEqual(context['record_url'], '')
            self.assertNotIn('ecorded at', self.dialog(task, look=look))

    def test_a_record_is_made_at_one_unit(self):
        self.client.force_login(self.boss)
        for place in (self.hall, self.ras, self.pump, self.bergen):
            for url, data in ((NEW, self.data(place, record_kind='feeding')),
                              (reverse('tasks:taskseries_create'), series_data(place, title='Feed', assignees=[self.ali.pk],
                                                                               starts_on=self.today.isoformat(),
                                                                               record_kind='feeding'))):
                form = self.client.post(url, data).context['form']
                self.assertEqual(form.errors['record_kind'], ['This is recorded at one unit: choose a unit under Location, '
                                                              'or nothing here.'])
        self.assertFalse(Task.objects.exists() or TaskSeries.objects.exists())

    def test_a_recurring_tasks_tasks_have_it_too(self):
        self.client.force_login(self.boss)
        self.client.post(reverse('tasks:taskseries_create'), series_data(
            self.t1, title='Collect the dead', assignees=[self.ali.pk], starts_on=self.today.isoformat(),
            record_kind='mortality'))
        series = TaskSeries.objects.get()
        self.assertEqual(series.record_kind, 'mortality')
        self.assertEqual(set(series.tasks.values_list('record_kind', flat=True)), {'mortality'})


class TheWayToTheFormTests(RecordTestCase):
    def test_every_kind_leads_to_its_own_form_with_the_unit_filled_in(self):
        root = type(self.boss).objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        for key, kind in recording.KINDS.items():
            task = self.make_task(title=key, record_kind=key, assignees=[root])
            with self.subTest(kind=key):
                _drawer, context = self.drawer(task, root)
                address = context['record_url']
                form = self.client.get(address)
                self.assertEqual(form.status_code, 200)
                html = form.content.decode()
                self.assertIn('T-01', html)
                self.assertTrue(str(self.t1.pk) in address)
                self.assertIn(str(kind.action) if kind.goes_back else 'New health event', unescape(html))
                task.refresh_from_db()
                self.assertEqual(task.status, Status.OPEN)

    def test_it_is_offered_to_whoever_may_record_there(self):
        task = self.make_task(assignees=[self.hand, self.ali])
        for look in LOOKS:
            drawer, context = self.drawer(task, look=look)
            self.assertTrue(context['record_url'])
            self.assertIn('Record mortality', drawer)
            drawer, context = self.drawer(task, self.ali, look)
            self.assertEqual(context['record_url'], '')
            self.assertNotIn('Record mortality', drawer)
        services.cancel(self.boss, task, 'Not needed')
        self.assertEqual(self.drawer(task)[1]['record_url'], '')
        # a unit that is gone has no form
        other = self.make_task(title='At T-02', place=self.t2)
        Tank.objects.filter(pk=self.t2.pk).update(is_deleted=True)
        self.assertEqual(self.drawer(other)[1]['record_url'], '')

    def test_the_record_leads_back_to_the_question_and_the_person_answers_it(self):
        task = self.make_task(title='Collect the dead')
        _drawer, context = self.drawer(task)
        address = context['record_url']
        form = self.client.get(address)
        # the way back without a record: the task's drawer, nothing asked, nothing finished
        self.assertRedirects(self.client.get(form.context['back_url']), context['here'], fetch_redirect_response=False)
        saved = self.client.post(address, {'batch': str(self.batch.pk), 'date': self.today.isoformat(), 'count': '3',
                                           'cause': 'disease', 'token': str(form.context['form']['token'].value())})
        self.assertEqual(saved.status_code, 302, saved.context and saved.context['form'].errors)
        self.assertEqual(StockOperation.objects.filter(kind='mortality', created_by=self.hand).count(), 1)
        asked = self.client.get(saved['Location'], follow=True)
        self.assertEqual(asked.redirect_chain[-1][0].split('?')[0], reverse('tasks:task_complete', args=[task.pk]))
        html = unescape(asked.content.decode())
        self.assertIn('Mark “Collect the dead” as done?', html)
        self.assertIn(f'Mortality · Recorded at T-01 on {shown(self.today)} by Per Hand.', html)
        self.assertIn('Mortality recorded: 3 fish', html)                         # the form's own words, still said
        task.refresh_from_db()
        self.assertEqual(task.status, Status.OPEN)                                # the person has not answered yet
        done = self.client.post(asked.redirect_chain[-1][0], {'note': ''})
        self.assertRedirects(done, context['here'], fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual((task.status, task.completed_by), (Status.DONE, self.hand))

    def test_a_second_record_that_is_cancelled_asks_nothing(self):
        task = self.make_task()
        self.dead()
        _drawer, context = self.drawer(task)
        back = self.client.get(context['record_url']).context['back_url']
        self.assertRedirects(self.client.get(back), context['here'], fetch_redirect_response=False)
        self.dead()
        self.assertIn('/complete/', self.client.get(back)['Location'])

    def test_the_way_back_writes_nothing_and_asks_only_who_may_finish_it(self):
        task = self.make_task(assignees=[self.ali])
        address = f"{reverse('tasks:task_recorded', args=[task.pk])}?had=0"
        self.dead()
        self.client.force_login(self.hand)                 # records there, and the task is not theirs
        self.assertRedirects(self.client.get(address), f'{LIST}?task={task.pk}', fetch_redirect_response=False)
        may_record(self.ali, 'view_stockoperation')
        self.client.force_login(type(self.ali).objects.get(pk=self.ali.pk))
        with CaptureQueriesContext(connection) as queries:
            self.assertIn('/complete/', self.client.get(address)['Location'])
        self.assertFalse([query['sql'] for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))
                          and 'django_session' not in query['sql']])
        services.complete(self.ali, task)
        self.assertRedirects(self.client.get(address), f'{LIST}?task={task.pk}', fetch_redirect_response=False)


class WhetherItWasMadeTests(RecordTestCase):
    def test_an_open_task_says_it_is_not_there_yet_and_asks_before_it_is_finished(self):
        task = self.make_task(given=2)
        said = f'Not recorded at T-01 from {shown(self.day(-2))} to {shown(self.today)}, as far as you may see.'
        for look in LOOKS:
            drawer, _context = self.drawer(task, look=look)
            self.assertIn(said, drawer)
            self.assertNotIn('No record', drawer)                                  # it is not done: nothing is missing yet
            self.assertIn(f'Mortality · {said}', self.dialog(task, look=look))
        # so one press in the list does not finish it silently
        pressed = self.client.post(reverse('tasks:task_complete', args=[task.pk]), {'at_once': '1', 'next': LIST})
        self.assertIn('/complete/', pressed['Location'])
        task.refresh_from_db()
        self.assertEqual(task.status, Status.OPEN)
        # but a round that found nothing to record is finished all the same: asked, never blocked
        self.client.post(pressed['Location'], {'note': 'None dead'})
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)

    def test_a_task_done_without_its_record_says_so_until_the_record_is_there(self):
        task = self.make_task(title='Forgotten')
        services.complete(self.hand, task)
        for look in LOOKS:
            drawer, context = self.drawer(task, look=look)
            self.assertIn('No record', drawer)
            self.assertIn(f'Not recorded at T-01 on {shown(self.today)}, as far as you may see.', drawer)
            self.assertTrue(context['record_url'])                          # and the way to make it still stands
            listed = unescape(self.client.get(f'{LIST}?view=completed&ui={look}').content.decode())
            self.assertIn('No record', listed)
        operation = self.dead(user=self.stocker)
        for look in LOOKS:
            drawer, _context = self.drawer(task, look=look)
            self.assertNotIn('No record', drawer)
            self.assertIn(f'Recorded at T-01 on {shown(self.today)} by stocker.', drawer)
            self.assertNotIn('No record', unescape(self.client.get(f'{LIST}?view=completed&ui={look}').content.decode()))
        # a record that is voided was not made
        from farm.stock import services as stock
        may_record(self.stocker, 'delete_stockoperation')
        stock.void(type(self.stocker).objects.get(pk=self.stocker.pk), operation, 'Wrong unit')
        self.assertIn('No record', self.drawer(task)[0])

    def test_one_press_finishes_a_task_whose_record_is_there(self):
        task = self.make_task()
        self.dead()
        self.client.force_login(self.hand)
        html = self.client.get(f'{LIST}?view=open').content.decode()
        self.assertIn(f'<form method="post" action="{reverse("tasks:task_complete", args=[task.pk])}">', html)
        for look in LOOKS:                                                         # its dialog says the record too
            self.assertIn(f'Mortality · Recorded at T-01 on {shown(self.today)} by stocker.', self.dialog(task, look=look))
        self.client.post(reverse('tasks:task_complete', args=[task.pk]), {'at_once': '1'})
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)

    def test_only_its_kind_at_its_unit_on_its_days_counts(self):
        may_record(self.boss, 'view_feedingrecord', 'view_watermeasurement')
        boss = type(self.boss).objects.get(pk=self.boss.pk)
        task = self.make_task(given=1)
        self.dead(self.day(-2))                                                    # before the task was given
        self.assertIn('Not recorded', self.drawer(task)[0])
        water = self.make_task(title='Sample', record_kind='water')
        point = point_of(self.t1)
        may_record(self.stocker, 'add_watermeasurement')
        sample = lambda moment, at=point: water_services.record(                   # noqa: E731
            self.stocker, point=at, measured_at=moment, source='manual', values={'ph': Decimal('7.2')})
        sample(start_of(self.today, self.t1) - timedelta(minutes=5))               # yesterday on the site's clock
        sample(timezone.now(), point_of(self.t2))                                  # another unit
        self.assertIn('Not recorded', self.drawer(water, boss)[0])
        sample(start_of(self.today, self.t1))
        self.assertIn('Recorded at T-01', self.drawer(water, boss)[0])
        feeding = self.make_task(title='Feed', record_kind='feeding')
        self.assertIn('Not recorded', self.drawer(feeding, boss)[0])
        self.dead()
        self.dead()
        self.assertIn(f'2 recorded at T-01, the last on {shown(self.today)} by stocker.', self.drawer(task)[0])

    def test_a_daily_task_is_not_answered_by_the_next_days_record(self):
        tasks = self.daily()
        self.dead(self.day(-1))
        said = {offset: self.drawer(tasks[self.day(offset)])[0] for offset in (-2, -1, 0, 1)}
        self.assertIn('Recorded at T-01', said[-1])
        for offset in (-2, 0, 1):
            self.assertIn(f'Not recorded at T-01 on {shown(self.day(offset))}, as far as you may see.', said[offset])
        # finished a day early, with that day's record: it was made for it
        services.complete(self.hand, tasks[self.day(1)])
        self.assertIn('No record', self.drawer(tasks[self.day(1)])[0])
        self.dead()
        self.assertIn(f'Recorded at T-01 on {shown(self.today)}', self.drawer(tasks[self.day(1)])[0])

    def test_who_may_not_read_such_records_is_told_that_never_that_there_is_none(self):
        task = self.make_task(assignees=[self.ali])
        self.dead()
        said = 'You may not read records of this kind, so it cannot be said here whether one was made.'
        for look in LOOKS:
            self.assertIn(said, self.drawer(task, self.ali, look)[0])
            self.assertIn(said, self.dialog(task, self.ali, look))
        services.complete(self.ali, task)
        self.assertNotIn('No record', self.drawer(task, self.ali)[0])

    def test_a_longer_list_asks_no_more_queries(self):
        self.client.force_login(self.hand)

        def asked():
            with CaptureQueriesContext(connection) as queries:
                self.client.get(f'{LIST}?view=open')
            return len(queries)
        self.make_task(title='First')
        self.dead()
        self.client.get(f'{LIST}?view=open')
        few = asked()
        for number in range(8):
            self.make_task(title=f'Round {number}', given=number)
        self.daily()
        self.assertEqual(asked(), few)


class OneListOfFormsTests(RecordTestCase):
    """What can be recorded at a unit is one list (farm.recording), which the unit's own drawer reads as the tasks do."""

    def test_the_units_drawer_offers_the_same_forms(self):
        root = type(self.boss).objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        context = self.client.get(f"{reverse('farm:production_units')}?unit={self.t1.pk}").context
        offered = {str(action['label']): action['url'].split('?')[0] for action in
                   [*context['actions'], *context['health_actions']]}
        for kind in recording.KINDS.values():
            if kind.key == 'water':
                continue                                                           # its button stands in the Water section
            self.assertEqual(offered[str(kind.action)], kind.address(self.t1).split('?')[0], kind.key)

    def test_the_rights_are_the_records_own(self):
        self.assertFalse(FeedingRecord.objects.exists())
        rights = {kind.key: (kind.record_right, kind.read_right) for kind in recording.KINDS.values()}
        self.assertEqual(rights['feeding'], ('farm.add_feedingrecord', 'farm.view_feedingrecord'))
        self.assertEqual(rights['harvest'], ('farm.add_stockoperation', 'farm.view_stockoperation'))
