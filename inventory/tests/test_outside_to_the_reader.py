"""The count of feeding days an estimate fed outside the feeding table follows the feeding right on every page that says
it (REVIEW-2 of core-fixes-4+5, pre-landing M1, and L2: the feed plan's notice had no test; core-fixes-5's fix round:
the harvest pages). The module's farm (test_feed_plan.FeedPlanWorld) with T-01's water measured at 4 °C two days ago,
below its table's columns (8 and 12 °C), and T-01 fed yesterday: its estimate counted one feeding day outside the
table. The planner holds the Storage and the production plans' rights, not the feeding right: the feed plan, Production
plans, the growth plan and the batch plan say "Estimate partly at the feeding table's nearest temperature", never the
count; a person with the feeding right reads "Fed outside the table on 1 feeding day". The feed plan's notice names
only what the person reads of the plan: a sealed batch fed outside the table is never named to someone outside the
work, and is to its team."""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of
from core.testing import at_bad_hours
from farm.feeding import services as feeding_services
from farm.tests.helpers import may_record, point_of, role
from farm.tests.test_stock import STOCK_KEEPER
from farm.water import services as water_services

from .test_feed_plan import MANIFEST, READER, ConfidentialWorld, FeedPlanWorld, said_in

D = Decimal
COUNTED = 'Fed outside the table on 1 feeding day'
NOT_COUNTED = 'Estimate partly at the feeding table’s nearest temperature'
NOTICE = 'fed at a temperature outside its feeding table'


def fed_outside(test, unit, user=None):
    """`unit`'s water at 4 °C two days ago, and a feeding of it yesterday."""
    user = user or test.user
    may_record(user, 'add_watermeasurement', 'add_feedingrecord')
    water_services.record(user, point=point_of(unit), measured_at=timezone.now() - timedelta(days=2), source='manual',
                          values={'temperature_c': D(4)})
    feeding_services.record_feeding(user, unit=unit, day=test.day(1), feed=test.f1, amount_kg=D(5), ack=True)


def page(client, url, look, **query):
    html = client.get(url, {'ui': look, **query}).content.decode()
    return html if look == 'classic' else str(props_of(html, 'list-page'))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class OutsideToTheReaderTests(FeedPlanWorld, TestCase):
    def setUp(self):
        super().setUp()
        fed_outside(self, self.t1)
        self.feeder = get_user_model().objects.create_user('feeder', 'feeder@example.com', 'x')
        self.feeder.groups.add(role('Feeder planner', *STOCK_KEEPER, *READER, 'view_feedingrecord'))
        self.keeper = get_user_model().objects.create_user('siri', 'siri@example.com', 'x')
        self.keeper.groups.add(role('Store reader', 'view_inventoryoperation'))

    def said(self, user, url, look, **query):
        self.client.force_login(user)
        return page(self.client, url, look, **query)

    def test_the_feed_plan_notice_says_the_count_to_the_feeding_right_alone(self):
        main = reverse('inventory:feed_plan')
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                for user in (self.user, self.keeper):                          # no feeding right
                    said = self.said(user, main, look)
                    self.assertIn(NOTICE, said)
                    self.assertIn(f'T-01 · {self.a.code}: {NOT_COUNTED}', said)
                    self.assertNotIn(COUNTED, said)
                said = self.said(self.feeder, main, look)
                self.assertIn(f'T-01 · {self.a.code}: {COUNTED}', said)
                self.assertNotIn(NOT_COUNTED, said)

    def test_the_notice_names_only_the_batch_fed_outside_the_table(self):
        said = self.said(self.feeder, reverse('inventory:feed_plan'), 'next')
        self.assertIn(f'1 batch was {NOTICE}: its estimated weight is less certain.', said)
        self.assertNotIn(f'T-02 · {self.a.code}: {COUNTED}', said)

    def test_the_harvest_pages_say_the_count_to_the_feeding_right_alone(self):
        production = reverse('farm:productionplan_list')
        growth = reverse('farm:production_plan', args=[self.t1.pk, self.a.pk])
        batch = reverse('farm:batch_plan')
        for url, query, looks in ((production, {}, ('classic', 'next')), (growth, {}, ('next',)),
                                  (batch, {'batch': self.a.pk}, ('next',))):
            for look in looks:
                with self.subTest(url=url, look=look):
                    said = self.said(self.user, url, look, **query)
                    self.assertIn(NOT_COUNTED, said)
                    self.assertNotIn(COUNTED, said)
                    said = self.said(self.feeder, url, look, **query)
                    self.assertIn(COUNTED, said)
                    self.assertNotIn(NOT_COUNTED, said)


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class SealedOutsideTests(ConfidentialWorld, TestCase):
    """T-04 (batch C) is in the work: its water at 4 °C and its feeding of yesterday are the work's. Its estimate fed
    outside the table; the planner, outside the work, reads no notice that names it, and no count; its lead reads it."""

    def setUp(self):
        super().setUp()
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        fed_outside(self, self.t4, boss)

    def test_an_outsider_reads_no_notice_of_the_sealed_batch(self):
        for look in ('classic', 'next'):
            for url in (reverse('inventory:feed_plan'), self.drill):
                with self.subTest(look=look, url=url):
                    said = page(self.client, url, look)
                    self.assertNotIn(NOTICE, said)
                    self.assertFalse(said_in('T-04', said))
                    self.assertFalse(said_in(self.c.code, said))

    def test_its_team_reads_it_named(self):
        self.client.force_login(self.lead)
        said = page(self.client, reverse('inventory:feed_plan'), 'next')
        self.assertIn(NOTICE, said)
        self.assertIn(f'T-04 · {self.c.code}:', said)


# The midnights, pinned without the midnight check (its legs held these classes just after UTC's midnight, where the
# world's "today's water, two hours ago" was yesterday's: run 49122383435): the clock held a minute either side of the
# midnight of UTC and of the company (Europe/Oslo, UTC+1 in December).
at_bad_hours(globals(), OutsideToTheReaderTests, SealedOutsideTests, moments={
    'JustBeforeUtcMidnight': datetime(2026, 12, 10, 23, 59, tzinfo=dt_timezone.utc),
    'JustAfterUtcMidnight': datetime(2026, 12, 11, 0, 1, tzinfo=dt_timezone.utc),
    'JustBeforeOslosMidnight': datetime(2026, 12, 10, 22, 59, tzinfo=dt_timezone.utc),
    'JustAfterOslosMidnight': datetime(2026, 12, 10, 23, 1, tzinfo=dt_timezone.utc),
})
