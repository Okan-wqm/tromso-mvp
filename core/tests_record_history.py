"""The log of one record (core.audit.about: a record's History, the read page and the edit form of every tab): what every
other read of the log would give of it, with the seals of its own kind of record alone in the statement. The whole
condition is a statement for each sealed model, and the database took seconds to plan it on every page with a History, for
each person from whom some work is hidden."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from core import accountmail, audit, sealing
from core.models import AuditLog
from experiments.tests import world
from farm.models import Tank


class RecordHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        # an entry of each kind some seal filters, about each record of it, the sealed cell's own among them, and one
        # about a record nothing seals
        for seal in sealing.registry():
            if seal.filters:
                for record in sealing.unsealed(seal.model).order_by('pk')[:40]:
                    audit.entry(None, AuditLog.Action.UPDATE, record, {'Name': ['a', 'b']}).save()
        audit.entry(None, AuditLog.Action.UPDATE, cls.student, {'Name': ['a', 'b']}).save()

    def test_it_is_what_the_whole_log_says_of_each_record_for_who_may_not_see_all(self):
        records = sorted(set(AuditLog.objects.values_list('entity_type', 'entity_id')))
        hidden = 0
        with sealing.as_viewer(self.student):          # in no team of the sealed experiment, with no grant
            whole = {}
            for entity_type, pk, entry in AuditLog.objects.values_list('entity_type', 'entity_id', 'pk'):
                whole.setdefault((entity_type, pk), []).append(entry)
            for record in records:
                with self.subTest(record=record):
                    self.assertEqual(list(audit.about(*record).values_list('pk', flat=True)), whole.get(record, []))
                    hidden += record not in whole
        self.assertGreater(hidden, 3, 'the student may read every record: nothing is proved')
        self.assertGreater(len(records) - hidden, 3)

    def test_the_users_list_asks_for_the_persons_entries_alone(self):
        """When each person last set a password is three such reads in one statement: with every seal in each, the
        database planned the list for 20 to 50 s on a loaded machine."""
        with sealing.as_viewer(self.student):
            people = accountmail.with_password_set(get_user_model().objects.all())
            self.assertEqual(str(people.query).count('SELECT'), 4)

    def test_a_kind_with_several_names_and_no_record(self):
        kinds = audit.entity_types(Tank)
        with sealing.as_viewer(self.student):
            whole = list(AuditLog.objects.filter(entity_type__in=kinds).values_list('pk', flat=True))
            self.assertEqual(list(audit.about(kinds).values_list('pk', flat=True)), whole)
            self.assertLess(len(whole), sealing.unsealed(AuditLog).filter(entity_type__in=kinds).count())

    def test_its_statement_holds_the_seals_of_its_own_kind_alone(self):
        with sealing.as_viewer(self.student):
            whole = str(AuditLog.objects.filter(entity_type='unit', entity_id='x').query).count('SELECT')
            self.assertLess(str(audit.about('unit', 'x').query).count('SELECT') * 5, whole)
            # a kind no seal filters asks nothing of them
            self.assertEqual(str(audit.about('user', 'x').query).count('SELECT'), 1)
