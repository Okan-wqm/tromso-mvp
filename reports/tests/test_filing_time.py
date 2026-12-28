"""The first moment a report or a notice can have been filed (HRP-10), by the day in Oslo."""
from datetime import date, datetime

from .. import services
from ..models import Report
from ..periods import OSLO, WEEK, Period
from .test_notices import NoticeTestCase


class FilingTimeTests(NoticeTestCase):
    def refused(self, report, moment, sentence):
        self.assertContains(self.file(report, submitted_at=moment), sentence)
        self.assertIsNone(Report.objects.get(pk=report.pk).submitted_at)

    def test_a_report_is_not_filed_before_its_period_began(self):
        self.october()
        _response, report = self.start()
        for moment in ('2020-01-01T10:00', '2026-09-30T23:59'):
            self.refused(report, moment, 'It cannot have been filed before its period began, 01.10.2026.')
        self.assertContains(self.file(report, submitted_at='2026-10-01T00:00'), 'Recorded as filed.')    # Oslo's midnight

    def test_a_notice_is_not_filed_before_the_day_it_is_about(self):
        _response, report = self.notice()
        self.refused(report, '2026-10-19T23:59', 'It cannot have been filed before the day it is about, 20.10.2026.')
        self.assertContains(self.file(report, submitted_at='2026-10-20T00:00'), 'Recorded as filed.')

    def test_a_correction_is_not_filed_before_what_it_corrects(self):
        _response, report = self.notice()
        self.file(report, submitted_at='2026-11-03T09:30')
        correction = services.start_correction(self.user, report)
        self.refused(correction, '2026-11-03T09:29', 'A correction cannot have been filed before the report it corrects.')
        self.assertContains(self.file(correction, submitted_at='2026-11-03T09:30'), 'Recorded as filed.')

    def test_a_planned_slaughter_is_filed_before_its_week(self):
        week = Period.of(WEEK, date(2026, 11, 16))
        report = self.report(Report.Kind.SLAUGHTER_PLANNED, week)
        services._not_before_it_could_be(report, datetime(2026, 11, 5, 9, tzinfo=OSLO))           # no refusal
