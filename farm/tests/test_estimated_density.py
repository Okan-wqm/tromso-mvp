"""Density, capacity and the capacity question read the estimated biomass now (REVIEW-06-08 M2). Before, they read the
book, the last measured weights, which does not grow between weighings: a smolt tank weighed at 80 % of its max biomass
read 80 % a month later at about 125 %, and a transfer into it was checked against the 80 %. Density is the welfare
figure the farm keeps under by these pages, so the book understated it in the unsafe direction.

The estimate is the one the 10 % feeding acknowledgement reads (core-fixes-4, 8-G2): the growth model's estimate whose
growth never goes above the day's ration at any temperature (projection.ShareDay.capped_end_g; REVIEW-06-08 M5), each
batch's book biomass at its estimate over its measured average where feed was credited since its measured point
(farm.feeding.read.Estimate). Where it differs from the book it is said as an estimate, with the age of the measured
weight it runs from: the unit's drawer and the monitoring cards' capacity, the units list in both looks, the room a
dialog's unit list gives ("4,410 kg free"), and the capacity question of fish arriving.

The farm (farm/tests/test_protocols.py, ProtocolTestCase): 10,000 salmon of 50 g (500 kg) stocked in T-01 20 days ago
(100 m³, max 50 kg/m³: 5,000 kg); a protocol (0–100 g: SFR 1.10 % at 12 °C, 1.30 % at 14 °C, FCR 1.00, nothing
uneaten) on T-01 from that day; the water at 13 °C (1.20 %: a ration of at least 6 kg a day); 5 kg fed every day from
19 days ago to 2 days ago: 90 kg, all within the ration: 590 kg estimated, 5.9 kg/m³ and 11.8 % of capacity, against
the book's 5.0 kg/m³ and 10 %."""
import json
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from config.company import overview as company_overview
from core import sealing
from core.island_props import props_of
from core.models import PlatformSettings
from farm import withdrawal_gate

from ..feeding import read as feeding_read
from ..models import FeedingRecord
from ..stock import read as stock_read, services as stock_services
from .helpers import role
from .test_protocols import ProtocolTestCase
from .test_production_plan import shown

D = Decimal


class EstimatedDensityTests(ProtocolTestCase):
    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.water('13', hours=24 * 21)
        for days_ago in range(19, 1, -1):
            self.record(kilos='5', days_ago=days_ago)

    def said(self):
        # T-01 was never weighed: the estimate runs from the stocking's mean weight, said as such (7-G3, core-fixes-4)
        return f'Estimated from the weight as stocked {shown(self.day(20))}, 20 days ago, and the feed since'

    def test_the_units_figures_are_the_estimates(self):
        item = feeding_read.with_estimates(stock_read.stock_of([self.t1]))[self.t1.pk]
        self.assertEqual((item.biomass_kg, item.estimate.biomass_kg, item.estimate.measured_on, item.estimate.estimated),
                         (500, 590, self.day(20), True))
        self.assertEqual((item.held_kg, item.density, item.capacity), (590, D('5.9'), D('11.8')))
        self.assertEqual(item.estimate.said, self.said())
        # the book alone is still the book: a page that does not ask for the estimate reads the measured weights
        self.assertEqual(stock_read.stock_of([self.t1])[self.t1.pk].density, 5)

    def test_every_total_is_the_sum_of_what_the_rows_show_and_says_it_is_estimated(self):
        """Audit STK-5: the head of Production units said 500 kg above its only row of 590, and so did the production and
        the company overview; nothing said why. The lower one is the unsafe direction."""
        said = 'estimated: the feed since the last measured weight counted'
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:production_units'), {'ui': look})
            self.assertEqual((page.context['biomass'], page.context['biomass_estimated']), (590, True))
            self.assertContains(page, '590 kg estimated')
            overview = self.client.get(reverse('production_home'), {'ui': look})
            self.assertEqual((overview.context['stock']['biomass']['count'], str(overview.context['stock']['biomass']['sub'])),
                             ('590 kg', said))
            self.assertContains(overview, said[1:])            # its tile says "estimated", what is behind it says how
        self.user.groups.add(role('Sites reader', 'view_site'))
        self.user = type(self.user).objects.get(pk=self.user.pk)      # its rights read again
        [row] = [row for row in company_overview(self.user)['sites']['rows'] if row['units_stocked']]
        self.assertEqual((row['biomass_kg'], row['estimated']), (590, True))

    def test_the_company_overview_walks_the_feed_once_for_its_count_and_its_sites(self):
        """What needs a look now (alarms.read.snapshot) and the sites' biomass read the estimate of the same units: one walk a
        page, where there were two (1.3 s of 5.9 on a farm of ten years), and the sites say the same as on a walk of their own."""
        self.user.groups.add(role('Overview reader', 'view_site', 'view_alarm'))
        self.user = type(self.user).objects.get(pk=self.user.pk)
        cache.clear()                                     # nobody asked the count in the last 15 seconds
        self.addCleanup(cache.clear)
        with override_settings(ATTENTION_CACHE_SECONDS=15), sealing.as_viewer(self.user), mock.patch.object(
                feeding_read, 'project', side_effect=feeding_read.project) as walks:
            found = company_overview(self.user)
        [row] = [row for row in found['sites']['rows'] if row['units_stocked']]
        self.assertEqual(found['alarms']['attention'].units[0][0], self.t1.pk)             # its units were counted
        self.assertEqual((walks.call_count, row['biomass_kg'], row['estimated']), (1, 590, True))

    def test_a_walk_that_could_not_read_a_unit_is_never_taken_for_the_estimate_of_all(self):
        """The count reads each unit on its own where the walk of all fails (alarms.read._each), and one may be left out: who
        asks the estimate of the same units next asks it anew, never the book in silence."""
        self.stock(self.t2)
        with sealing.as_viewer(self.user):
            stock = stock_read.stock_of([self.t1, self.t2])
            days = feeding_read.rations_today(stock)
            feeding_read.with_estimates(stock, days={self.t2.pk: days[self.t2.pk]})
            self.assertIsNone(stock[self.t1.pk].estimate)
            again = feeding_read.with_estimates(stock_read.stock_of([self.t1, self.t2]))
        self.assertEqual(again[self.t1.pk].estimate.biomass_kg, 590)

    def test_a_total_of_the_books_alone_says_nothing(self):
        with withdrawal_gate.opened('test fixture: the feed never recorded'):
            FeedingRecord.objects.all().delete()
        page = self.client.get(reverse('farm:production_units'), {'ui': 'classic'})
        self.assertEqual((page.context['biomass'], page.context['biomass_estimated']), (500, False))
        self.assertNotContains(page, '500 kg estimated')
        self.assertIsNone(self.client.get(reverse('production_home')).context['stock']['biomass']['sub'])

    def test_the_drawer_and_the_list_say_the_estimate_and_its_age(self):
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, '5.9 kg/m³, 12 %')                     # the list's row
        self.assertContains(page, '5.9 kg/m³ · <strong>12 %</strong>')   # the drawer's capacity
        self.assertContains(page, self.said())
        new = self.client.get(reverse('farm:production_units'), {'ui': 'next'}).content.decode()
        row = next(each for each in props_of(new, 'list-page')['table']['rows']
                   if each['cells']['unit']['text'] == 'T-01')
        self.assertEqual(row['cells']['density']['text'], '5.9 kg/m³')
        self.assertIn(self.said(), json.dumps(row['cells']['density'], ensure_ascii=False))

    def test_a_dialogs_unit_list_gives_the_room_left_at_the_estimate(self):
        page = self.client.get(reverse('farm:stock_input'), headers={'X-Modal': '1'})
        self.assertContains(page, 'T-01 · Unit T-01 — 4,410 kg free')

    def test_fish_arriving_are_asked_about_against_the_estimate(self):
        # 4,450 kg more: 4,950 kg in the book, under the 5,000 kg max; 5,040 kg at the estimate, over it
        errors = self.refused(self.stock, self.t1, count=44500, weight='100', days_ago=0)
        [message] = errors['over_capacity_ack']
        self.assertIn('T-01 would hold an estimated 5,040 kg on', message)
        self.assertIn(f'(as stocked on {shown(self.day(20))} and the growth since)', message)
        self.stock(self.t1, count=44500, weight='100', days_ago=0, ack=True)


class StandInTests(ProtocolTestCase):
    """No temperature measured and no profile: the ration is read at a stand-in (the default temperature for rations,
    here 13 °C: 1.20 %, 6 kg on 500 kg), and the pages' estimate credits all the feed given above it (the owner,
    2026-12-01). Density reads the estimate a threshold reads, which never grows above the day's ration (M5): 10 kg fed
    yesterday is 506 kg there, never 510 kg."""

    def test_density_never_grows_with_feed_above_the_ration(self):
        PlatformSettings.objects.update(ration_default_temperature_c=D('13'))
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.record(kilos='10', days_ago=1)
        board = feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]
        self.assertEqual(board.production[0].grams, 510000)                 # the pages' estimate: all of it
        item = feeding_read.with_estimates(stock_read.stock_of([self.t1]))[self.t1.pk]
        self.assertEqual(item.estimate.biomass_kg, 506)
        self.assertEqual(item.density, D('5.06'))
        self.assertEqual(stock_services.local_today(self.t1), self.today)


class WithoutAnEstimateTests(ProtocolTestCase):
    """Fed without an expected FCR (no protocol: 'blind' feeding days, chapter 8's 8-G7): the estimate cannot grow, so
    density and capacity stay at the book, and the page says the weight they rest on is old and why it is not estimated,
    never a book figure in silence (REVIEW-06-08 M2: "at least say the age beside density")."""

    def test_the_book_is_said_with_its_age_and_the_days_not_counted(self):
        for days_ago in (3, 2, 1):
            self.record(kilos='5', days_ago=days_ago)
        item = feeding_read.with_estimates(stock_read.stock_of([self.t1]))[self.t1.pk]
        self.assertEqual((item.estimate.estimated, item.estimate.blind_days, item.density), (False, 3, 5))
        said = (f'The weight as stocked {shown(self.day(20))}, 20 days ago, with no estimate since; Estimate incomplete: '
                f'3 feeding days without an expected FCR ({shown(self.day(3))}, {shown(self.day(2))}, {shown(self.day(1))})')
        self.assertEqual(item.estimate.said, said)
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, said)

    def test_fish_not_fed_since_their_measured_weight_need_no_word(self):
        item = feeding_read.with_estimates(stock_read.stock_of([self.t1]))[self.t1.pk]
        self.assertEqual((item.estimate.estimated, item.estimate.blind_days, item.estimate.said), (False, 0, ''))
