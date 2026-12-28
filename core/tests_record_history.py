"""The log of one record (core.audit.about: a record's History, the read page and the edit form of every tab): what every
other read of the log would give of it, with the seals of its own kind of record alone in the statement. The whole
condition is a statement for each sealed model, and the database took seconds to plan it on every page with a History, for
each person from whom some work is hidden."""
from django.test import TestCase

from core import audit, sealing
from core.models import AuditLog
from experiments.tests import world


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

    def test_its_statement_holds_the_seals_of_its_own_kind_alone(self):
        with sealing.as_viewer(self.student):
            whole = str(AuditLog.objects.filter(entity_type='unit', entity_id='x').query).count('SELECT')
            self.assertLess(str(audit.about('unit', 'x').query).count('SELECT') * 5, whole)
            # a kind no seal filters asks nothing of them
            self.assertEqual(str(audit.about('user', 'x').query).count('SELECT'), 1)
