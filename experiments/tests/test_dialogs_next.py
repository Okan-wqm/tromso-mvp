"""An experiment's Start and Copy, and the lead's Sharing page, in the new look, on THE test world (world(), clock at
MOMENT): Start and Copy opened as a page and drawn by the record-form island from the same form, view and address as the
classic dialog (core/dialogs.py, experiments/dialogs.py); Sharing drawn as plates of the classic page's own parts
(experiments/experiment_sharing_next.html). Each says everything its classic page says in three languages
(core.pagesays) and opens no classic dialog; Start says what is wrong with the design as the edit page does; a copy and a
share made through the new pages are made."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.island_props import keep
from core.pagesays import unsaid
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock, database_now

from ..models import Experiment, ExperimentShare


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class ExperimentDialogsNextTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.trial = Experiment.objects.get(name='Test diet trial')

    def test_start_says_everything_the_classic_dialog_says_and_what_is_wrong_with_the_design(self):
        props = self.assert_dialog_says_all('experiment-start', reverse('experiments:experiment_start', args=[self.trial.pk]))
        self.assertTrue(any(block['kind'] == 'notices' for block in props['intro']))

    def test_copy_says_everything_the_classic_dialog_says_and_copies(self):
        url = reverse('experiments:experiment_copy', args=[self.trial.pk])
        props = self.assert_dialog_says_all('experiment-copy', url)
        token = next(field['value'] for field in props['form']['hidden'] if field['name'] == 'token')
        before = Experiment.objects.count()
        made = self.client.post(f'{url}?ui=next', {'token': token, 'name': 'Test diet trial again', 'kind': 'experiment',
                                                   'starts_on': ''})
        self.assertEqual(made.status_code, 302)
        self.assertEqual(Experiment.objects.count(), before + 1)

    def test_sharing_is_drawn_as_plates_saying_everything_the_classic_page_says(self):
        url = reverse('experiments:experiment_sharing', args=[self.trial.pk])
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                old, new = self.dialog_pages(url, language=language)
                main = new.split('<main', 1)[1].split('</main>', 1)[0]
                self.assertIn('class="ui-plates"', main)
                self.assertNotIn('data-modal', main)
                self.assertEqual(unsaid(old, {}, new_html=new), [])
                if language in ('en', 'nb'):
                    keep(f'dialog-experiment-sharing-{language}',
                         {'html': f'<main class="content" id="content">{main.split(">", 1)[1]}</main>'})
        role = Group.objects.get(name='Test role')
        # a share's end is judged by the database's clock, which the world's held clock does not move
        until = (database_now().date() + timedelta(days=30)).strftime('%d.%m.%Y')
        shared = self.client.post(f'{url}?ui=next', {'role': role.pk, 'parts': ['design'], 'until': until,
                                                     'reason': 'Test review'})
        self.assertRedirects(shared, url, fetch_redirect_response=False)
        self.assertTrue(ExperimentShare.objects.filter(experiment=self.trial, group=role).exists())
