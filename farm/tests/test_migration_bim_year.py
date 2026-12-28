"""Migration farm/0083 (the BIM guide the starting handling rules cite is of 2022, FAC-C1) through the migration executor on a
database that holds the rules: the notes left as 0017 wrote them name the year right, one the farm changed is left alone, no
hour moves, and it goes back."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE, AFTER = [('farm', '0082_names_whatever_their_case')], [('farm', '0083_bim_guide_of_2022')]


class BimYearMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def rules(self, apps):
        return {rule.kind: rule for rule in apps.get_model('farm', 'HandlingRule').objects.filter(species__isnull=True)}

    def test_the_seeded_notes_name_2022_and_the_farms_own_words_stay(self):
        before = self.rules(self.old)
        self.assertEqual({kind: note.note.count('BIM (2024') for kind, note in before.items()},
                         {'harvest': 1, 'transport': 1, 'grading': 1, 'treatment': 1})
        own = before['grading'].note + ' Our vet agrees.'
        self.old.get_model('farm', 'HandlingRule').objects.filter(pk=before['grading'].pk).update(note=own)

        after = self.rules(self.migrate(AFTER))
        self.assertEqual({kind: 'BIM (2022' in rule.note for kind, rule in after.items()},
                         {'harvest': True, 'transport': True, 'grading': False, 'treatment': True})
        self.assertEqual(after['grading'].note, own)
        self.assertIn('RSPCA (2024)', after['treatment'].note)                    # the other sources' years are right
        for kind, rule in after.items():
            with self.subTest(kind=kind):
                self.assertEqual((rule.min_fasting_hours, rule.max_fasting_hours, rule.version),
                                 (before[kind].min_fasting_hours, before[kind].max_fasting_hours, before[kind].version))
        self.assertEqual({kind: rule.note for kind, rule in self.rules(self.migrate(BEFORE)).items()},
                         {**{kind: rule.note for kind, rule in before.items()}, 'grading': own})
