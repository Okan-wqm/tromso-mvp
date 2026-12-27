"""A notice of a health event that was voided (HRP-14), as a notice of a voided escape: it is not ready, the page of a filed
one says what changed, and its correction, which is how the authority is told so, can be filed. A notice of a live event
reads as it did."""
from django.urls import reverse

from core.models import AuditLog
from farm.stock import services
from farm.tests.helpers import role

from .. import compute, due
from ..models import Report
from .helpers import day
from .test_notices import EscapeNoticeTests, NoticeTestCase

EVENT_VOIDED = 'The health event was voided: the health records no longer say it happened.'
ESCAPE_VOIDED = 'The escape was voided: the stock no longer says these fish escaped.'
GAVE = 'The records still give what was filed.'


class VoidedHealthEventTests(NoticeTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Health', 'view_healthevent', 'delete_healthevent'))

    def void(self, event=None):
        event = event or self.event
        response = self.client.post(reverse('farm:healthevent_void', args=[event.pk]), {'reason': 'Wrong cage'})
        self.assertEqual(response.status_code, 302)

    def correction(self, report):
        self.client.post(reverse('reports:report_correct', args=[report.pk]))
        return Report.objects.get(corrects=report)

    def test_a_notice_of_a_voided_event_is_not_ready(self):
        _response, report = self.notice()
        self.assertEqual(compute.compute(report).problems, [])
        self.void()
        self.assertEqual(compute.compute(report).problems, [EVENT_VOIDED])
        self.assertContains(self.client.get(reverse('reports:report_detail', args=[report.pk])), EVENT_VOIDED)
        self.assertContains(self.file(report), 'It is not ready:')
        self.assertIsNone(Report.objects.get(pk=report.pk).submitted_at)

    def test_a_welfare_notice_of_one_neither(self):
        _response, report = self.notice(kind='welfare')
        self.void()
        self.assertEqual(compute.compute(report).problems, [EVENT_VOIDED])

    def test_the_page_of_a_filed_one_says_that_the_event_was_voided(self):
        _response, report = self.notice()
        self.file(report)
        address = reverse('reports:report_detail', args=[report.pk])
        self.assertContains(self.client.get(address), GAVE)
        frozen = report.snapshot.content
        self.assertNotIn('voided', frozen['health_event'])           # a live event's content is what it always was
        self.void()
        for look in ('classic', 'next'):
            page = self.client.get(address, {'ui': look})
            self.assertNotContains(page, GAVE)
            self.assertContains(page, 'The records no longer give what was filed: a correction is needed.')
            self.assertContains(page, 'Health event · Voided')
        self.assertEqual(page.context['differences']['figures'], [('/health_event/voided', None, True)])
        self.assertEqual(due.no_longer_match(), [report])
        report.snapshot.refresh_from_db()
        self.assertEqual(report.snapshot.content, frozen)            # what was filed stays

    def test_the_correction_that_tells_the_authority_so_can_be_filed(self):
        _response, report = self.notice()
        self.file(report)
        self.void()
        correction = self.correction(report)
        result = compute.compute(correction)
        self.assertEqual((result.problems, result.warnings), ([], [EVENT_VOIDED]))
        self.assertContains(self.file(correction), 'Recorded as filed.')
        self.assertEqual(due.no_longer_match(), [])
        logged = AuditLog.objects.filter(entity_type='regulatory report', entity_id=str(correction.pk),
                                         action='update').latest('created_at')
        self.assertNotIn('Not ready when filed', logged.changes)


class VoidedEscapeTests(EscapeNoticeTests):
    def test_the_correction_of_a_voided_escape_can_be_filed_and_a_first_notice_cannot(self):
        _response, report = self.escape_notice()
        self.file(report)
        services.void(self.user, self.operation, 'Counted in the wrong cage')
        self.client.post(reverse('reports:report_correct', args=[report.pk]))
        correction = Report.objects.get(corrects=report)
        result = compute.compute(correction)
        self.assertEqual((result.problems, result.warnings), ([], [ESCAPE_VOIDED]))
        self.assertContains(self.file(correction), 'Recorded as filed.')
        batch = self.stock(self.m2, 500, '200', day(9, 25))
        other = services.record_escape(self.user, unit=self.m2, batch=batch, day=day(10, 26), count=5,
                                       cause='A hole').escape_record
        _response, first = self.escape_notice(escape=str(other.pk), occurred_on='2026-10-26')
        services.void(self.user, other.operation, 'It did not happen')
        self.assertEqual(compute.compute(first).problems, [ESCAPE_VOIDED])
