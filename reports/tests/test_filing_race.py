"""A record committed by somebody else while a filing is being recorded (HRP-C3): the content frozen is the one that was read, and
the filed report is listed as changed, never filed as if the record had been in it."""
from unittest import mock

from farm import withdrawal_gate
from farm.models import StockOperation

from .. import compute, due
from ..models import Report
from .test_pages import ReportPagesTestCase


class ChangeDuringTheFilingTests(ReportPagesTestCase):
    def file_while(self, report, when, change):
        """Files `report`, `change` made right after (`when` 'after') or before the figures are read."""
        real = compute.compute

        def read(current):
            if when == 'before':
                change()
            result = real(current)
            if when == 'after':
                change()
            return result
        hashed = compute.content_hash(real(Report.objects.get(pk=report.pk)).content)
        with mock.patch.object(compute, 'compute', read):
            return self.file(report, content_sha256=hashed)

    @withdrawal_gate.opened('test: a version moved straight in the database')
    def touch(self):
        """A write to a row the report reads, as another person's: its version moves (what every write does)."""
        operation = StockOperation.objects.order_by('created_at').first()
        StockOperation.objects.filter(pk=operation.pk).update(version=operation.version + 1)

    def test_a_record_changed_after_the_figures_were_read_lists_the_filed_report(self):
        self.october()
        for when in ('after', 'before'):
            with self.subTest(when):
                _response, report = self.start(period_start='2026-10-17' if when == 'after' else '2026-09-25')
                self.assertContains(self.file_while(report, when, self.touch), 'Recorded as filed.')
                self.assertEqual([one.pk for one in due.no_longer_match() if one.pk == report.pk], [report.pk])

    def test_a_filing_nothing_happened_during_is_not_listed(self):
        self.october()
        _response, report = self.start()
        self.assertContains(self.file(report), 'Recorded as filed.')
        self.assertEqual(due.no_longer_match(), [])
        report.refresh_from_db()
        self.assertEqual(report.snapshot.sources_fingerprint, compute.fingerprint(compute.compute(report).scope))
