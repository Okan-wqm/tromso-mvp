"""Migration experiments/0016 (EXP-5's stored half) through the migration executor on a database that holds rows: the log of
a copy made before it holds its confidential source's name, hypothesis, notes and design as plain text, in the creation
entry and as the first values of the changes after it. Read through the pages as a person outside the source and as its
lead; an experiment that is no copy, and the entries the code writes now, are left as they are."""
import importlib
import json

from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from core.models import AuditLog
from core.testing import MigrationTestCase

from .. import services
from ..models import Experiment, Member
from . import world

BEFORE = [('experiments', '0015_number_taken_message')]
AFTER = [('experiments', '0016_copied_words_sealed')]
NOT_SHARED = 'It was copied from an experiment that is not shared with you.'


class CopiedWordsMigrationTests(MigrationTestCase):

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        world.build_open(self)
        world.build_sealed(self, mixed=False)
        with world.as_person(self.lead):
            self.copy = services.copy(self.lead, self.experiment, 'A public copy')
            Member.objects.create(experiment=self.copy, user=self.lead, role='lead')
            services.set_audience(self.lead, Experiment.objects.get(pk=self.copy.pk), 'open')

    def entry(self, action, changes, entity=None):
        """An entry as the code before wrote it: plain text."""
        return AuditLog.objects.create(
            user=self.lead, user_name=self.lead.get_username(), action=action, entity_type='experiment',
            entity_id=str((entity or self.copy).pk), entity_label='old entry', changes=changes)

    def stored(self):
        return {str(pk): changes for pk, changes in AuditLog._base_manager.values_list('pk', 'changes')}

    def page(self, user):
        client = Client()
        client.force_login(user)
        response = client.get(reverse('core:activity_log'), {'type': 'experiment'})
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_sources_words_in_a_copys_log_are_sealed_with_the_source(self):
        with connection.cursor() as cursor, transaction.atomic():            # the entries of the code now are not the case
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
            cursor.execute("DELETE FROM audit_log WHERE entity_id = %s AND action = 'create'", [str(self.copy.pk)])
            cursor.execute('ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_append_only')
        source = {'Copied from': f'{self.experiment.code} · XQZ source', 'Hypothesis': 'XQZ hypothesis', 'Notes': 'XQZ notes',
                  'Design': 'Factors: XQZ diet'}
        created = self.entry('create', {'Name': [None, 'A public copy'], **{label: [None, text]
                                                                           for label, text in source.items()}})
        changed = self.entry('update', {'Hypothesis': ['XQZ hypothesis', 'Ours'], 'Design': ['Factors: XQZ diet', 'Factors: Light']})
        later = self.entry('update', {'Hypothesis': ['Ours', 'Ours, again']})
        other = self.entry('create', {'Name': [None, 'No copy'], 'Hypothesis': [None, 'XQZ hypothesis']}, self.experiment)
        self.migrate(BEFORE)
        before = self.stored()
        self.migrate(AFTER)
        after = self.stored()
        self.assertEqual({pk for pk in before if before[pk] != after[pk]}, {str(created.pk), str(changed.pk)})
        self.assertEqual((after[str(later.pk)], after[str(other.pk)]), (later.changes, other.changes))
        self.assertEqual(after[str(created.pk)]['Name'], [None, 'A public copy'])
        for label, text in source.items():
            self.assertEqual(after[str(created.pk)][label], [None, {
                'sealed': [['experiments.Experiment', str(self.experiment.pk)]], 'words': text, 'else': {'msgid': NOT_SHARED}}])
        self.assertEqual(after[str(changed.pk)]['Hypothesis'][1], 'Ours')
        self.assertEqual(after[str(changed.pk)]['Hypothesis'][0]['words'], 'XQZ hypothesis')
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())            # today's pages read later columns
        outside, inside = self.page(self.researcher), self.page(self.lead)
        self.assertNotIn('XQZ', outside)
        self.assertIn(NOT_SHARED, outside)
        for text in source.values():
            self.assertIn(text, inside)

    def test_a_second_run_and_the_entries_the_code_writes_now_change_nothing(self):
        before = self.stored()
        self.assertIn('sealed', json.dumps(before))
        self.migrate(BEFORE)
        self.migrate(AFTER)
        self.assertEqual(self.stored(), before)

    def test_the_log_is_append_only_after_it_whatever_a_run_before_left(self):
        entry = self.entry('update', {})
        self.migrate(BEFORE)
        with connection.cursor() as cursor:                        # a run stopped after its updates, before the trigger
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
        self.migrate(AFTER)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE audit_log SET entity_label = 'edited' WHERE id = %s", [entry.pk])

    def test_the_migration_says_the_words_the_catalogs_hold(self):
        module = importlib.import_module('experiments.migrations.0016_copied_words_sealed')
        self.assertEqual((module.NOT_SHARED, module.COPIED_FROM), (str(services.NOT_SHARED), services.COPIED_FROM))
