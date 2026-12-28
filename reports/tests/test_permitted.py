"""The monthly biomass report says when the site held more than its permits allow (law check LAW-8): the month's end before 2027,
its highest day from January 2027 on; to who files it, and nothing of it is filed."""
from datetime import date
from decimal import Decimal

from farm.models import Site
from farm.stock import services as stock_services

from .. import compute
from ..models import Report
from .helpers import OCTOBER, ReportTestCase, day
from .test_daily_losses import JanuaryTestCase, jan

MISSING = ('The site’s permitted biomass (MTB) is not entered, so the report cannot say whether it was kept: enter it on the site '
           '(Facility › Sites, its Reports tab).')


def over(kilos, on, percent, permitted):
    return (f'The site held {kilos} kg on {on}, {percent} % of the {permitted} kg its permits allow at any time (MTB, '
            'akvakulturdriftsforskriften § 47): harvest or move fish, and check the permits.')


def told(result):
    return [str(text) for text in result.warnings if 'permit' in str(text) and '§ 44' not in str(text)]


class MonthEndTests(ReportTestCase):
    def test_the_months_end_is_held_against_the_permits_and_nothing_filed_changes(self):
        self.stock(self.m1, 1000, '500', day(10, 20))                           # 500 kg
        report = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        bare = compute.compute(report)
        self.assertEqual(told(bare), [MISSING])
        for permitted, said in ((500, []), (400, [over('500', '31.10.2026', '125', '400')])):
            Site.objects.filter(pk=self.sea.pk).update(max_biomass_kg=permitted)
            result = compute.compute(Report.objects.get(pk=report.pk))
            self.assertEqual(told(result), said)
            self.assertEqual((result.content, result.problems), (bare.content, bare.problems))


class HighestDayTests(JanuaryTestCase):
    def test_from_january_2027_the_highest_day_of_the_month_counts(self):
        batch = self.stocked(self.m1, 1000, '500', date(2026, 12, 20))
        stock_services.record_weighing(self.user, unit=self.m1, batch=batch, day=jan(10), avg_weight_g=Decimal(700))
        self.die(batch, 900, jan(15), 'infection')                              # 700 kg on the 10th to 14th, 70 at the end
        Site.objects.filter(pk=self.sea.pk).update(max_biomass_kg=600)
        self.sea.refresh_from_db()
        self.assertEqual(told(self.january()), [over('700', '14.01.2027', '117', '600')])
        Site.objects.filter(pk=self.sea.pk).update(max_biomass_kg=700)
        self.sea.refresh_from_db()
        self.assertEqual(told(self.january()), [])
