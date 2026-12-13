"""inventory 0003 and 0004, and farm 0063, on a database that already holds a ledger: receipts, a transfer between two
sites of two zones, an issue, counts and feeding. The dev database's `migrate` stopped there (2026-12-13): "cannot ALTER
TABLE "inventory_operations" because it has pending trigger events". The data step updated every operation, each row
just rewritten by the column with a sequence default, so each row's foreign keys queued a deferred check, and the column
added after it in the same migration (one transaction) was refused. A test database starts empty, so no test met it.

Every operation is placed as main read the ledger (inventory 0004's `order_existing`: a day's moves, then its counts,
each in the order typed, a second apart from the start of the day on the company's clock), every feeding record is
marked written before, and both go back."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from farm.models import ProductionDepartment, Site, Tank
from farm.tests.helpers import make_species, may_record, stock_fish

from .. import services
from ..models import StorageLocation
from .helpers import D, StoreFixtures

BEFORE = [('inventory', '0002_entry_keys'), ('farm', '0062_site_closed_on')]


def rows(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


class PlaceMigrationTests(StoreFixtures, TransactionTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def leaves(self):
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: self.migrate(self.leaves()))

    def tank(self, site, code):
        hall = ProductionDepartment.objects.create(site=site, name=f'Hall {code}', code=f'H{code}')
        unit = Tank.objects.create(name=f'Tank {code}', code=f'T-{code}', kind='tank', production_department=hall,
                                   water_type='freshwater', status='preparing', shape='rectangular',
                                   material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        stock_fish(self.user, unit, count=8000, weight='500', days_ago=20, species=self.species)
        return unit

    def columns(self, table):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, table)}

    def test_a_ledger_of_two_sites_is_placed_as_main_read_it_and_its_feeding_marked_and_both_go_back(self):
        from farm.feeding import services as feeding
        Site.objects.filter(pk=self.tromso.pk).update(timezone='Europe/London')     # another zone than the company's
        self.tromso, self.far = Site.objects.get(pk=self.tromso.pk), StorageLocation.objects.get(pk=self.far.pk)
        self.species = make_species()
        may_record(self.user, 'add_feedingrecord')
        bergen, tromso = self.tank(self.bergen, 'BG'), self.tank(self.tromso, 'TR')
        here = self.receive('500', days_ago=5)                                      # WH-1, Bergen
        there = self.receive('300', days_ago=5, location=self.far)                  # TR-1, Tromso
        lot = self.lot()
        moved = services.transfer(self.user, source=self.store, lot=lot, destination=self.far, day=self.day(4),
                                  quantity=D(200))
        issued = services.issue(self.user, location=self.store, lot=lot, day=self.day(4), quantity=D(100),
                                reason='samples')
        far_count = services.count(self.user, location=self.far, day=self.day(4), lines=[(lot, D(500))],
                                   at=time(18, 0))
        store_count = services.count(self.user, location=self.store, day=self.day(3), lines=[(lot, D(200))],
                                     at=time(18, 0))
        fed = [feeding.record_feeding(self.user, unit=unit, day=self.day(days_ago), feed=self.feed, amount_kg=D(10),
                                      ack=True) for unit, days_ago in ((bergen, 4), (tromso, 3))]
        self.migrate(BEFORE)                    # the database as the release finds it: the ledger, none of the columns
        zone = ZoneInfo(settings.COMPANY_TIME_ZONE)
        typed = {here: (5, 9), there: (5, 8), moved: (4, 10), issued: (3, 7), far_count: (4, 9), store_count: (3, 18)}
        for operation, (days_ago, hour) in typed.items():
            rows('UPDATE inventory_operations SET created_at = %s WHERE id = %s',
                 [datetime.combine(self.day(days_ago), time(hour, 0), tzinfo=zone), operation.pk])
        new = self.migrate(self.leaves())
        # on its day, the moves, then the counts, each in the order typed (the issue typed the next morning after the
        # transfer, the count of TR-1 typed before both): a second apart from the company clock's midnight
        placed = {here: (5, 2, 2), there: (5, 1, 1), moved: (4, 1, 3), issued: (4, 2, 4), far_count: (4, 3, 5),
                  store_count: (3, 1, 6)}
        Operation = new.get_model('inventory', 'InventoryOperation')
        for operation, (days_ago, rank, entered) in placed.items():
            with self.subTest(operation=operation.kind, day=days_ago):
                self.assertEqual(Operation._base_manager.filter(pk=operation.pk).values_list(
                    'ordered_at', 'entered', 'time_given', 'legacy', 'placed_by', 'replaces').get(),
                    (datetime.combine(self.day(days_ago), time(0), tzinfo=zone) + timedelta(seconds=rank), entered,
                     False, True, None, None))
        self.assertEqual(rows('SELECT last_value, is_called FROM inventory_operations_entered_seq'), [(7, False)])
        Record = new.get_model('farm', 'FeedingRecord')
        self.assertEqual(sorted(Record._base_manager.filter(pk__in=[record.pk for record in fed]).values_list(
            'legacy', 'placed_by', 'replaces')), [(True, None, None), (True, None, None)])
        self.migrate(BEFORE)
        self.assertFalse({'ordered_at', 'entered', 'time_given', 'placed_by', 'legacy', 'replaces_id'}
                         & self.columns('inventory_operations'))
        self.assertFalse({'placed_by', 'legacy', 'replaces_id'} & self.columns('feeding_records'))
        self.assertEqual(rows('SELECT count(*) FROM inventory_operations'), [(6,)])
