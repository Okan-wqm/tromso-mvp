"""6-G4 (behaviour catalogue, chapter 6; REVIEW-06-08 L10, a defect): the days of a feeding protocol's assignment are
counted on the clock of the site its fish are on, as every daily record's (farm/stock/dates.py), never on the company's.
Before, the new-assignment dialog checked its first day against the correction window with no unit, so on the
company's clock (Europe/Oslo), and a protocol was retired against the company's today, while the edit dialog and the
ration read the unit's site: around midnight the two clocks disagree for an hour or more, and a site in another zone
disagrees for longer.

- The first day of a new assignment is at most the correction window back on the clock of each unit chosen, and for a
  whole batch on the clocks of the units it is in (`farm.feeding.assignments.places`).
- A protocol (or a temperature profile) is "assigned for today or later" when a row of it runs on the today of that
  row's own place; a batch row's today is its units' (`TargetedAssignment.today`).

Two moments, the units on sites of their own zones:
- BehindTheCompany: 23:30 UTC on 15.01.2026, 00:30 on the 16th on the company's clock; the farm's units keep UTC (the
  clock StockTestCase's sites keep), where it is still the 15th: a midnight of the company's zone has just passed.
- AheadOfTheCompany: 20:00 UTC on 15.01.2026, 21:00 on the 15th on the company's clock; a unit on a site in Tokyo,
  where it is already 05:00 on the 16th."""
from datetime import UTC, date, datetime

from django.urls import reverse

from core.testing import FrozenClock

from ..models import ProductionDepartment, ProtocolAssignment, Site
from ..stock.dates import local_today
from .helpers import WINDOW_WAY_OUT, stock_fish
from .test_protocols import ProtocolTestCase
from .test_stock import make_unit

TOO_OLD = f'An assignment can start at most 31 days back. {WINDOW_WAY_OUT}'
ASSIGNED = 'It is assigned for today or later: end those assignments first.'


class AssignmentDayCase(ProtocolTestCase):
    def setUp(self):
        super().setUp()
        self.protocol = self.make_protocol()

    def post(self, **fields):
        data = {'protocol': str(self.protocol.pk), 'valid_from': '', 'valid_until': '', 'notes': '', 'batch': '',
                **fields}
        return self.client.post(reverse('farm:protocolassignment_create'), data, headers={'X-Modal': '1'})

    def retire(self):
        self.protocol.refresh_from_db()
        return self.client.post(reverse('farm:feedingprotocol_edit', args=[self.protocol.pk]),
                                {'name': self.protocol.name, 'status': 'retired', 'version': str(self.protocol.version)})


class BehindTheCompanyTests(FrozenClock, AssignmentDayCase):
    NOW = datetime(2026, 1, 15, 23, 30, tzinfo=UTC)

    def test_the_clocks_of_the_moment(self):
        self.assertEqual((self.today, local_today()), (date(2026, 1, 15), date(2026, 1, 16)))

    def test_units_start_within_the_window_of_their_own_site(self):
        # 31 days back on the site (UTC): 15.12.2025 is the first day; the company's clock would say 16.12.2025
        response = self.post(units=[str(self.t1.pk)], valid_from='2025-12-15')
        self.assertEqual(response.status_code, 204, response.content.decode()[:2000])
        self.assertEqual(ProtocolAssignment.objects.get().valid_from, date(2025, 12, 15))
        refused = self.post(units=[str(self.t2.pk)], valid_from='2025-12-14')
        self.assertEqual(refused.context['form'].errors['valid_from'], [TOO_OLD])

    def test_a_whole_batch_starts_within_the_window_of_the_sites_its_fish_are_on(self):
        response = self.post(batch=str(self.batch.pk), valid_from='2025-12-15')
        self.assertEqual(response.status_code, 204, response.content.decode()[:2000])
        self.assertEqual(ProtocolAssignment.objects.get().batch, self.batch)

    def test_a_row_that_runs_today_on_its_site_keeps_its_protocol_from_retiring(self):
        # The row's last day is the site's today (15.01), already yesterday on the company's clock: it still feeds
        # today, so the protocol cannot be retired.
        row = self.assign(self.protocol, unit=self.t1, days_ago=10, until=date(2026, 1, 15))
        self.assertEqual(self.retire().context['form'].errors['status'], [ASSIGNED])
        # Ended yesterday on its site: retired.
        ProtocolAssignment.objects.filter(pk=row.pk).update(valid_until=date(2026, 1, 14))
        self.assertEqual(self.retire().status_code, 302)
        self.protocol.refresh_from_db()
        self.assertEqual(self.protocol.status, 'retired')


class AheadOfTheCompanyTests(FrozenClock, AssignmentDayCase):
    NOW = datetime(2026, 1, 15, 20, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.tokyo = Site.objects.create(name='Tokyo', code='TK', timezone='Asia/Tokyo')
        self.east = ProductionDepartment.objects.create(site=self.tokyo, name='East hall', code='EH')
        self.k1 = make_unit('K-01', self.east)

    def test_the_clocks_of_the_moment(self):
        self.assertEqual((local_today(self.k1), local_today()), (date(2026, 1, 16), date(2026, 1, 15)))

    def test_a_unit_on_a_site_ahead_starts_within_its_own_window(self):
        # 31 days back on the Tokyo site: 16.12.2025 is the first day; the company's clock would let 15.12.2025 in
        refused = self.post(units=[str(self.k1.pk)], valid_from='2025-12-15')
        self.assertEqual(refused.context['form'].errors['valid_from'], [TOO_OLD])
        self.assertFalse(ProtocolAssignment.objects.exists())
        self.assertEqual(self.post(units=[str(self.k1.pk)], valid_from='2025-12-16').status_code, 204)

    def test_a_row_that_ended_yesterday_on_its_site_lets_the_protocol_retire(self):
        # The row's last day is the company's today (15.01), yesterday on the Tokyo site: it feeds nothing today.
        self.assign(self.protocol, unit=self.k1, days_ago=10, until=date(2026, 1, 15))
        self.assertEqual(self.retire().status_code, 302)
        self.protocol.refresh_from_db()
        self.assertEqual(self.protocol.status, 'retired')

    def test_a_whole_batchs_row_starts_on_the_day_of_its_fishs_site(self):
        # A batch on the Tokyo site, its row from 16.01 (today there, tomorrow on the company's clock): it has started,
        # so it is ended, never deleted, as a unit's row is.
        batch = stock_fish(self.user, self.k1, 1000, '50', days_ago=5, species=self.salmon)
        row = self.assign(self.protocol, batch=batch, days_ago=0)
        row.valid_from = date(2026, 1, 16)
        row.save()
        self.assertEqual((row.today(), row.started()), (date(2026, 1, 16), True))
        self.assertTrue(row.delete_blockers())
