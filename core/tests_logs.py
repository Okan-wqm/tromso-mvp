"""What the server's own logs keep of a statement the database refused or was slow at (SEC-7): the error, never the values.
The database's log is deploy/compose.yml's settings, tried on the go-live stack (deploy/ci/stack.sh); the web server's, the
jobs' and the alarm worker's is the formatter here."""
import logging
import re
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase

from core.logs import Dated

BASE = Path(settings.BASE_DIR)


class OwnLogTests(TestCase):
    def logged(self, act):
        try:
            with transaction.atomic():
                act()
        except Exception:                                                   # noqa: BLE001 - whatever it was, as logged
            record = logging.LogRecord('django.request', logging.ERROR, __file__, 1, 'Internal Server Error: %s', ('/x/',),
                                       sys.exc_info())
            return Dated().format(record)
        self.fail('nothing was refused')

    def test_a_refused_row_is_logged_by_its_error_without_its_values(self):
        people = get_user_model().objects
        people.create_user('ola', 'canary.person@example.com', 'x')
        typed = 'canary\nperson'                        # a traceback shows the lines of the code: none of them holds it
        for act, words in ((lambda: people.create(username='ola', email=typed), 'duplicate key value'),
                           (lambda: people.create(username='kari', first_name=typed, email=None), 'null value in column')):
            text = self.logged(act)
            self.assertIn(words, text)
            self.assertIn('Traceback', text)
            self.assertIn(IntegrityError.__name__, text)
            for value in ('anary', 'Failing row', 'Key (', '(ola)'):
                self.assertNotIn(value, text)

    def test_any_other_error_is_logged_whole(self):
        def act():
            raise ValueError('first line\nsecond line')
        self.assertIn('second line', self.logged(act))

    def test_every_logger_of_the_server_writes_so(self):
        self.assertEqual(settings.LOGGING['formatters'], {'dated': {'()': 'core.logs.Dated'}})
        self.assertEqual({name: each['formatter'] for name, each in settings.LOGGING['handlers'].items()}, {'stderr': 'dated'})


class DatabaseLogTests(SimpleTestCase):
    def test_the_farms_database_logs_no_statement_and_counts_the_slow_ones(self):
        compose = (BASE / 'deploy' / 'compose.yml').read_text(encoding='utf-8')
        given = dict(re.findall(r'^      - ([\w.]+)=(.+)$', compose, re.M))
        self.assertEqual((given['log_min_error_statement'], given['log_error_verbosity']), ('panic', 'terse'))
        self.assertIn('pg_stat_statements', given['shared_preload_libraries'].split(','))
        self.assertEqual(given['pg_stat_statements.track_utility'], 'off')              # a utility statement keeps its values
        for name in ('log_statement', 'log_min_duration_statement', 'log_min_duration_sample', 'log_parameter_max_length'):
            self.assertNotIn(name, given)
