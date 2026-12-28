"""The checks of the day a report's period starts on (reports/models.py PeriodStartCheck), asked in Python."""
from datetime import date

from django.core.exceptions import ValidationError

from ..models import Report
from .helpers import ReportTestCase, day


class PeriodStartCheckTests(ReportTestCase):
    def test_a_notice_is_checked_without_an_error_in_the_log(self):
        """HRP-C9: every notice saved logged "Got a database error calling check()" three times, and the checks said nothing."""
        with self.assertNoLogs('django.db.models', 'WARNING'):
            Report(kind=Report.Kind.WELFARE, site=self.sea, occurred_on=day(10, 21)).validate_constraints()

    def test_a_period_that_starts_on_another_day_is_still_refused(self):
        for kind, wrong, right in ((Report.Kind.SEA_LICE, date(2026, 10, 27), date(2026, 10, 26)),
                                   (Report.Kind.SMOLT, date(2026, 10, 2), date(2026, 10, 1)),
                                   (Report.Kind.LAND_STOCK, date(2026, 2, 1), date(2026, 1, 1))):
            with self.subTest(kind):
                with self.assertRaises(ValidationError):
                    Report(kind=kind, site=self.sea, period_start=wrong).validate_constraints()
                Report(kind=kind, site=self.sea, period_start=right).validate_constraints()
