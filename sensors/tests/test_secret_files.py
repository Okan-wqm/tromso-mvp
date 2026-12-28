"""A connection names a broker's password file only, mqtt_... (SEC-14): the migration on rows from before, the check
sensors.W004 that names them, and what can still be done with one. The rule itself: test_schema, test_pages; the ingest's side:
sensors-ingest/src/config.rs."""
from django.core.checks import run_checks
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core import softdelete
from core.testing import MigrationTestCase
from sensors.models import Connection

from . import make_connection


def warned():
    return [found.msg for found in run_checks(databases=['default']) if found.id == 'sensors.W004']


def validated():
    with connection.cursor() as cursor:
        cursor.execute("SELECT convalidated FROM pg_constraint WHERE conname = 'chk_sensors_connection_secret_file'")
        return cursor.fetchone()[0]


class FileFromBeforeTests(MigrationTestCase):
    """The migration on rows: one that names another file is kept and named, and can be put right or deleted."""

    def migrated(self, *names):
        MigrationExecutor(connection).migrate([('sensors', '0028_rows_written_once')])
        for name in names:
            make_connection(f'Broker {name}', secret_file=name)
        before = list(Connection.objects.order_by('name').values())
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        self.assertEqual(list(Connection.objects.order_by('name').values()), before)

    def test_rows_that_hold_the_rule_leave_it_whole(self):
        self.migrated('', 'mqtt_ingest')
        self.assertTrue(validated())
        self.assertEqual(warned(), [])

    def test_a_row_that_names_another_file_is_kept_named_and_put_right_or_deleted(self):
        self.migrated('broker_a', 'broker_b', 'mqtt_ingest')
        self.assertFalse(validated())
        [said] = warned()
        self.assertIn('2 connection(s) name a secret file that does not begin with mqtt_: Broker broker_a, Broker broker_b.', said)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Connection.objects.filter(name='Broker broker_a').update(port=1883)
        Connection.objects.filter(name='Broker broker_a').update(secret_file='mqtt_a')
        gone = Connection.objects.get(name='Broker broker_b')
        gone.soft_delete(None)
        self.assertEqual(warned(), [])
        gone.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'A file name that begins with mqtt_'), transaction.atomic():
            softdelete.restore(gone, None)
