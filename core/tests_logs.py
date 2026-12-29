"""What the server's own logs keep of a statement the database refused or was slow at, and of the link in an account's mail
(SEC-7): the error, never the values; that a link was opened, never which. The database's log is deploy/compose.yml's settings, tried on the go-live stack (deploy/ci/stack.sh); the web server's, the
jobs' and the alarm worker's is the formatter here."""
import io
import logging
import re
import string
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.logs import LINK, Dated

from .tests_mail_settings import run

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


class OneTimeLinkTests(TestCase):
    """The key of an invitation or a reset link opens the account until it is used or runs out. A mail program that takes the
    character after the address into it, or a hand that types it, asks for a page that is not there, and that is logged."""
    KEY = 'cx1abc-0123456789abcdef0123456789abcdef'

    def written(self, message, *args, exc_info=None):
        return Dated().format(logging.LogRecord('django.request', logging.WARNING, __file__, 1, message, args, exc_info))

    def assert_unsaid(self, line):
        for part in (self.KEY, self.KEY[:10], self.KEY[-10:]):
            self.assertNotIn(part, line)

    def test_a_request_for_the_link_leaves_no_key_whatever_stands_around_it(self):
        after = ['', '/', *(f'{slash}{sign}' for sign in f'{string.punctuation} \n\tø' for slash in ('', '/')), '/%29', '%22/', '/x/y/']
        asked = [f'/accounts/reset/MQ/{self.KEY}{end}' for end in after]
        asked += [f'{start}MQ/{self.KEY}/' for start in ('//accounts/reset/', '/accounts//reset/', '/accounts/reset//', '/x/accounts/reset/',
                                                         '/Accounts/Reset/', '/ACCOUNTS/RESET/', '/accounts/reset/ /', '/accounts/reset')]
        heard = logging.StreamHandler(io.StringIO())
        heard.setFormatter(Dated())
        logger = logging.getLogger('django.request')
        logger.addHandler(heard)
        self.addCleanup(logger.removeHandler, heard)
        answers = [self.client.get('/', PATH_INFO=path.encode().decode('latin-1')).status_code for path in asked]
        lines = heard.stream.getvalue().splitlines()
        self.assertEqual(len(lines), answers.count(404))    # the link itself, or one sent on to it, is no fault
        self.assertGreater(len(lines), 40)
        for line in lines:
            self.assertRegex(line, r'(?i) WARNING django\.request: Not Found: \S*accounts/+reset')
            self.assert_unsaid(line)

    def test_a_line_that_quotes_the_address_as_it_was_sent_leaves_no_key(self):
        for start in ('/accounts/reset/', '/accounts%2Freset%2f', '/%61ccounts/r%65set/', '/%2561ccounts/reset/', '\\accounts\\reset\\'):
            for line in (f'Error handling request GET {start}MQ/{self.KEY}/?next=/', f"Invalid HTTP request line: 'GET {start}MQ {self.KEY} x'",
                         f'Referer checking failed - https://farm.example{start}MQ/{self.KEY}/ does not match any trusted origins.'):
                with self.subTest(line=line):
                    self.assert_unsaid(self.written('%s', line))

    def test_an_errors_own_words_leave_no_key(self):
        try:
            raise ValueError(reverse('password_reset_confirm', args=['MQ', self.KEY]) + ' is not a page\nand this stays')
        except ValueError:
            line = self.written('Internal Server Error: %s', '/x/', exc_info=sys.exc_info())
        self.assert_unsaid(line)
        self.assertIn('Internal Server Error: /x/', line)
        self.assertIn('and this stays', line)

    def test_the_beginning_is_the_links_own_and_any_other_address_is_logged_whole(self):
        self.assertTrue(reverse('password_reset_confirm', args=['MQ', self.KEY]).startswith(f'/{LINK[0]}/{LINK[1]}/'))
        for path in ('/sites/1/)', '/accounts/password_reset/x', reverse('password_reset')):
            self.assertTrue(self.written('Not Found: %s', path).endswith(f'Not Found: {path}'))

    def test_the_web_servers_own_errors_are_written_so_too(self):
        """gunicorn's own logger, set up as the server sets it up (deploy/web/gunicorn.conf.py)."""
        done = run(['-c', f"""
import runpy
from gunicorn.config import Config
settings = Config()
settings.set('errorlog', '-')
settings.set('logger_class', runpy.run_path('deploy/web/gunicorn.conf.py')['logger_class'])
log = settings.logger_class(settings)
log.info('Listening at: %s', '/sites/')
log.warning('Invalid request from ip=10.0.0.1: /accounts/reset/MQ/{self.KEY}/)')
"""])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stderr, r'\[INFO\] Listening at: /sites/\n')
        self.assertIn('[WARNING] Invalid request from ip=10.0.0.1: /accounts/reset', done.stderr)
        self.assert_unsaid(done.stderr)


class DatabaseLogTests(SimpleTestCase):
    def test_the_farms_database_logs_no_statement_and_counts_the_slow_ones(self):
        compose = (BASE / 'deploy' / 'compose.yml').read_text(encoding='utf-8')
        given = dict(re.findall(r'^      - ([\w.]+)=(.+)$', compose, re.M))
        self.assertEqual((given['log_min_error_statement'], given['log_error_verbosity']), ('panic', 'terse'))
        self.assertIn('pg_stat_statements', given['shared_preload_libraries'].split(','))
        self.assertEqual(given['pg_stat_statements.track_utility'], 'off')              # a utility statement keeps its values
        for name in ('log_statement', 'log_min_duration_statement', 'log_min_duration_sample', 'log_parameter_max_length'):
            self.assertNotIn(name, given)
