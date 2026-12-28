"""A correction has no deadline of its own (HRP-11): the report was filed, in time or late, and its correction is neither overdue
nor late. A correction recorded before this keeps what it recorded."""
from datetime import date

from django.urls import reverse

from core.models import AuditLog

from .. import services
from ..models import Report
from .test_pages import ReportPagesTestCase

OF = 'Correction of a report filed on 03.11.2026'


class CorrectionDeadlineTests(ReportPagesTestCase):          # the clock is held at 11 November; October was due 7 November
    def setUp(self):
        super().setUp()
        self.october()
        _response, self.report_ = self.start()
        self.file(self.report_)                                       # on 3 November, in time
        self.correction = services.start_correction(self.user, self.report_)

    def test_a_draft_of_one_is_not_overdue(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:report_detail', args=[self.correction.pk]), {'ui': look})
            self.assertEqual((page.context['deadline'], page.context['overdue']), (None, False))
            self.assertContains(page, OF)
            self.assertNotContains(page, 'Overdue')
            listed = self.client.get(reverse('reports:report_list'), {'ui': look, 'status': 'draft', 'kind': 'smolt'})
            self.assertContains(listed, OF)
            self.assertNotContains(listed, 'Overdue')

    def test_a_filed_one_is_not_late_and_the_first_filing_keeps_what_it_was(self):
        self.assertContains(self.file(self.correction, submitted_at='2026-11-10T09:30', reference='AR-2'), 'Recorded as filed.')
        self.correction.refresh_from_db()
        self.assertEqual((self.correction.deadline_on, self.correction.filed_late, self.correction.days_late), (None, None, 0))
        logged = AuditLog.objects.filter(entity_type='regulatory report', entity_id=str(self.correction.pk),
                                         action='update').latest('created_at').changes
        self.assertNotIn('Filed late', logged)
        self.assertNotIn('Deadline', logged)
        first = Report.objects.get(pk=self.report_.pk)
        self.assertEqual((first.deadline_on, first.filed_late), (date(2026, 11, 7), False))
        self.assertReportsAddUp()

    def test_one_recorded_as_late_before_keeps_it(self):
        old = Report(kind='smolt', deadline_on=date(2026, 11, 7), corrects=self.report_, submitted_at=self.report_.created_at)
        self.assertEqual(old.deadline, date(2026, 11, 7))
