"""Migration farm/0066 (core-fixes-6a-2 B1, 12c-G2's stored half) through the migration executor on a database that holds
rows. Before it, a withdrawal's words were stored in the activity log as their writer saw them, as plain text: an entry
written by X's member named X's course ("Salmosan vet., bath from … to …") and the cell's tank, and every person with the
activity log's right, or who may edit the record, read it. 0066 seals each such value with the records it is about,
found through the acknowledgements stored beside it (their course or medicated feeding, a fast's feeding): read after
it, the words are shown to whoever may read every one of those records, and otherwise the entry says that they name
confidential work. A value whose records cannot be found is sealed as unknown (hidden from whoever has any work hidden).

From 0065, as a farm's release finds it, in MovedOutOfACellTests' world (X's course holds X's fish, 50 of which were
moved out of the running cell into T-01 today): X's member destroyed one of them, and an entry of the code before
(plain words) stands about that operation; a medicine's entry about a shortened withdrawal with its acknowledgement;
and a species' entry with no acknowledgement at all. Read through the pages as the person outside X and as X's
member."""

import importlib
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, SimpleTestCase
from django.urls import reverse

from core import audit, sealing
from core.models import AuditLog
from core.testing import MigrationTestCase
from experiments.models import Member
from experiments.tests import world
from farm.handling import check
from farm.models import HarvestRecord, Species, StockOperation, WithdrawalAcknowledgement
from farm.stock import services as stock_services

from .helpers import going_on

BEFORE = [('farm', '0065_harvest_purpose')]
AFTER = [('farm', '0066_withdrawal_words_sealed')]
SEALED = 'These warnings name confidential work that is not shared with you.'


class WithdrawalWordsMigrationTests(MigrationTestCase):

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        world.build_open(self)
        world.build_sealed(self)
        self.cell_tank = self.sealed_tanks[0]
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        self.outsider = world.person('outsider', *rights)
        self.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=self.experiment, user=self.member)
        going_on(stock_services.record_transfer, self.boss, source=self.cell_tank, batch=self.sealed_batch, day=self.today,
                 legs=[(self.open_tank, 50)], reason='density',
                 handling_ack=check.assess('transport', self.cell_tank, self.today, self.sealed_batch).fingerprint)
        with world.as_person(self.member):
            assessment = check.assess('harvest', self.open_tank, self.today, self.sealed_batch)
            self.operation = stock_services.record_harvest(
                self.member, unit=self.open_tank, batch=self.sealed_batch, day=self.today, count=1,
                measured_weight_kg=Decimal(1), facility=self.facility, purpose='destruction',
                handling_ack=assessment.fingerprint)
            with audit.source_language():
                self.said = ' '.join(assessment.messages())          # what the code before stored, as X's member saw it
        self.assertIn(self.medicine.name, self.said)
        self.assertIn(self.cell_tank.code, self.said)
        self.species = Species.objects.get(pk=self.salmon.pk)

    def old_entry(self, record, label, text):
        """An entry as the code before wrote it: the warnings as one plain text."""
        return AuditLog.objects.create(
            user=self.member, user_name=self.member.get_username(), action=AuditLog.Action.UPDATE,
            entity_type=audit.entity_type_of(type(record)), entity_id=str(record.pk), entity_label=f'old {label}',
            changes={label: [None, text]}, severity=AuditLog.Severity.CRITICAL)

    def page(self, user, route, *args, **query):
        client = Client(raise_request_exception=False)
        client.force_login(user)
        response = client.get(reverse(route, args=args), query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_old_entries_are_sealed_with_the_records_they_name(self):
        operation = StockOperation.all_objects.get(pk=self.operation.pk)
        self.assertTrue(HarvestRecord.all_objects.filter(operation=operation, purpose='destruction').exists())
        on_operation = self.old_entry(operation, 'Handling warnings acknowledged', self.said)
        course = f'treatment:{self.treatment.pk}'
        with sealing.system('a test: an acknowledgement as the code before stored it'):
            WithdrawalAcknowledgement.objects.create(
                created_by=self.member, record_type=audit.entity_type_of(type(self.medicine)),
                record_id=str(self.medicine.pk), record_label=str(self.medicine), warning='released',
                batch=self.sealed_batch, source=course, until=None, approximate=False, reason=self.said[:500])
        on_medicine = self.old_entry(self.medicine, 'Withdrawal warnings acknowledged', self.said)
        on_species = self.old_entry(self.species, 'Withdrawal warnings acknowledged', self.said)
        entries = AuditLog._base_manager.count()

        self.migrate(BEFORE)
        self.migrate(AFTER)
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())        # today's pages read later columns

        self.assertEqual(AuditLog._base_manager.count(), entries)                    # nothing added, nothing removed
        for entry in (on_operation, on_medicine, on_species):
            with self.subTest(entry=entry.entity_label):
                stored = AuditLog._base_manager.get(pk=entry.pk).changes
                self.assertEqual(list(stored), list(entry.changes))
                self.assertIn(self.said, str(stored))                                 # the words are kept, sealed
        outside = self.page(self.outsider, 'core:activity_log', severity='critical')
        self.assertIn('old Handling warnings acknowledged', outside)
        self.assertIn(SEALED, outside)
        for hidden in (self.medicine.name, self.cell_tank.code):
            self.assertNotIn(hidden, outside)
        inside = self.page(self.member, 'core:activity_log', severity='critical')
        self.assertIn(self.said[:60], inside)
        for route, record in (('farm:medicine_edit', self.medicine), ('farm:species_edit', self.species)):
            with self.subTest(history=route):
                outside = self.page(self.outsider, route, record.pk)
                self.assertIn(SEALED, outside)
                self.assertNotIn(self.cell_tank.code, outside)
                self.assertIn(self.cell_tank.code, self.page(self.member, route, record.pk))

    def test_the_entries_the_code_writes_now_are_left_as_they_are(self):
        before = list(AuditLog._base_manager.order_by('pk').values_list('pk', 'changes'))
        self.migrate(BEFORE)
        self.migrate(AFTER)
        self.assertEqual(list(AuditLog._base_manager.order_by('pk').values_list('pk', 'changes')), before)


class SealedWordsTests(SimpleTestCase):
    def test_the_migration_says_the_words_the_catalogs_hold(self):
        """The migration keeps its words as a literal (a migration never changes with the code); the code marks the same
        words for the catalogs, so a reader in Norwegian or Turkish reads them in their language."""
        from farm.health import withdrawal
        module = importlib.import_module('farm.migrations.0066_withdrawal_words_sealed')
        self.assertEqual(getattr(module, 'SEALED_WORDS', None), withdrawal.SEALED_WARNINGS)
        self.assertEqual(SEALED, withdrawal.SEALED_WARNINGS)


class TriggerSetBackTests(MigrationTestCase):
    """A run of farm 0066 stopped between its updates and setting the log's trigger back left the log open to edits; the
    migration was not recorded as applied, and running it again found nothing left to seal and returned at once. It
    sets the trigger back on every run, whatever it finds."""

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.addCleanup(self.enable)

    @staticmethod
    def enable():
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_append_only')

    def test_the_log_is_append_only_after_it_whatever_a_run_before_left(self):
        entry = AuditLog.objects.create(user_name='system', action=AuditLog.Action.UPDATE, entity_type='species',
                                        entity_id='1', entity_label='a row', changes={})
        self.migrate(BEFORE)
        with connection.cursor() as cursor:                    # a run stopped after its updates, before the trigger
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
        self.migrate(AFTER)
        from django.db import DatabaseError, transaction
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE audit_log SET entity_label = 'edited' WHERE id = %s", [entry.pk])
        self.assertEqual(AuditLog._base_manager.get(pk=entry.pk).entity_label, 'a row')
