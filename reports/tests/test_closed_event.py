"""Closing a health event Mattilsynet was told of, its normal end, does not list its notice under "The records no longer give what was
filed" (HLT-V2): what the notice says of the event is compared, not the event's row."""
from django.urls import reverse

from .. import due
from .test_told_diagnosis import TODAY, ToldDiagnosisTestCase


class ClosedEventTests(ToldDiagnosisTestCase):
    def test_closing_a_notified_event_does_not_list_its_notice_as_changed(self):
        event = self.record(diagnosis='isa', confirmation='suspected')
        report = self.tell(event)
        self.edit(event, closed_on='2026-11-05', outcome='Healed', findings='Sampled')
        self.assertEqual(due.no_longer_match(TODAY), [])
        self.assertNotContains(self.client.get(reverse('reports:report_list')), 'The records no longer give what was filed')
        # What the notice says of the event is still compared.
        self.edit(event, date='2026-10-19')
        self.assertEqual(due.no_longer_match(TODAY), [report])
