"""A notice owed "at once" is overdue 24 hours after what it tells of was found, or at the end of the next day when no time is
known (12a-G4): in the due list, on the overviews, on the draft and when it is filed. The pages go on saying "at once": no later
day is ever given as the deadline."""
from datetime import date, datetime, time, timedelta, timezone as utc
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from farm.models import HealthEvent
from farm.stock import services as stock

from .. import compute, due, services
from ..kinds import ReportKind
from ..models import Report
from .helpers import day, previewed
from .test_due import DueTestCase


def at(moment):
    """The clock at a moment (UTC): "now" for the list, the pages and the filing."""
    return mock.patch.object(timezone, 'now', lambda: moment)


def utc_time(month, on, hour, minute=0):
    return datetime(2026, month, on, hour, minute, tzinfo=utc.utc)


class AtOnceTests(DueTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.m1, 3000, '200', day(9, 25))

    def rows(self, kind):
        return [(row.overdue, row.deadline) for row in due.due().rows if row.kind == kind]

    def test_a_listed_disease_is_overdue_at_the_end_of_the_day_after(self):
        HealthEvent.objects.create(site=self.sea, date=date(2026, 11, 2), kind='vet_visit', diagnosis='isa', confirmation='suspected')
        for moment, overdue in ((utc_time(11, 3, 22, 59), False), (utc_time(11, 3, 23), True)):          # 23:59 and 24:00 in Oslo
            with self.subTest(moment), at(moment):
                self.assertEqual(self.rows(ReportKind.DISEASE), [(overdue, None)])

    def test_the_time_found_counts_24_hours(self):
        """An escape has the time on its record; a draft of a disease has the time a person typed."""
        stock.record_escape(self.user, unit=self.m1, batch=self.batch, day=date(2026, 11, 2), count=10, cause='A torn net',
                            found_time=time(10, 0))
        for moment, overdue in ((utc_time(11, 3, 8, 59), False), (utc_time(11, 3, 9), True)):
            with self.subTest(moment), at(moment):
                self.assertEqual(self.rows(ReportKind.ESCAPE), [(overdue, None)])
        event = HealthEvent.objects.create(site=self.sea, date=date(2026, 11, 1), kind='vet_visit', diagnosis='isa',
                                           confirmation='suspected')
        with at(utc_time(11, 3, 12)):
            self.assertEqual(self.rows(ReportKind.DISEASE), [(True, None)])
            report = self.report(ReportKind.DISEASE, None, site=self.sea, health_event=event, occurred_on=event.date,
                                 found_at=utc_time(11, 3, 11))
            self.assertEqual(self.rows(ReportKind.DISEASE), [(False, None)])                              # found today at 12
        with at(utc_time(11, 4, 11)):
            self.assertTrue(Report.objects.get(pk=report.pk).overdue)

    def test_the_24_hours_are_real_hours_over_the_night_the_clocks_go_back(self):
        stock.record_escape(self.user, unit=self.m1, batch=self.batch, day=date(2026, 10, 24), count=10, cause='A torn net',
                            found_time=time(10, 0))                                              # 08:00 UTC, summer time
        for moment, overdue in ((utc_time(10, 25, 7, 59), False), (utc_time(10, 25, 8), True)):  # 09:00 in Oslo by then
            with self.subTest(moment), at(moment):
                self.assertEqual(self.rows(ReportKind.ESCAPE), [(overdue, None)])

    def test_an_unexplained_mortality_counts_from_the_day_its_notice_is_owed(self):
        HealthEvent.objects.create(site=self.sea, date=date(2026, 10, 20), kind='mortality')              # owed on 3 November
        for moment, overdue in ((utc_time(11, 4, 22, 59), False), (utc_time(11, 4, 23), True)):
            with self.subTest(moment), at(moment):
                self.assertEqual(self.rows(ReportKind.WELFARE), [(overdue, None)])

    def test_the_pages_say_overdue_and_at_once_and_no_later_day(self):
        event = HealthEvent.objects.create(site=self.sea, date=date(2026, 11, 2), kind='vet_visit', diagnosis='isa',
                                           confirmation='suspected')
        self.report(ReportKind.DISEASE, None, site=self.sea, health_event=event, occurred_on=event.date)
        notice = Report.objects.get(kind='disease')
        for look in ('classic', 'next'):
            for address in (reverse('reports:report_list'), reverse('reports:report_detail', args=[notice.pk])):
                page = self.client.get(address, {'ui': look, **({'kind': 'disease'} if address.endswith('reports/') else {})})
                self.assertContains(page, 'at once')
                self.assertContains(page, 'Overdue')
                self.assertNotContains(page, '03.11.2026')

    def test_the_filing_records_whether_it_was_late(self):
        found = utc_time(11, 2, 9)
        for hours, late in ((24, True), (23, False)):
            with self.subTest(hours):
                report = self.report(ReportKind.WELFARE, None, site=self.sea, occurred_on=date(2026, 11, 2), found_at=found,
                                     what_happened='Oxygen fell')
                filed = found + timedelta(hours=hours)
                services.submit(self.user, report, submitted_at=filed, channel='telephone', reference='', version=report.version,
                                content_sha256=previewed(report))
                report.refresh_from_db()
                self.assertEqual((report.deadline_on, report.filed_late), (date(2026, 11, 2), late))
                self.assertFalse(Report.objects.get(pk=report.pk).overdue)
        # one filed before this was kept has no day, and shows none
        report.deadline_on, report.filed_late = None, False
        self.assertIsNone(compute.deadline(report))
