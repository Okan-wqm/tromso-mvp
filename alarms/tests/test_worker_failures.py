"""The alarm worker's failures on the Alarms page's worker panel, in both looks (XCK-11 of the cross-check of 2026-12-27:
stored and shown nowhere): how many passes failed whole in a row, and the last error, without any secret or value in it."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ..models import AlarmWorkerStatus, WorkerState
from ..watch import error_said
from . import AlarmsCase
from .test_worker import make


class ErrorSaidTests(SimpleTestCase):
    def test_no_secret_and_no_value_is_in_what_is_said(self):
        for text, said in (
                ('ValueError: bad pass', 'ValueError: bad pass'),
                ('OperationalError: connection to amqp://ingest:s3cr3t@broker:5672/x failed',
                 'OperationalError: connection to amqp://… failed'),
                ('ConnectionError: https://push.invalid/ping/0b1f2c3d is not reached',
                 'ConnectionError: https://… is not reached'),
                ('RuntimeError: ingest:s3cr3t@broker refused', 'RuntimeError: … refused'),
                ('RuntimeError: MQTT sign-in, user=ingest password=two words', 'RuntimeError: MQTT sign-in, user=ingest password…'),
                ('RuntimeError: Authorization: Bearer abc.def', 'RuntimeError: Authorization…'),
                ("RuntimeError: {'api_key': 'abc'}", "RuntimeError: {'api_key…"),
                ('TypeError: 0f8e7d6c5b4a39281706 is no key', 'TypeError: … is no key'),
                # a value of a row: a name somebody may not see
                ('IntegrityError: duplicate key value violates unique constraint "uq_x"\nDETAIL:  Key (name)=(Tank 7) exists.',
                 'IntegrityError: duplicate key value violates unique constraint …'),
                ("DataError: invalid input syntax for type uuid: 'Tank 7'", 'DataError: invalid input syntax for type uuid: …'),
                ('', '')):
            with self.subTest(text=text):
                self.assertEqual(error_said(text), said)
                self.assertEqual(error_said(said), said)                  # said again it stays the same

    def test_a_secret_this_deployment_holds_is_in_no_error_whatever_stands_beside_it(self):
        with override_settings(ALARM_WORKER={**settings.ALARM_WORKER, 'deadman_url': 'https://dead-man.invalid/tok'},
                               SECRET_KEY='very secret'):
            password = settings.DATABASES['default']['PASSWORD']
            self.assertEqual(error_said(f'E: signs in as {password}, then very secret'), 'E: signs in as …, then …')


class PanelTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))

    def panel(self, **fields):
        now = timezone.now()
        AlarmWorkerStatus.objects.update_or_create(name='alarms', defaults={
            'state': WorkerState.RUNNING, 'stale_after_seconds': 60, 'started_at': now, 'heartbeat_at': now,
            'last_pass_at': now, 'last_ok_pass_at': now, 'last_send_at': now, 'consecutive_failures': 0, 'last_error': '',
            **fields})
        said = []
        for look in ('classic', 'next'):
            page = self.client.get(reverse('alarms:alarm_list'), {'ui': look}).content.decode()
            said.append([page.partition(f'<dt>{name}</dt><dd>')[2].partition('</dd>')[0]
                         for name in ('Failures in a row', 'Last error')])
        self.assertEqual(said[0], said[1])
        return said[0]

    def test_the_panel_says_how_many_passes_failed_in_a_row_and_the_last_error(self):
        self.assertEqual(self.panel(), ['0', '—'])
        self.assertEqual(self.panel(consecutive_failures=3, last_error='E: https://a:b@c/d <b>'),
                         ['3', 'E: https://… &lt;b&gt;'])
        self.assertEqual(self.panel(last_error='ValueError: bad pass'),       # over: never read as one of now
                         ['0', 'ValueError: bad pass · over: a pass has finished since'])

    def test_the_worker_writes_no_secret_on_its_row(self):
        made = make(1, run_pass=lambda **kwargs: 1 / 0)
        with self.assertLogs('alarms.worker', 'ERROR'):
            made.run()
        self.assertEqual(AlarmWorkerStatus.objects.get().last_error, 'ZeroDivisionError: division by zero')

        def fails(**kwargs):
            raise RuntimeError('push: token=abc')
        made = make(1, run_pass=fails)
        with self.assertLogs('alarms.worker', 'ERROR'):
            made.run()
        self.assertEqual(AlarmWorkerStatus.objects.get().last_error, 'RuntimeError: push: token…')
