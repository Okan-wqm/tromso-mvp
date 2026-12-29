"""A task finished from the list with one press (package 10, C4): offered on the rows of whoever may work on the task, by the
one service that finishes it from its own page (the same right, the same log, the same way back), in both looks. A task that
asks something first (a line of its checklist not ticked) is never finished by one press: its dialog opens and says it. And the
filter "Nobody": the tasks given to no one who can read them."""
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.audit import AuditLog
from core.widgets import NONE

from .. import read, services
from ..models import Status, Task, TaskChecklistItem
from . import TasksTestCase

LIST = reverse('tasks:task_list')
OPEN = f'{LIST}?view=open'
LOOKS = ('classic', 'next')


def finish_url(task):
    return reverse('tasks:task_complete', args=[task.pk])


class FinishFromTheListTests(TasksTestCase):
    def rows(self, user, look='classic', address=OPEN):
        """{task title: 'press' (a form that finishes it), 'dialog' (a link to its dialog) or None} of the list `user` sees."""
        self.client.force_login(user)
        page = self.client.get(f'{address}&ui={look}')
        html = page.content.decode()
        found = {}
        for task in page.context['objects']:
            form, link = f'<form method="post" action="{finish_url(task)}">', f'href="{finish_url(task)}?next='
            found[task.title] = 'press' if form in html else 'dialog' if link in html else None
        return found

    def press(self, user, task, back=OPEN):
        self.client.force_login(user)
        return self.client.post(finish_url(task), {'at_once': '1', 'next': back})

    def test_the_row_offers_it_to_whoever_may_work_on_the_task(self):
        self.make_task(title='His', assignees=[self.ali])
        self.make_task(title='Hers', assignees=[self.kari])
        for look in LOOKS:
            with self.subTest(look=look):
                self.assertEqual(self.rows(self.ali, look), {'His': 'press', 'Hers': None})
                self.assertEqual(self.rows(self.boss, look), {'His': 'press', 'Hers': 'press'})
                self.assertEqual(self.rows(self.kari, look), {'His': None, 'Hers': 'press'})

    def test_a_closed_task_offers_nothing(self):
        done, dropped = self.make_task(title='Done'), self.make_task(title='Dropped')
        services.complete(self.ali, done)
        services.cancel(self.boss, dropped, 'Unit emptied')
        for look in LOOKS:
            self.assertEqual(self.rows(self.boss, look, f'{LIST}?view=completed'), {'Done': None, 'Dropped': None})

    def test_one_press_finishes_it_as_its_own_page_does_and_comes_back_to_the_list(self):
        pressed, asked = self.make_task(title='Pressed'), self.make_task(title='Asked')
        response = self.press(self.ali, pressed, f'{OPEN}&page=1')
        self.assertRedirects(response, f'{OPEN}&page=1', fetch_redirect_response=False)
        self.client.post(finish_url(asked), {'note': ''})
        logs = []
        for task in (pressed, asked):
            task.refresh_from_db()
            self.assertEqual((task.status, task.completed_by, task.completion_note), (Status.DONE, self.ali, ''))
            log = AuditLog.objects.get(entity_id=str(task.pk), action='update')
            logs.append((log.user, log.severity, {key: value for key, value in log.changes.items()}))
        self.assertEqual(*logs)
        # said on the list, with the way to the task, where whoever may edit tasks reopens it
        page = self.client.get(OPEN)
        self.assertContains(page, '“Pressed” is done.')
        self.assertContains(page, f'href="{LIST}?task={pressed.pk}"')
        self.client.force_login(self.boss)
        self.assertTrue(self.client.get(f'{LIST}?task={pressed.pk}').context['actions']['reopen'])
        self.client.post(reverse('tasks:task_reopen', args=[pressed.pk]))
        pressed.refresh_from_db()
        self.assertEqual((pressed.status, pressed.completed_by), (Status.OPEN, None))

    def test_the_press_has_the_right_of_the_tasks_own_page(self):
        task = self.make_task(assignees=[self.ali])
        self.assertEqual(self.press(self.kari, task).status_code, 403)
        self.assertEqual(self.press(self.outsider, task).status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, Status.OPEN)

    def test_a_task_somebody_finished_meanwhile_is_said_and_stays_theirs(self):
        task = self.make_task(assignees=[self.ali, self.kari])
        services.complete(self.kari, task)
        self.assertRedirects(self.press(self.ali, task), OPEN, fetch_redirect_response=False)
        self.assertContains(self.client.get(OPEN), 'This task is already done.')
        task.refresh_from_db()
        self.assertEqual(task.completed_by, self.kari)

    def test_a_task_with_a_line_not_ticked_opens_its_dialog_which_says_it(self):
        task = self.make_task(title='Filter')
        lines = [TaskChecklistItem.objects.create(task=task, text=text) for text in ('Stop the pump', 'Brush the screen')]
        services.tick(self.ali, lines[0], True)
        for look in LOOKS:
            self.assertEqual(self.rows(self.ali, look), {'Filter': 'dialog'})
        said = '1 line of the checklist is not ticked: Brush the screen'
        for look in LOOKS:
            dialog = self.client.get(f'{finish_url(task)}?ui={look}')
            self.assertContains(dialog, said)
            self.assertNotContains(dialog, 'Stop the pump')
        # a list drawn before the line was there: the press finishes nothing, it opens the dialog, on its way back to the list
        self.client.get(f'{OPEN}&ui=classic')
        response = self.press(self.ali, task)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(f'{finish_url(task)}?next='), response['Location'])
        dialog = self.client.get(response['Location'])
        self.assertContains(dialog, said)
        self.assertEqual(dialog.context['back_url'], OPEN)
        task.refresh_from_db()
        self.assertEqual(task.status, Status.OPEN)
        # and the dialog finishes it, for the person has read it: never blocked
        self.assertRedirects(self.client.post(response['Location'], {'note': ''}), OPEN, fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)

    def test_every_line_ticked_is_one_press_again(self):
        task = self.make_task(title='Filter')
        services.tick(self.ali, TaskChecklistItem.objects.create(task=task, text='Stop the pump'), True)
        self.assertEqual(self.rows(self.ali), {'Filter': 'press'})
        self.assertNotContains(self.client.get(finish_url(task)), 'not ticked')
        self.press(self.ali, task)
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)

    def test_a_longer_list_asks_no_more_queries(self):
        def asked():
            with CaptureQueriesContext(connection, ) as queries:
                self.assertEqual(self.client.get(OPEN).status_code, 200)
            return len(queries)
        self.client.force_login(self.ali)
        TaskChecklistItem.objects.create(task=self.make_task(), text='Stop the pump')
        self.client.get(OPEN)
        few = asked()
        for number in range(12):
            TaskChecklistItem.objects.create(task=self.make_task(title=f'Job {number}'), text='Stop the pump')
        self.assertEqual(asked(), few)


class NobodyFilterTests(TasksTestCase):
    def found(self, query, look='classic'):
        page = self.client.get(f'{LIST}?{query}&ui={look}')
        return page, {task.title for task in page.context['objects']}

    def test_the_tasks_given_to_no_one_who_can_read_them(self):
        self.make_task(title='Given')
        self.make_task(title='To no one', assignees=[])
        self.make_task(title='To one who left', assignees=[self.gone])
        self.make_task(title='One of them left', assignees=[self.gone, self.ali])
        for look in LOOKS:
            with self.subTest(look=look):
                page, titles = self.found(f'view=open&assignee={NONE}', look)
                self.assertEqual(titles, {'To no one', 'To one who left'})
                self.assertContains(page, f'<option value="{NONE}" selected>Nobody</option>', html=True)
                self.assertEqual({item['key']: item['count'] for item in page.context['views']}['open'], 2)
                # the row of the one who left says why it is here: the name stays, and nobody is left who sees the task
                self.assertContains(page, 'Can no longer read tasks: Gone Away')
                page, _titles = self.found('view=open', look)
                self.assertContains(page, 'Can no longer read tasks: Gone Away', count=1)

    def test_a_finished_task_is_not_looked_for_a_person(self):
        """What someone who has left had done was given to them: only a finished task that was given to no one is listed."""
        theirs, no_ones = self.make_task(title='Theirs', assignees=[self.gone]), self.make_task(title='No one’s', assignees=[])
        for task in (theirs, no_ones):
            services.complete(self.boss, task)
        self.assertEqual(self.found(f'view=completed&assignee={NONE}')[1], {'No one’s'})
        self.assertNotContains(self.found('view=completed')[0], 'Can no longer read tasks')

    def test_the_drawer_says_nobody_of_the_same_tasks(self):
        task = self.make_task(title='To one who left', assignees=[self.gone])
        for look in LOOKS:
            page = self.client.get(f'{LIST}?view=completed&task={task.pk}&ui={look}').content.decode()
            self.assertIn('Nobody', page[page.index('id="drawer-title"'):])
        self.assertEqual(read.annotated(Task.objects.all(), read.clocks()).get().to_nobody, True)
