"""Every link the Regulatory reports pages give leads somewhere: the index (all reports, each kind's tab and each status,
in both looks) and every page it links to inside the reports, the closing dialog of each week owed among them, followed
as a browser follows a link: the address as the page writes it, its entities read (`&amp;` is `&`).

Why: a crawl of every page found the closing dialog of each week owed a 404 (the sea lice of the weeks owed, the planned
slaughter of the weeks with a harvest; one more each week, as the weeks owed grow). The page was right; the crawl took
the address without reading its entities, asked for `?kind=sea_lice&amp;site=…&amp;period=…`, so the dialog was given
no site and no period and found nothing owed. Here the same pages are followed as a browser does, the closing link of
every row owed is on the page, and none of the addresses is a 404 or an error."""
import html
import re
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from core import ui
from farm.models import HandlingPlanItem
from farm.stock import services as stock

from .. import due
from ..kinds import ReportKind
from ..models import Report
from .helpers import OCTOBER, day
from .test_due import DueTestCase

LINK = re.compile(r'<a\b[^>]*\bhref="([^"]*)"')
LOOKS = (ui.CLASSIC, ui.NEXT)


def main_of(page):
    return page[page.index('<main'):page.index('</main>')]


def links_of(page):
    """The same-site addresses the page's main part links to, as a browser reads them: entities read, no fragment."""
    found = []
    for written in LINK.findall(main_of(page)):
        address = html.unescape(written).split('#', 1)[0]
        if address.startswith('/') and not address.startswith('//'):
            found.append(address)
    return found


class LinksTests(DueTestCase):
    """The sea site owes the sea lice of every week since its reports-from date (1 October) up to the last one closed
    (W45: the clock stands on Wednesday 11 November), the biomass of October (its draft started), and the planned slaughter
    of week 45 (a harvest done) and week 47 (a harvest planned)."""

    def setUp(self):
        super().setUp()
        batch = self.stock(self.m1, 1000, '4000', day(10, 1))
        stock.record_harvest(self.user, unit=self.m1, batch=batch, day=date(2026, 11, 4), count=100,
                             measured_weight_kg=Decimal(400), facility=self.facility)
        HandlingPlanItem.objects.create(kind='harvest', date=date(2026, 11, 18), unit=self.m1, batch=batch,
                                        planned_kg=Decimal(2500), facility=self.facility, created_by=self.user)
        self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        self.client.force_login(get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x'))

    def get(self, address, look):
        self.client.cookies[ui.COOKIE] = look
        return self.client.get(address)

    def index_pages(self):
        """The index's addresses: all reports, each kind's tab, each status."""
        index = reverse('reports:report_list')
        return [index, *(f'{index}?kind={kind}' for kind in ReportKind.values),
                *(f'{index}?status={status}' for status in ('draft', 'filed'))]

    def test_the_weeks_owed_are_the_ones_the_crawl_found(self):
        owed = {(row.kind, row.period.key) for row in due.due().rows if row.period is not None}
        self.assertLessEqual({(ReportKind.SEA_LICE, f'2026-W{week}') for week in range(41, 46)}
                             | {(ReportKind.SLAUGHTER_PLANNED, '2026-W45'), (ReportKind.SLAUGHTER_PLANNED, '2026-W47')},
                             owed)

    def test_every_row_owed_with_a_period_has_its_closing_dialog_and_it_opens(self):
        rows = [row for row in due.due().rows if row.period is not None]
        self.assertTrue(rows)
        close = reverse('reports:due_close')
        for look in LOOKS:
            for row in rows:
                with self.subTest(look=look, kind=row.kind, period=row.period.key):
                    tab = self.get(f"{reverse('reports:report_list')}?kind={row.kind}", look)
                    self.assertEqual(tab.status_code, 200)
                    closing = [address for address in links_of(tab.content.decode()) if address.startswith(close)
                               and f'period={row.period.key}' in address
                               and str(row.place.pk) in address]
                    self.assertEqual(len(closing), 1, closing)
                    dialog = self.get(closing[0], look)
                    self.assertEqual(dialog.status_code, 200, closing[0])
                    self.assertContains(dialog, 'Close without filing')

    def test_no_link_of_the_index_or_of_a_reports_page_it_leads_to_is_a_404_or_an_error(self):
        reports = '/reports/'
        for look in LOOKS:
            seen, broken = set(), []
            frontier = self.index_pages()
            for depth in range(3):                       # the index, the pages it links to, and theirs (inside reports)
                following = []
                for address in frontier:
                    if address in seen:
                        continue
                    seen.add(address)
                    response = self.get(address, look)
                    if response.status_code >= 400:
                        broken.append((response.status_code, address))
                        continue
                    if response.status_code == 200 and address.startswith(reports) and depth < 2 \
                            and response.get('Content-Type', '').startswith('text/html'):
                        following += links_of(response.content.decode())
                frontier = following
            with self.subTest(look=look):
                self.assertTrue(any(address.startswith(reverse('reports:due_close')) for address in seen))
                self.assertEqual(broken, [])
