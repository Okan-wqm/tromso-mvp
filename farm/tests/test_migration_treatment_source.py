"""farm 0066 (medicine stock, slice 2; plan/medicine-stock/SPEC.md v2, 2.5, 2.7, 9.2) on a database that already holds
treatments: a bath with its typed amount and a thermal delousing. It adds where a treatment's medicine came from, who
supplied a medicine brought for it, its lots and its document, with four checks of consistency (never of presence).
Schema only, with no data step: every existing treatment reads "not recorded", meets the checks, and the migration goes
back and forward again."""
from datetime import date
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

from .. import withdrawal_gate
from ..models import Medicine, ProductionDepartment, Site, Treatment
from .test_stock import make_unit

BEFORE = [('farm', '0066_withdrawal_words_sealed')]
CHECKS = {'chk_treatments_source', 'chk_treatments_medicated_feed_source', 'chk_treatments_outside_fields',
          'chk_treatments_store_amount'}
NEW = {'medicine_source', 'outside_supplier_id', 'outside_lots', 'outside_reference'}


def rows(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


class TreatmentSourceMigrationTests(MigrationTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def leaves(self):
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def setUp(self):
        self.addCleanup(lambda: self.migrate(self.leaves()))

    def columns(self):
        with connection.cursor() as cursor:
            return {column.name for column in connection.introspection.get_table_description(cursor, 'treatments')}

    def checks(self):
        with connection.cursor() as cursor:
            return {name for name in connection.introspection.get_constraints(cursor, 'treatments') if name in CHECKS}

    def treatments(self):
        """A bath with its typed amount and a thermal delousing, written as stored (the gate opened: a fixture)."""
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        unit = make_unit('T-01', ProductionDepartment.objects.create(site=site, name='Hall A', code='HA'))
        medicine = Medicine.objects.create(name='Salmosan vet.', kind='lice', administration='bath',
                                           active_substance='azamethiphos', lice_report_code='AZAMETHIPHOS')
        with withdrawal_gate.opened('test fixture: treatments as an older release stored them'):
            bath = Treatment.objects.create(method='bath', medicine=medicine, reason='sea_lice',
                                            start_date=date(2026, 11, 2), end_date=date(2026, 11, 2),
                                            amount_value=Decimal('1.5'), amount_unit='KILO')
            thermal = Treatment.objects.create(method='thermal', reason='sea_lice', start_date=date(2026, 11, 3),
                                               end_date=date(2026, 11, 3))
            for treatment in (bath, thermal):
                treatment.units.set([unit])

    def test_existing_treatments_read_not_recorded_and_the_migration_goes_back(self):
        self.treatments()
        self.migrate(BEFORE)                    # the database as the release finds it: treatments, no source
        self.assertFalse(NEW & self.columns())
        self.assertEqual(self.checks(), set())
        self.migrate(self.leaves())
        self.assertTrue(NEW <= self.columns())
        self.assertEqual(self.checks(), CHECKS)
        self.assertEqual(rows('SELECT method, medicine_source, outside_supplier_id, outside_lots, outside_reference, '
                              'amount_value FROM treatments ORDER BY start_date'),
                         [('bath', '', None, '', '', Decimal('1.500')), ('thermal', '', None, '', '', None)])
        self.migrate(BEFORE)
        self.assertFalse(NEW & self.columns())
        self.assertEqual(rows('SELECT count(*) FROM treatments'), [(2,)])
