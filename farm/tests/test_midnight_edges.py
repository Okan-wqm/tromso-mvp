"""The product's paths that read "today", one second before and one second after a midnight (REVIEW-1 T1-6): the
company's (Europe/Oslo) and a site's own west of UTC (America/Los_Angeles: 08:00 UTC in winter, inside the nightly's
hours). Each path is asked as someone who saw a page just before midnight and acts just after it, and must answer by
the day of the unit's site's clock at that moment: the day that ends, then the next one; and a dialog shown before the
midnight and posted after it keeps the day it said, never silently another.

The suite's own clock (core.testing.NoMidnightInside) keeps midnights out of a test; these put them in on purpose, at a
second each side, on each of the two clocks: the probe-day closing, a withdrawal's end (the handling check and the
registry), a meal recorded from its dialog, the production plan's today and its curve, and the feed plan's and the store's
today."""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal as D
from unittest import mock
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from core.testing import CLOCK, FrozenClock

from ..handling import check
from ..harvest import forecast
from ..health import withdrawal
from ..models import FeedingRecord, ProbeDayClosing, Site, Tank
from ..models.handling import HandlingKind
from ..stock.dates import local_today
from ..water import services as water_services
from .test_degree_days_sources import SourcesCase
from .test_feeding import FeedingTestCase
from .test_health import HealthTestCase
from .test_production_plan import PlanTestCase

ZONES = ('Europe/Oslo', 'America/Los_Angeles')       # the company's midnight, and a site's own west of UTC


class OnAZone:
    """The fixtures' site (Bergen, T-01's) moved to `zone`, and a second before or after the midnight that ends the
    site's today there."""

    def on_zone(self, zone):
        Site.objects.filter(pk=self.bergen.pk).update(timezone=zone)
        self.t1 = Tank.objects.select_related('production_department__site').get(pk=self.t1.pk)
        self.zone_name = zone
        self.today = local_today(self.t1)
        return self.today

    def midnight(self):
        return datetime.combine(self.today + timedelta(days=1), time.min, tzinfo=ZoneInfo(self.zone_name))

    def at(self, seconds):
        """The clock `seconds` from the midnight that ends today on the site (negative: before it)."""
        return mock.patch(CLOCK, return_value=self.midnight() + timedelta(seconds=seconds))

    def on_each_zone(self, in_zone):
        """`in_zone(today)` on each zone, each in a transaction of its own that is rolled back."""
        for zone in ZONES:
            with self.subTest(zone=zone), transaction.atomic():
                in_zone(self.on_zone(zone))
                transaction.set_rollback(True)


class ProbeDayClosingTests(OnAZone, SourcesCase):
    def closed(self):
        return sorted(ProbeDayClosing.objects.filter(timezone=self.zone_name).values_list('day', flat=True))

    def test_the_day_is_closed_only_once_it_is_over_on_the_sites_clock(self):
        def in_zone(today):
            with self.at(-1):                              # 23:59:59: today not over, yesterday is
                water_services.catch_up_probe_days(timezone.now())
            self.assertEqual(self.closed(), [today - timedelta(days=1)])
            with self.at(1):                               # 00:00:01: today is over, tomorrow not begun
                water_services.catch_up_probe_days(timezone.now())
            self.assertEqual(self.closed(), [today - timedelta(days=1), today])
        self.on_each_zone(in_zone)


class WithdrawalEndTests(OnAZone, HealthTestCase):
    def withdrawal_warned(self):
        assessed = check.assess(HandlingKind.HARVEST, self.t1, local_today(self.t1), self.batch)
        return [text for text in assessed.messages() if 'medicine withdrawal' in text]

    def test_the_fish_are_held_to_the_end_of_the_last_day_and_free_on_the_first(self):
        def in_zone(today):
            self.treat(self.medicine(days=7), 9, 7)        # the last treatment day 7 days back: held through today
            with self.at(-1):
                [held] = withdrawal.of_units([self.t1]).get(self.t1.pk, [])
                self.assertEqual(held.last_day, today)
                self.assertTrue(self.withdrawal_warned())   # the handling check, as the harvest dialog asks it
            with self.at(1):
                self.assertEqual(withdrawal.of_units([self.t1]).get(self.t1.pk, []), [])
                self.assertEqual(self.withdrawal_warned(), [])
        self.on_each_zone(in_zone)


class MealDialogTests(OnAZone, FeedingTestCase):
    def test_a_meal_shown_before_midnight_and_saved_after_it_keeps_the_day_the_dialog_said(self):
        def in_zone(today):
            with self.at(-1):
                # the clock is up to a day and a half past the set-up's sign-in: more than a session waits without use
                # (7-G9, 8 hours), so the person signs in again on the evening the dialog is opened
                self.client.force_login(self.user)
                form = self.client.get(self.url(), headers={'X-Modal': '1'}).context['form']
                shown = (form['date'].value(), form['time'].value())
            self.assertEqual(shown[0], today)
            with self.at(1):
                response = self.client.post(self.url(), self.data(date=today.isoformat(), time='23:59'),
                                            headers={'X-Modal': '1'})
            self.assertEqual(response.status_code, 204)
            record = FeedingRecord.objects.latest('created_at')
            self.assertEqual((record.date, record.time.isoformat()), (today, '23:59:00'))
        self.on_each_zone(in_zone)


class PlanTodayTests(FrozenClock, OnAZone, PlanTestCase):
    """The plan's fixtures (PlanTestCase: 5 kg fed two days ago and 5 kg yesterday) recorded on the site's days, once
    the site is on its zone, as the other classes here make theirs: made in the set-up, on Bergen's UTC, "yesterday"
    was the site's today in Los Angeles between 00:00 and 08:00 UTC (main's push CI 47244183417), and today's ration
    less it was not the whole ration a curve one day later starts with.

    Run at fixed instants, never the wall clock's (it passed or failed by the hour CI ran it): this one inside 00:00 to
    08:00 UTC, when Los Angeles is still on the day before UTC's, the classes after it at the others
    (PLAN_TODAY_INSTANTS)."""
    NOW = datetime(2026, 12, 4, 3, 0, tzinfo=dt_timezone.utc)      # 19:00 on the 3rd in Los Angeles, 04:00 in Oslo

    def setUp(self):
        self.feedings = []              # held while the set-up records them, recorded on each zone (on_zone)
        super().setUp()
        self.feedings, self.held = None, self.feedings

    def record(self, kilos='12', days_ago=1, unit=None, **fields):
        if self.feedings is not None:
            self.feedings.append({'kilos': kilos, 'days_ago': days_ago, 'unit': unit, **fields})
            return None
        return super().record(kilos, days_ago, unit, **fields)

    def on_zone(self, zone):
        today = super().on_zone(zone)
        for feeding in self.held:       # self.day now counts from the site's today
            self.record(**feeding)
        # nothing recorded on the site's today: before midnight all of today's ration is left (ShareDay.left_kg)
        self.assertEqual([self.day(2), self.day(1)], sorted(
            FeedingRecord.objects.filter(unit=self.t1).values_list('date', flat=True)))
        return today

    def test_the_plans_today_is_the_sites_day_and_its_curve_does_not_jump_at_midnight(self):
        def in_zone(today):
            tomorrow = today + timedelta(days=1)
            plans = {}
            for seconds, start in ((-1, today), (1, tomorrow)):
                with self.at(seconds):
                    plan = plans[seconds] = forecast.projection(self.t1.pk, self.batch.pk)
                # today's estimate on the site's day, and the days planned from it, today the first (the owner,
                # 2026-11-30: today is planned too, what is left of its ration), one a day, read once
                days = [row['day'] for row in plan['days']]
                self.assertEqual((plan['start_day'], days[0]), (start, start), seconds)
                self.assertEqual(days, [start + timedelta(days=n) for n in range(len(days))], seconds)
            before, after = plans[-1], plans[1]
            # The plan's start is the estimate (the meals recorded: none today, so no growth), its days, today the
            # first, are fed at the plan's ration (today what is left of it: all of it, nothing recorded). A second
            # after midnight, with nothing fed or measured between, the estimate is the one
            # of a second before (it neither jumps nor starts again from the weighing), and the curve ahead is the same
            # curve one day later: the same weight and fish on each day ahead, counted from the new today.
            self.assertEqual((after['start_weight_g'], after['start_fish']),
                             (before['start_weight_g'], before['start_fish']))
            pairs = list(zip(before['days'], after['days']))
            self.assertTrue(pairs)
            self.assertEqual([(ahead['weight_g'], ahead['fish']) for _then, ahead in pairs],
                             [(then['weight_g'], then['fish']) for then, _ahead in pairs])
            self.assertEqual({ahead['day'] - then['day'] for then, ahead in pairs}, {timedelta(days=1)})
        self.on_each_zone(in_zone)


# The same test at the other instants that put the days apart: UTC's, the company's (Oslo) and the site's (Los Angeles),
# in winter and in summer, the last second before 08:00 UTC (Los Angeles' midnight in winter) included.
PLAN_TODAY_INSTANTS = {
    'LosAngelesLastSecondOfTheDayBefore': datetime(2026, 12, 4, 7, 59, 59, tzinfo=dt_timezone.utc),
    'SameDayEverywhere': datetime(2026, 12, 4, 12, 0, tzinfo=dt_timezone.utc),
    'OsloAlreadyTomorrow': datetime(2026, 12, 4, 23, 30, tzinfo=dt_timezone.utc),
    'SummerLosAngelesStillYesterday': datetime(2026, 7, 10, 5, 0, tzinfo=dt_timezone.utc),
}
for _name, _moment in PLAN_TODAY_INSTANTS.items():
    globals()[f'PlanTodayTestsAt{_name}'] = type(f'PlanTodayTestsAt{_name}', (PlanTodayTests,), {
        'NOW': _moment, '__doc__': f'PlanTodayTests with the clock held at {_moment.isoformat()}.'})


class FeedPlanTodayTests(FrozenClock, OnAZone, PlanTestCase):
    """The feed plan's today (inventory/feed_plan.py: each site's today, the need's first day) and the store's (the
    Storage overview's on hand at the end of the site's today), a second before and after the site's midnight
    (REVIEW-midnight-product-1, M1-2). Run at the plan test's fixed instants (PLAN_TODAY_INSTANTS), never the wall
    clock's."""
    NOW = PlanTodayTests.NOW

    def test_the_feed_plans_today_and_the_stores_are_the_sites_day(self):
        from django.urls import reverse

        from inventory import feed_plan, services as store
        from inventory.models import StorageLocation
        from ..models import Supplier
        from .helpers import may_record

        may_record(self.user, 'add_inventoryoperation', 'view_inventoryoperation')
        mill = Supplier.objects.create(name='Feed mill AS', code='FM', supplies=['feed'])
        location = StorageLocation.objects.create(site=self.bergen, name='Feed store', code='WH-1', kind='warehouse')

        def in_zone(today):
            store.receive(self.user, supplier=mill, day=today, lines=[(self.feed, '', None, location, D(100), None, '')])
            tomorrow = today + timedelta(days=1)
            held = {}
            for seconds, day in ((-1, today), (1, tomorrow)):
                with self.at(seconds):
                    [line] = [each for each in feed_plan.plan().lines if each.site.pk == self.bergen.pk]
                    stay = next(each for each in feed_plan.need().stays if each.unit.pk == self.t1.pk)
                    # the clock is up to a day and a half past the set-up's sign-in: more than a session waits without
                    # use (7-G9, 8 hours), so the person signs in again on that side of the midnight
                    self.client.force_login(self.user)
                    overview = self.client.get(reverse('inventory:storage'), {'ui': 'classic'}).context['summary']
                # the day the line starts on and the plan's first day are the site's day at that moment (the curve's
                # own first day, whatever is left of that day's ration: REVIEW-2 L3); the stock at the end of the day
                # that ends (the delivery of that day, less a feeding of it: the fixture's feedings are dated in the
                # set-up, on Bergen's UTC, which may be that day on this site's) is what is on hand on both sides of the
                # midnight, on the page as in the plan
                self.assertEqual((line.today, line.days[0].day, stay.curve.points[0].day), (day, day, day), seconds)
                self.assertEqual([record.on_hand for record in overview.site_items], [line.on_hand], seconds)
                held[seconds] = line.on_hand
            self.assertEqual(held[-1], held[1])
            self.assertGreater(held[1], 0)
        self.on_each_zone(in_zone)


for _name, _moment in PLAN_TODAY_INSTANTS.items():
    globals()[f'FeedPlanTodayTestsAt{_name}'] = type(f'FeedPlanTodayTestsAt{_name}', (FeedPlanTodayTests,), {
        'NOW': _moment, '__doc__': f'FeedPlanTodayTests with the clock held at {_moment.isoformat()}.'})
