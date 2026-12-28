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

from core import audit
from core.models import AuditLog
from core.testing import MigrationTestCase

from .. import services
from ..models import (
    Experiment, ExperimentGroup, Factor, GroupLevel, Level, Member, Replicate, ReplicateSystem, ReplicateUnit, Status,
)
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
        with connection.cursor() as cursor, transaction.atomic():  # the entries of the code now, its opening too, are not the case
            cursor.execute('ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_append_only')
            cursor.execute("DELETE FROM audit_log WHERE entity_id = %s", [str(self.copy.pk)])
            cursor.execute('ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_append_only')
        source = {'Copied from': f'{self.experiment.code} · XQZ source', 'Hypothesis': 'XQZ hypothesis', 'Notes': 'XQZ notes',
                  'Design': 'Factors: XQZ diet'}
        created = self.entry('create', {'Name': [None, 'A public copy'], **{label: [None, text]
                                                                           for label, text in source.items()}})
        changed = self.entry('update', {'Hypothesis': ['XQZ hypothesis', 'Ours'], 'Design': ['Factors: XQZ diet', 'Factors: Light']})
        half = self.entry('update', {'Notes': ['XQZ notes', 'XQZ notes, half rewritten'], 'Places': [None, 'XQZ low R1: T-01']})
        self.entry('update', {'Who may read it': [{'msgid': 'Team and shares, and the platform admin for support'},
                                                  {'msgid': 'Everyone who reads experiments'}]})
        later = self.entry('update', {'Hypothesis': ['Ours', 'Ours, again'], 'Places': [None, 'A R1: T-01']})
        other = self.entry('create', {'Name': [None, 'No copy'], 'Hypothesis': [None, 'XQZ hypothesis']}, self.experiment)
        self.migrate(BEFORE)
        before = self.stored()
        self.migrate(AFTER)
        after = self.stored()
        self.assertEqual({pk for pk in before if before[pk] != after[pk]}, {str(created.pk), str(changed.pk), str(half.pk)})
        self.assertEqual((after[str(later.pk)], after[str(other.pk)]), (later.changes, other.changes))
        self.assertEqual(after[str(created.pk)]['Name'], [None, 'A public copy'])
        for label, text in source.items():
            self.assertEqual(after[str(created.pk)][label], [None, {
                'sealed': [['experiments.Experiment', str(self.experiment.pk)]], 'words': text, 'else': {'msgid': NOT_SHARED}}])
        # written before the copy was opened: the source's words may still be in them, in part
        self.assertEqual([value['words'] for value in after[str(changed.pk)]['Hypothesis']], ['XQZ hypothesis', 'Ours'])
        self.assertEqual([value['words'] for value in after[str(half.pk)]['Notes']], ['XQZ notes', 'XQZ notes, half rewritten'])
        self.assertEqual(after[str(half.pk)]['Places'][1]['words'], 'XQZ low R1: T-01')
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())            # today's pages read later columns
        outside, inside = self.page(self.researcher), self.page(self.lead)
        self.assertNotIn('XQZ', outside)
        self.assertIn(NOT_SHARED, outside)
        for text in source.values():
            self.assertIn(text, inside)

    def test_the_entry_of_a_part_taken_out_is_stamped_with_the_source(self):
        with world.as_person(self.lead):
            group = self.copy.groups.first()
        entry = AuditLog.objects.create(user=self.lead, user_name=self.lead.get_username(), action='delete',
                                        entity_type='experiment group', entity_id=str(group.pk), entity_label='XQZ low',
                                        changes={}, works=[str(self.copy.pk)])       # as the code before stamped it
        own = self.experiment.groups.first()
        of_the_source = AuditLog.objects.create(user=self.lead, user_name=self.lead.get_username(), action='delete',
                                                entity_type='experiment group', entity_id=str(own.pk), entity_label='XQZ low',
                                                changes={}, works=[str(self.experiment.pk)])
        self.migrate(BEFORE)
        self.migrate(AFTER)
        works = dict(AuditLog._base_manager.values_list('pk', 'works'))
        self.assertEqual(works[entry.pk], sorted([str(self.copy.pk), str(self.experiment.pk)]))
        self.assertEqual(works[of_the_source.pk], [str(self.experiment.pk)])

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
        self.assertEqual((module.NOT_SHARED, module.COPIED_FROM, module.AUDIENCE, module.PLACES, module.STATUS),
                         (str(services.NOT_SHARED), services.COPIED_FROM, str(services.AUDIENCE), str(services.PLACES),
                          str(services.STATUS)))
        self.assertEqual((module.OPEN, module.DRAFT), (str(Experiment.Audience.OPEN.label), str(Status.DRAFT.label)))
        self.assertEqual(sorted(module.PARTS), sorted(audit.entity_type_of(model) for model in (
            Factor, Level, ExperimentGroup, GroupLevel, Replicate, ReplicateUnit, ReplicateSystem)))
