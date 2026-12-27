"""A report filed before its period is over (HRP-9, decision D2): warned of on its page, said in the log, and owed again once the
period has closed, as the correction of what was filed, until one is filed after the period ended. The lice week and the
planned slaughter are filed within and before their weeks: nothing is said of them."""
from datetime import date, datetime, timezone as utc

from django.urls import reverse

from core.models import AuditLog
from farm.models import Site

from .. import compute, due, services
from ..kinds import ReportKind
from ..models import Report
from ..periods import MONTH, WEEK, Period
from .helpers import day
from .test_pages import ReportPagesTestCase

NOVEMBER = Period(MONTH, date(2026, 11, 1))
NOT_OVER = ('November 2026 is not over before the end of 30.11.2026: what is recorded after this moment is not in the report. '
            'Filed now, it stays owed until it is corrected.')
DECEMBER = date(2026, 12, 9)


class FiledBeforeThePeriodEndedTests(ReportPagesTestCase):          # the clock is held at 11 November
    def setUp(self):
        super().setUp()
        self.october()
        Site.objects.filter(pk=self.hatchery.pk).update(production_form='settefisk', reports_from=date(2026, 11, 1))

    def rows(self, today=DECEMBER):
        return [row for row in due.due(today).rows if row.kind == ReportKind.SMOLT]

    def log_of(self, report):
        return AuditLog.objects.filter(entity_type='regulatory report', entity_id=str(report.pk),
                                       action='update').latest('created_at').changes

    def test_it_is_warned_of_logged_and_owed_until_corrected(self):
        _response, report = self.start(period_start='2026-11-05')
        self.assertIn(NOT_OVER, compute.compute(report).warnings)
        address = reverse('reports:report_detail', args=[report.pk])
        self.assertContains(self.client.get(address), NOT_OVER)
        self.assertContains(self.file(report, submitted_at='2026-11-11T09:30'), 'Recorded as filed.')
        self.assertEqual(self.log_of(report)['Filed before the period ended'], [None, {'msgid': 'Yes'}])
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(address, {'ui': look}), 'Filed before the period ended')
        self.assertEqual(self.rows(date(2026, 11, 30)), [])                     # still open: nothing is owed yet
        row, = self.rows()
        self.assertEqual((row.period, row.report, row.corrects, row.deadline, row.overdue, row.note),
                         (NOVEMBER, None, report, date(2026, 12, 7), True,
                          'filed on 11.11.2026, before the period was over'))
        line, = [line for line in due.due(DECEMBER).lines_of(ReportKind.SMOLT) if line.place == self.hatchery]
        self.assertEqual((line.status, line.count), (due.DUE, 1))
        # A correction is started, and filed early again: still owed; filed after the month: not.
        first = services.start_correction(self.user, report)
        row, = self.rows()
        self.assertEqual((row.report, row.corrects), (first, None))
        self.file(first, submitted_at='2026-11-11T10:00', reference='AR-2')
        self.assertEqual(self.rows()[0].corrects, first)
        last = services.start_correction(self.user, first)
        Report.objects.filter(pk=last.pk).update(submitted_at=datetime(2026, 12, 1, 8, tzinfo=utc.utc), submitted_by=self.user,
                                                 channel='altinn', reference='AR-3')
        self.assertEqual(self.rows(), [])

    def test_it_can_be_closed_with_a_reason(self):
        _response, report = self.start(period_start='2026-11-05')
        self.file(report, submitted_at='2026-11-11T09:30')
        existing = due._existing()
        self.assertIsNotNone(due._row(ReportKind.SMOLT, self.hatchery, NOVEMBER, DECEMBER, existing))
        existing.closed = frozenset({('smolt', self.hatchery.pk, None, NOVEMBER.start, None)})
        self.assertIsNone(due._row(ReportKind.SMOLT, self.hatchery, NOVEMBER, DECEMBER, existing))

    def test_the_last_day_is_early_and_the_next_is_not_on_the_oslo_clock(self):
        for moment, early in ((datetime(2026, 11, 30, 22, 59, tzinfo=utc.utc), True),
                              (datetime(2026, 11, 30, 23, 0, tzinfo=utc.utc), False)):       # midnight in Oslo
            self.assertEqual(compute.before_its_end(ReportKind.SMOLT, NOVEMBER, moment), early)

    def test_a_month_that_is_over_the_lice_week_and_the_planned_slaughter_say_nothing(self):
        _response, report = self.start()                                        # October
        self.file(report)
        self.assertNotIn('Filed before the period ended', self.log_of(report))
        week = Period.of(WEEK, day(11, 11))
        for kind in (ReportKind.SEA_LICE, ReportKind.SLAUGHTER_PLANNED):
            self.assertFalse(compute.before_its_end(kind, week, datetime(2026, 11, 11, 9, tzinfo=utc.utc)))
