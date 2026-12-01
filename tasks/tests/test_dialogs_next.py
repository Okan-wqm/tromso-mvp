"""A task's Complete and Cancel in the new look (core/dialogs.py, tasks/dialogs.py): opened as a page and drawn by the
record-form island from the same form, view and address as the classic dialog, on THE test world (world(), clock at
MOMENT): each says everything its classic dialog says in three languages (core.pagesays) and opens no classic dialog;
Back is the way back, Cancel task the danger button; a refused cancel says why on its field, a completion saves."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock

from ..models import Task


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class TaskDialogsNextTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.task = Task.objects.get(title='Test net check')

    def test_complete_and_cancel_say_everything_the_classic_dialogs_say(self):
        complete = self.assert_dialog_says_all('task-complete', reverse('tasks:task_complete', args=[self.task.pk]))
        self.assertEqual((complete['submit'], complete['cancel']['label'], complete['danger']), ('Mark as done', 'Back', False))
        cancel = self.assert_dialog_says_all('task-cancel', reverse('tasks:task_cancel', args=[self.task.pk]),
                                             languages=('en', 'nb', 'tr'))
        self.assertTrue(cancel['danger'])

    def test_a_refused_cancel_says_why_and_a_completion_saves(self):
        url = reverse('tasks:task_cancel', args=[self.task.pk])
        refused = self.client.post(f'{url}?ui=next', {'reason': ''})
        reason = next(field for tab in props_of(refused.content.decode(), 'record-form')['form']['tabs']
                      for fieldset in tab['fieldsets'] for field in fieldset['fields'] if field['name'] == 'reason')
        self.assertTrue(reason['errors'])
        self.assertNotEqual(Task.objects.get(pk=self.task.pk).status, 'cancelled')
        done = self.client.post(f"{reverse('tasks:task_complete', args=[self.task.pk])}?ui=next", {'note': 'Test: done'})
        self.assertEqual(done.status_code, 302)
        self.assertEqual(Task.objects.get(pk=self.task.pk).status, 'done')
