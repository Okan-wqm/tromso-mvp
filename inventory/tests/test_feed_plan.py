"""The feed plan (F:/dev/balik-notes/plan/feed-plan/SPEC.md, the owner's decisions of 30.11.2026), worked by hand on a
small farm, through the reader, the page in both looks, its file and its feed-at-a-site page.

THE FARM (every site on UTC, today D0; Dn is n days ahead; nothing fed yet today, so all of today's ration is left):
  Bergen, Hall A:   T-01  batch A, 1,000 salmon of 100 g      protocol P1, target 133.1 g
                    T-02  batch A,   500 salmon of 100 g      protocol P1, a transport planned on D5 (24 h rule: no feed
                                                              on D4 and D5)
  Tromso, Sea:      T-03  batch B, 2,000 trout of 50 g        protocol P2, no target (counted over the default days)
                    T-04  batch C, 1,000 salmon of 121 g      protocol P1, target 140 g
  P1 (salmon): 0–120 g Start 2 (F1), from 120 g Grower 4 (F2). P2 (trout): 0–55 g Grower 4 (F2), from 55 g Grower 6
  (F3) with an expected mortality of 3 % a month. Every band: SFR 10 % of the body weight a day at 8 and at 12 °C, the
  water at 10 °C (so 10 %), FCR 1.00, nothing uneaten: a day's feed is 10 % of the biomass and grows the fish 10 %.
  Rules: fed on 2 days after the target, a batch without a target counted over 4 days (today the first), a warning 7
  days ahead, an order margin of 1 day.
  Delivery times: Feed mill AS 2 days (Grower 4 and Grower 6 inherit it), Start 2 its own 5 days.
  The store: Bergen 30 kg of Start 2 and 40 kg of Grower 4 (its reorder level 30 kg); Tromso 100 kg of Grower 4 and 10 kg
  of Start 2; Grower 6 never delivered.

THE NEED, by hand (kg; a day's feed = weight at the day's start × 10 % × fish ÷ 1000). Today is the plan's first day
(the production plan's one today rule): what is left of today's ration, all of it, and today's growth counts.
  A in T-01: D0 10 (F1 at 100 g, → 110) · D1 11 (F1, → 121) · D2 12.1 (F2: 121 g is in the 120 g band; → 133.1, the
             target) · D3 13.31 · D4 14.641 (the 2 days after the target; the plan ends D4)
  A in T-02: D0 5 · D1 5.5 (F1) · D2 6.05 (F2, → 133.1) · D3 6.655 · D4 fasting: nothing
  B in T-03: D0 10 (F2 at 50 g, → 55) · D1 11 (F3 at 55 g, then 3 %/month: s = 0.97^(1/30) = e^(ln 0.97 / 30)
             = e^(−0.00101531) = 0.99898521 of the fish live through each day) · D2 12.1 × s = 12.08772102 (F3, 60.5 g,
             2,000 s fish) · D3 13.31 × s² = 13.31 × 0.99797145 = 13.28299995 (F3, 66.55 g): 4 days, today the first
  C in T-04: D0 12.1 (F2 at 121 g, → 133.1) · D1 13.31 (→ 146.41 ≥ 140: reached D1) · D2 14.641 · D3 16.1051
  Per site and feed:
    Bergen F1: D0 15 · D1 16.5                               = 31.5
    Bergen F2: D2 18.15 · D3 19.965 · D4 14.641              = 52.756
    Tromso F2: D0 22.1 · D1 13.31 · D2 14.641 · D3 16.1051    = 66.1561
    Tromso F3: D1 11 · D2 12.08772102 · D3 13.28299995        = 36.37072097

THE PLAN, by hand (projected stock at each day's end = on hand − need to that day, to the last day the feed is eaten;
order by = runs out − delivery time − the order margin, 1 day here):
  Bergen F1 (30): 15, −1.5 → runs out D1 (1 day left), last eaten D1; its own 5 days: order by D1 − 5 − 1 = D−5 →
             CRITICAL (order now)
  Bergen F2 (40): 40, 40, 21.85, 1.885, −12.756 → runs out D4; below the 30 kg reorder level on D2; the supplier's
             2 days: order by D4 − 2 − 1 = D1 → WARNING (within 7 days: "Order within 1 day.")
  Tromso F3 (never delivered): 0, −11, … → runs out D1; order by D1 − 2 − 1 = D−2 → CRITICAL (order now; "never
             delivered" said beside the stock)
  Tromso F2 (100): 77.9, 64.59, 49.949, 33.8439 → not out by D3, its last day eaten → OK
  Tromso F1 (10, needed by no batch there) → OK, not needed
  Most urgent first: Bergen F1 (order by D−5), Tromso F3 (D−2), Bergen F2 (warning), then Tromso Grower 4, Tromso Start 2."""
import re
import csv
import io
import threading
import time as clock
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import formats, timezone

from core.island_props import keep, props_of, render_next
from core.models import PlatformSettings
from core.testing import NoMidnightInside, platform_settings_data
from farm.models import (
    Feed, FeedingProtocol, HandlingPlanItem, ProductionDepartment, ProductionPlan, ProtocolAssignment, ProtocolBand,
    ProtocolRate, Site, Supplier,
)
from farm.stock import services as stock_services
from farm.stock.dates import local_today, start_of
from farm.tests.helpers import make_species, may_record, point_of, role
from farm.tests.test_stock import STOCK_KEEPER, make_unit
from farm.water import services as water_services

from .. import feed_plan, feed_plan_page, services
from ..models import InventoryItem, ReorderLevel, StorageLocation
from ..templatetags.inventory import delta

D = Decimal
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')
READER = ('view_inventoryoperation', 'add_inventoryoperation', 'view_productionplan', 'add_productionplan')
S = D('0.97') ** (D(1) / 30)
SIX = D('0.000001')


def shown(day):
    return formats.date_format(day, 'DATE_FORMAT')

def said_in(canary, text):
    """Whether `canary` is in `text` as a word of its own: no letter or digit on either side. A page's random tokens (its
    CSRF token, a run of letters and digits) can hold 'XQZ' by chance (run 48986048257, shard 7: …TZXQZge…), never as
    a word (R4-L3 of REVIEW-4 of core-fixes-3)."""
    return re.search(rf'(?<![A-Za-z0-9]){re.escape(canary)}(?![A-Za-z0-9])', text) is not None



class FeedPlanWorld(NoMidnightInside):
    """The farm of the module's docstring, on a clock of its own: no midnight falls between its set-up, which reads
    today, and its tests, which let the plan read it again (REVIEW-2 M1)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('ola', 'ola@example.com', 'eski-sifre-123')
        self.user.groups.add(role('Planner', *STOCK_KEEPER, *READER))
        self.client.force_login(self.user)
        PlatformSettings.objects.update(feed_plan_margin_days=2, feed_plan_default_days=4, feed_plan_warning_days=7,
                                        feed_plan_order_margin_days=1)
        self.bergen = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.tromso = Site.objects.create(name='Tromso', code='TR', timezone='UTC')
        hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        sea = ProductionDepartment.objects.create(site=self.tromso, name='Sea', code='SE')
        self.t1, self.t2 = make_unit('T-01', hall), make_unit('T-02', hall)
        self.t3, self.t4 = make_unit('T-03', sea), make_unit('T-04', sea)
        self.today = local_today(self.t1)
        self.salmon = make_species()
        self.trout = make_species('RBT', 'Rainbow trout', 'Oncorhynchus mykiss', local_name='', saltwater=False)
        self.mill = Supplier.objects.create(name='Feed mill AS', code='FM', supplies=['feed'], lead_time_days=2)
        self.f1 = Feed.objects.create(name='Start 2', code='ST-2', feed_type='starter', manufacturer=self.mill,
                                      lead_time_days=5)
        self.f2 = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower', manufacturer=self.mill)
        self.f3 = Feed.objects.create(name='Grower 6', code='GR-6', feed_type='grower', manufacturer=self.mill)
        p1 = self.protocol('Salmon', self.salmon, [(0, 120, self.f1, None), (120, None, self.f2, None)])
        p2 = self.protocol('Trout', self.trout, [(0, 55, self.f2, None), (55, None, self.f3, D(3))])
        for unit, protocol in ((self.t1, p1), (self.t2, p1), (self.t3, p2), (self.t4, p1)):
            ProtocolAssignment.objects.create(protocol=protocol, unit=unit, valid_from=self.day(10))
            self.water(unit)
        may_record(self.user, 'add_stockoperation')
        self.a = self.stock([(self.t1, 1000, '100'), (self.t2, 500, '100')], self.salmon)
        self.b = self.stock([(self.t3, 2000, '50')], self.trout)
        self.c = self.stock([(self.t4, 1000, '121')], self.salmon)
        ProductionPlan.objects.create(batch=self.a, target_weight_g=D('133.1'))
        ProductionPlan.objects.create(batch=self.c, target_weight_g=D(140))
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-5), unit=self.t2, batch=self.a)
        self.bergen_store = StorageLocation.objects.create(site=self.bergen, name='Feed store', code='WH-1',
                                                           kind='warehouse')
        self.tromso_store = StorageLocation.objects.create(site=self.tromso, name='Tromso store', code='TR-1',
                                                           kind='warehouse')
        self.receive(self.f1, 30, self.bergen_store)
        self.receive(self.f2, 40, self.bergen_store)
        self.receive(self.f2, 100, self.tromso_store)
        self.receive(self.f1, 10, self.tromso_store)
        ReorderLevel.objects.create(location=self.bergen_store, item=InventoryItem.objects.get(feed=self.f2),
                                    level=D(30))

    def day(self, days_ago):
        return self.today - timedelta(days=days_ago)

    def ahead(self, days):
        return self.today + timedelta(days=days)

    def protocol(self, name, species, bands):
        protocol = FeedingProtocol.objects.create(name=name, species=species, expected_fcr=D('1.00'), status='active',
                                                  fcr_between='step', uneaten_between='step', sfr_between='step')
        for low, high, feed, mortality in bands:
            band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=D(low),
                                               max_weight_g=None if high is None else D(high), feed=feed,
                                               meals_per_day=4, mortality_pct_month=mortality)
            for column in ('8', '12'):
                ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(10))
        return protocol

    def water(self, unit):
        """Today's water of `unit` at 10 °C: two hours ago, or the first moment of the unit's today when that is later.
        Just after a midnight, "two hours ago" was the day before, and a test's own reading of that day lost to it as the
        newer (inventory/tests/test_outside_to_the_reader.py, the midnight check's legs of run 49122383435)."""
        may_record(self.user, 'add_watermeasurement')
        measured_at = max(timezone.now() - timedelta(hours=2), start_of(local_today(unit), unit))
        water_services.record(self.user, point=point_of(unit), measured_at=measured_at, source='manual',
                              values={'temperature_c': D(10)})

    def stock(self, lines, species):
        operation = stock_services.record_input(self.user, species=species, input_stage='smolt', origin='own_hatchery',
                                                day=self.day(2), lines=[(unit, count, D(weight))
                                                                        for unit, count, weight in lines])
        return operation.movements.first().batch

    def receive(self, feed, kilos, location):
        services.receive(self.user, supplier=self.mill, day=self.day(1),
                         lines=[(feed, '', None, location, D(kilos), None, '')])

    def line(self, plan, site, feed):
        return next(line for line in plan.lines if line.site == site and line.feed == feed)


class NeedTests(FeedPlanWorld, TestCase):
    def test_the_need_per_site_feed_and_day_is_the_hand_worked_one(self):
        need = feed_plan.need()
        found = need.by_site_feed_day()
        d = self.ahead
        self.assertEqual(found[(self.bergen.pk, self.f1.pk)], {d(0): D(15), d(1): D('16.5')})
        self.assertEqual(found[(self.bergen.pk, self.f2.pk)], {d(2): D('18.15'), d(3): D('19.965'), d(4): D('14.641')})
        self.assertEqual(found[(self.tromso.pk, self.f2.pk)], {d(0): D('22.1'), d(1): D('13.31'), d(2): D('14.641'),
                                                               d(3): D('16.1051')})
        f3 = found[(self.tromso.pk, self.f3.pk)]
        self.assertEqual(sorted(f3), [d(1), d(2), d(3)])
        self.assertEqual(f3[d(1)], D(11))
        self.assertEqual(f3[d(2)].quantize(SIX), D('12.087721'))          # 12.1 × s
        self.assertEqual(f3[d(3)].quantize(SIX), D('13.283000'))          # 13.31 × s²
        self.assertEqual(f3[d(2)], D('12.1') * S)
        self.assertEqual(len(found), 4)                                    # nothing else is needed anywhere

    def test_each_batch_in_a_unit_is_counted_to_its_target_and_the_margin_or_the_default_days(self):
        stays = {(stay.unit.code, stay.batch.pk): stay for stay in feed_plan.need().stays}
        a1, a2, b, c = (stays[('T-01', self.a.pk)], stays[('T-02', self.a.pk)], stays[('T-03', self.b.pk)],
                        stays[('T-04', self.c.pk)])
        self.assertEqual((a1.reached, a1.end, a2.reached, a2.end), (self.ahead(2), self.ahead(4), self.ahead(2),
                                                                     self.ahead(4)))
        self.assertEqual((c.reached, c.end, c.target_g), (self.ahead(1), self.ahead(3), D(140)))
        self.assertEqual((b.reached, b.end, b.target_g, b.why), (None, self.ahead(3), None, ''))
        # today is each plan's first day; 4 default days are today and the 3 after it
        self.assertEqual([point.day for point in b.curve.points], [self.ahead(day) for day in range(4)])
        # the fasting day before the transport gives nothing, and the fish do not grow on it
        fasting = [point for point in a2.curve.points if point.fasting]
        self.assertEqual([point.day for point in fasting], [self.ahead(4)])
        self.assertEqual({point.feed_kg for point in fasting}, {D(0)})
        self.assertEqual(a2.curve.points[-1].weight_g, D('146.41'))
        # the mortality lowers the fish, never the average
        self.assertEqual(b.curve.points[-1].weight_g, D('73.205'))           # 66.55 g grown 10 % on D4
        self.assertEqual(b.curve.points[-1].fish.quantize(SIX), (2000 * S ** 3).quantize(SIX))   # 1,993.917427 fish

    def test_the_plain_need_is_for_a_service_ids_as_text_and_the_same_kilos(self):
        need = feed_plan.need()
        plain = feed_plan.plain()
        self.assertEqual(plain['rules'], {'margin_days': 2, 'default_days': 4, 'warning_days': 7,
                                          'order_margin_days': 1})
        self.assertTrue(plain['complete'])                 # no batch is left out: none is in confidential work
        self.assertEqual(sum((row['kg'] for row in plain['rows']), D(0)),
                         sum((kg for days in need.by_site_feed_day().values() for kg in days.values()), D(0)))
        first = plain['rows'][0]
        self.assertEqual((first['site'], first['feed'], first['day'], first['kg']),
                         ('Bergen', 'Grower 4', self.ahead(2), D('18.15')))
        self.assertEqual(first['site_id'], str(self.bergen.pk))
        self.assertEqual({row['batch'] for row in plain['stays']}, {self.a.code, self.b.code, self.c.code})

    def test_the_reader_reads_and_writes_nothing_else(self):
        with CaptureQueriesContext(connection) as queries:
            feed_plan.plan()
        self.assertTrue(queries.captured_queries)
        writes = [query['sql'] for query in queries.captured_queries
                  if not query['sql'].lstrip().upper().startswith(('SELECT', 'SAVEPOINT', 'RELEASE', 'SET'))]
        self.assertEqual(writes, [])


class TodayTests(FeedPlanWorld, TestCase):
    """Today is the production plan's first day (farm/harvest/forecast.py, the owner's rule of 2026-11-30): its need is what
    is left of the meal board's ration, counted once, whatever the plan does from tomorrow."""

    def test_the_need_today_is_the_production_plans_today(self):
        # 2 kg of Start 2 recorded today in T-01, one meal of the band's 4: the estimate grows 2 kg ÷ FCR 1 = 2 g a fish
        # (102 g); the ration there is 102 kg × 10 % = 10.2 kg, 2.55 kg a meal; the meal recorded counts the 2.5 kg meal
        # of the ration it was given at (10 kg ÷ 4), so the day's calculated ration is 2.5 + 3 × 2.55 = 10.15 kg, and
        # what is left of it, 10.15 − 2 = 8.15 kg, is today's need (ShareDay.left_kg)
        from farm.feeding import services as feeding_services
        from farm.harvest import forecast
        may_record(self.user, 'add_feedingrecord')
        feeding_services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.f1, amount_kg=D(2))
        first = forecast.plan_of(self.t1, self.a.pk).forecast.curve.points[0]
        self.assertEqual((first.day, first.feed, first.feed_kg), (self.today, self.f1, D('8.15')))
        stay = next(each for each in feed_plan.need().stays if each.key == (self.t1.pk, self.a.pk))
        today = [(feed_id, kg) for day, feed_id, kg in stay.days() if day == self.today]
        self.assertEqual(today, [(first.feed.pk, first.feed_kg)])          # once, and the same kilos

    def test_a_batch_at_its_target_already_is_fed_today(self):
        # C weighs 121 g; a 121 g target with no margin: reached today, and today's ration still counted (REVIEW-3 P3-3)
        PlatformSettings.objects.update(feed_plan_margin_days=0)
        ProductionPlan.objects.filter(batch=self.c).update(target_weight_g=D(121))
        c = next(stay for stay in feed_plan.need().stays if stay.batch == self.c)
        self.assertEqual((c.reached, list(c.days())), (self.today, [(self.today, self.f2.pk, D('12.1'))]))
        # today is the plan's own first day (the old feed plan's curve began tomorrow and had no day here)
        self.assertEqual([(point.day, point.feed_kg) for point in c.curve.points], [(self.today, D('12.1'))])

    def test_a_plan_that_stops_from_tomorrow_keeps_todays_need(self):
        # a temperature profile of 20 °C for T-04, outside its table (8-12 °C): today is read at the measured 10 °C, as
        # the meal board reads it, so today's 12.1 kg count; from tomorrow the plan stops, and says so
        from farm.models import TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint
        profile = TemperatureProfile.objects.create(name='Warm', species=self.salmon, status='active')
        TemperatureProfilePoint.objects.create(profile=profile, weight_g=D(0), temperature_c=D(20))
        TemperatureProfileAssignment.objects.create(profile=profile, unit=self.t4, valid_from=self.day(10))
        c = next(stay for stay in feed_plan.need().stays if stay.batch == self.c)
        self.assertEqual(list(c.days()), [(self.today, self.f2.pk, D('12.1'))])
        self.assertEqual([(point.day, point.feed_kg) for point in c.curve.points], [(self.today, D('12.1'))])
        self.assertTrue(c.why.startswith(f'Counted to {shown(self.today)} only: '), c.why)
        self.assertEqual(self.line(feed_plan.plan(), self.tromso, self.f2).status, 'warning')

    def test_a_batch_planned_at_a_stand_in_temperature_is_said_where_its_feed_is_planned(self):
        # T-05 has fish and a protocol but no temperature measured and no profile: its ration reads the default
        # temperature for rations (10.0 °C), so it is planned (100 fish of 100 g: 1 kg of Start 2 today), and the feed
        # plan says so, as every page that plans its feed does (the owner, 2026-12-01)
        unit = make_unit('T-05', self.t1.production_department)
        ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=unit,
                                          valid_from=self.day(10))
        batch = self.stock([(unit, 100, '100')], self.salmon)
        stay = next(each for each in feed_plan.need().stays if each.batch == batch)
        self.assertEqual(next(stay.days()), (self.today, self.f1.pk, D(1)))
        note = 'no temperature measured: plan at 10.0 °C, the default setting — record a temperature'
        self.assertEqual(str(stay.planned.stand_in_note), note)
        drill = reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f1.pk])
        with override_settings(ISLANDS_MANIFEST=MANIFEST):
            for url in (reverse('inventory:feed_plan'), drill):
                for look in ('classic', 'next'):
                    html = self.client.get(url, {'ui': look}).content.decode()
                    said = html if look == 'classic' else str(props_of(html, 'list-page'))
                    self.assertIn('1 batch is planned at a water temperature not measured now.', said, (url, look))
                    self.assertIn(f'T-05 · {batch.code}: {note}', said, (url, look))
            # beside the batch among those that eat the feed, a warning line of its own
            props = props_of(self.client.get(drill, {'ui': 'next'}).content.decode(), 'list-page')
            [eaters] = [section for section in props['sections'] if section['key'] == 'eaters']
            row = next(row for row in eaters['rows'] if row['cells']['unit']['text'] == f'T-05 · {batch.code}')
            self.assertEqual(row['cells']['unit']['alert'], {'kind': 'warning', 'text': note})
        # the world's own batches have water measured: none of them is said
        self.assertEqual([each.unit for each in feed_plan.need().stays if each.planned.stand_in_note], [unit])
        # and a batch read at a measured temperature says it, held, among those that eat the feed
        props = props_of(self.client.get(reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f2.pk]),
                                         {'ui': 'next'}).content.decode(), 'list-page')
        [eaters] = [section for section in props['sections'] if section['key'] == 'eaters']
        t1 = next(row for row in eaters['rows'] if row['cells']['unit']['text'] == f'T-01 · {self.a.code}')
        self.assertIn('10.0 °C, measured, held', t1['cells']['unit']['sub'])
        self.assertNotIn('alert', t1['cells']['unit'])

    def test_how_it_is_worked_out_says_one_day_and_many_days(self):
        PlatformSettings.objects.update(feed_plan_margin_days=1, feed_plan_default_days=1)
        with override_settings(ISLANDS_MANIFEST=MANIFEST):
            html = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).content.decode()
        self.assertIn('reaches its target weight, and 1 day more. A batch without a target over 1 day, today the first.', html)
        self.assertIn('less the feed’s delivery time and 1 day more. A warning comes 7 days before.', html)
        self.assertIn('has no target weight: its feed is counted over 1 day.', html)

    def test_the_default_days_are_today_and_the_days_after_it(self):
        PlatformSettings.objects.update(feed_plan_default_days=5)
        b = next(stay for stay in feed_plan.need().stays if stay.batch == self.b)
        self.assertEqual([point.day for point in b.curve.points], [self.ahead(day) for day in range(5)])


class PlanTests(FeedPlanWorld, TestCase):
    def test_each_feed_at_each_site_runs_out_and_is_ordered_by_the_hand_worked_day(self):
        plan = feed_plan.plan()
        d = self.ahead
        f1 = self.line(plan, self.bergen, self.f1)
        # to the last day it is eaten (D2: batch A eats Grower 4 from 120 g on), not to the batches' last day (FP1-5)
        self.assertEqual([each.stock_kg for each in f1.days], [D(15), D('-1.5')])
        self.assertEqual((f1.on_hand, f1.need_today, f1.need_kg, f1.runs_out, f1.days_left, f1.horizon, f1.lead.days,
                          f1.lead.source, f1.order_by, f1.status),
                         (D(30), D(15), D('31.5'), d(1), 1, d(1), 5, 'feed', d(-5), 'critical'))
        self.assertEqual(f1.why, 'Order now: the delivery time is longer than the stock lasts.')
        f2 = self.line(plan, self.bergen, self.f2)
        self.assertEqual([each.stock_kg for each in f2.days], [D(40), D(40), D('21.85'), D('1.885'), D('-12.756')])
        self.assertEqual((f2.need_today, f2.runs_out, f2.below_reorder, f2.reorder_kg, f2.lead.days, f2.lead.source,
                          f2.order_by, f2.status, f2.why),
                         (D(0), d(4), d(2), D(30), 2, 'supplier', d(1), 'warning', 'Order within 1 day.'))
        f3 = self.line(plan, self.tromso, self.f3)
        self.assertEqual((f3.on_hand, f3.stocked, f3.runs_out, f3.order_by, f3.status, f3.why),
                         (D(0), False, d(1), d(-2), 'critical', 'Order now: the delivery time is longer than the stock '
                                                                'lasts.'))
        tf2 = self.line(plan, self.tromso, self.f2)
        self.assertEqual([each.stock_kg for each in tf2.days], [D('77.9'), D('64.59'), D('49.949'), D('33.8439')])
        self.assertEqual((tf2.runs_out, tf2.order_by, tf2.days_left, tf2.horizon, tf2.status), (None, None, None, d(3),
                                                                                                  'ok'))
        tf1 = self.line(plan, self.tromso, self.f1)
        self.assertEqual((tf1.on_hand, tf1.needed, tf1.status, [each.day for each in tf1.days]),
                         (D(10), False, 'ok', [d(0)]))
        self.assertEqual([(line.site.code, line.feed.code) for line in plan.lines],
                         [('BG', 'ST-2'), ('TR', 'GR-6'), ('BG', 'GR-4'), ('TR', 'GR-4'), ('TR', 'ST-2')])

    def test_the_eaters_of_a_feed_are_the_batches_in_units_with_their_kilos_and_days(self):
        f2 = self.line(feed_plan.plan(), self.tromso, self.f2)
        eaters = {(eater.stay.unit.code, eater.stay.batch.pk): eater for eater in f2.eaters}
        self.assertEqual(set(eaters), {('T-03', self.b.pk), ('T-04', self.c.pk)})
        b, c = eaters[('T-03', self.b.pk)], eaters[('T-04', self.c.pk)]
        self.assertEqual((b.kg, b.first, b.last), (D(10), self.ahead(0), self.ahead(0)))
        self.assertEqual((c.kg, c.first, c.last), (D('56.1561'), self.ahead(0), self.ahead(3)))

    def test_a_delivery_time_changed_on_the_supplier_moves_the_order_by_day_of_the_feeds_that_inherit_it(self):
        Supplier.objects.filter(pk=self.mill.pk).update(lead_time_days=1)
        plan = feed_plan.plan()
        f2 = self.line(plan, self.bergen, self.f2)
        self.assertEqual((f2.order_by, f2.lead.source), (self.ahead(2), 'supplier'))       # D4 − 1 − 1
        self.assertEqual(self.line(plan, self.bergen, self.f1).order_by, self.ahead(-5))    # its own 5 days stand

    def test_the_rules_are_the_platform_settings(self):
        PlatformSettings.objects.update(feed_plan_margin_days=0, feed_plan_warning_days=1)
        plan = feed_plan.plan()
        # batch A now ends on its target day D2: Bergen's Grower 4 needs 18.15 kg and never runs out
        f2 = self.line(plan, self.bergen, self.f2)
        self.assertEqual((f2.need_kg, f2.runs_out, f2.status), (D('18.15'), None, 'ok'))
        PlatformSettings.objects.update(feed_plan_margin_days=2, feed_plan_order_margin_days=0)
        f2 = self.line(feed_plan.plan(), self.bergen, self.f2)
        self.assertEqual((f2.order_by, f2.status), (self.ahead(2), 'ok'))     # two days out, past the 1-day warning
        PlatformSettings.objects.update(feed_plan_order_margin_days=2)       # the owner's default
        f2 = self.line(feed_plan.plan(), self.bergen, self.f2)
        self.assertEqual((f2.order_by, f2.status), (self.ahead(0), 'critical'))   # D4 − 2 − 2: today
        # a batch without a target is walked no further than the production plans' horizon (FP1-4): H days, today
        # the first, so to today + H − 1
        PlatformSettings.objects.update(feed_plan_default_days=3650, plan_horizon_days=7)
        b = next(stay for stay in feed_plan.need().stays if stay.batch == self.b)
        self.assertEqual(b.end, self.ahead(6))

    def test_a_plan_that_stops_is_counted_to_its_stop_said_and_its_rows_warned(self):
        ProtocolAssignment.objects.filter(unit=self.t3).delete()
        plan = feed_plan.plan()
        [stopped] = [stay for stay in plan.need.stays if stay.why]
        # T-03's fish have no protocol: today's meals and every day ahead are not counted, and its site's rows say so
        self.assertEqual((stopped.unit, stopped.end, list(stopped.days())), (self.t3, self.today, []))
        self.assertEqual(stopped.why, f'Counted to {shown(self.today)} only: No protocol is assigned to these fish.')
        tf2 = self.line(plan, self.tromso, self.f2)
        self.assertEqual((tf2.need_kg, tf2.incomplete, tf2.status, tf2.why),
                         (D('56.1561'), (stopped,), 'warning', 'Incomplete: the feed of a batch here is not fully counted.'))
        self.assertEqual(self.line(plan, self.bergen, self.f2).incomplete, ())

    def test_a_stop_inside_the_safety_margin_is_no_gap(self):
        # batch C reaches its 140 g target on D1 (146.41 g); a last band ending at 150 g stops it on D3 (161.05 g after
        # D2): inside the margin, after the target, said as a note, never as "incomplete" (FP1-6)
        ProtocolBand.objects.filter(protocol__name='Salmon', min_weight_g=120).update(max_weight_g=D(150))
        plan = feed_plan.plan()
        c = next(stay for stay in plan.need.stays if stay.batch == self.c)
        self.assertEqual((c.reached, c.end, c.why), (self.ahead(1), self.ahead(2), ''))
        self.assertTrue(c.margin_why.startswith(f'Fed on to {shown(self.ahead(2))} only: '), c.margin_why)
        tf2 = self.line(plan, self.tromso, self.f2)
        self.assertEqual((tf2.incomplete, tf2.status), ((), 'ok'))

    def test_the_status_follows_the_order_by_day(self):
        line = feed_plan.Line(self.bergen, self.f2, self.today, D(5), True, days=(
            feed_plan.Day(self.today, D(6), D(-1)),))
        self.assertEqual((line.runs_out, line.days_left, line.status, line.why),
                         (self.today, 0, 'critical', 'Runs out today.'))
        nameless = Feed.objects.create(name='No mill', code='NM', feed_type='grower')
        line = feed_plan.Line(self.bergen, nameless, self.today, D(5), True, days=(
            feed_plan.Day(self.today, D(1), D(4)), feed_plan.Day(self.ahead(1), D(6), D(-2))))
        self.assertEqual((line.lead.days, line.order_by, line.status, line.why),
                         (None, None, 'warning', 'No delivery time: set one on the feed or its manufacturer.'))
        line = feed_plan.Line(self.bergen, self.f2, self.today, D(5), True, days=(
            feed_plan.Day(self.today, D(1), D(4)), feed_plan.Day(self.ahead(1), D(1), D(3))))
        self.assertEqual((line.runs_out, line.days_left, line.status, line.why), (None, None, 'ok', ''))
        # nothing on hand and first needed on D20: order by D20 − 2 − 1 = D17, past the 7 warning days: not red today
        far = tuple([feed_plan.Day(self.ahead(day), D(0), D(0)) for day in range(20)] + [
            feed_plan.Day(self.ahead(20), D(4), D(-4))])
        line = feed_plan.Line(self.bergen, self.f2, self.today, D(0), False, days=far, order_margin_days=1)
        self.assertEqual((line.runs_out, line.order_by, line.status, line.why), (self.ahead(20), self.ahead(17), 'ok', ''))
        # first needed on D8: order by D5, within the 7 warning days
        near = tuple([feed_plan.Day(self.ahead(day), D(0), D(0)) for day in range(8)] + [
            feed_plan.Day(self.ahead(8), D(4), D(-4))])
        line = feed_plan.Line(self.bergen, self.f2, self.today, D(0), False, days=near, order_margin_days=1)
        self.assertEqual((line.order_by, line.status, line.why), (self.ahead(5), 'warning', 'Order within 5 days.'))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class PageTests(FeedPlanWorld, TestCase):
    url = reverse('inventory:feed_plan')

    def test_the_page_totals_are_the_readers(self):
        need = feed_plan.need().by_site_feed_day()
        page = self.client.get(self.url, {'ui': 'classic'})
        self.assertEqual(page.status_code, 200)
        lines = page.context['lines']
        for line in lines:
            self.assertEqual(line.need_kg, sum(need.get((line.site.pk, line.feed.pk), {}).values(), D(0)))
        self.assertEqual(sum((line.need_kg for line in lines), D(0)),
                         sum((kg for days in need.values() for kg in days.values()), D(0)))
        self.assertEqual(len(lines), 5)

    def test_both_looks_say_the_rows_the_notices_and_the_rules(self):
        drill = reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f1.pk])
        for look in ('classic', 'next'):
            page = self.client.get(self.url, {'ui': look})
            html = page.content.decode()
            said = html if look == 'classic' else str(props_of(html, 'list-page'))
            # a notice's lines, never its dict's own items (the template reads them by key)
            self.assertNotIn('(&#x27;tone&#x27;', html)
            self.assertIn(f'<li>T-03 · {self.b.code}</li>' if look == 'classic' else f"'text': 'T-03 · {self.b.code}'", said)
            # the feed's name on one line: its space unbreaking (a dict's text says it as \xa0)
            self.assertIn('Start\xa02' if look == 'classic' else 'Start\\xa02', said)
            for text in ('Order now: the delivery time is longer than the stock lasts.', '31.5 kg',
                         shown(self.ahead(1)), shown(self.ahead(-5)), '5 days', 'this feed', 'supplier',
                         'Never delivered to the store', 'Order within 1 day.',
                         f'Below the reorder level on {shown(self.ahead(2))}', 'Enough for the days planned', 'Not needed',
                         'Not counted', 'Orders not delivered yet: the store knows them when they are received.',
                         'has no target weight: its feed is counted over 4 days.',
                         f'T-03 · {self.b.code}', 'and 2 days more. A batch without a target over 4 days',
                         'Set target', drill):
                self.assertIn(text, said, (look, text))
            # the charts: the shared charts island (core/chartprops.py), after the list, a chart per row with a need
            # (Tromso's Start 2 has none), its projected stock a day at a time on a time axis of whole days
            charts = props_of(html, 'charts')
            self.assertEqual(len(charts['charts']), 4)
            first = charts['charts'][0]
            self.assertEqual((first['title'], first['series'][0]['values'], len(first['times']), first['axis']['daily'],
                              first['span']), ('Start 2 · Bergen', [15.0, -1.5], 2, True, 6))
            self.assertEqual(first['guides'], [{'value': 0.0, 'label': 'Zero'}])
            self.assertEqual([marker['label'] for marker in first['markers']],
                             [f'Order by {shown(self.ahead(-5))}', f'Runs out on {shown(self.ahead(1))}'])
            self.assertIn(['Status', 'Critical'], first['said'])
            second = next(each for each in charts['charts'] if each['title'] == 'Grower 4 · Bergen')
            self.assertEqual(second['guides'], [{'value': 0.0, 'label': 'Zero'}, {'value': 30.0, 'label': 'Reorder level'}])

    def test_a_site_filter_and_the_file_of_every_day(self):
        page = self.client.get(self.url, {'ui': 'classic', 'site': str(self.tromso.pk)})
        self.assertEqual({line.site for line in page.context['lines']}, {self.tromso})
        response = self.client.get(self.url, {'site': str(self.tromso.pk), 'format': 'csv'})
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(rows[0], ['site', 'feed_code', 'feed', 'date', 'need_kg', 'projected_stock_kg', 'on_hand_kg',
                                   'reorder_level_kg', 'lead_time_days', 'lead_time_source', 'runs_out_on', 'order_by',
                                   'status', 'runs_out_without_expiring_lots_on', 'order_kg', 'order_arrives_on',
                                   'order_covers_to', 'missing_before_it_arrives_kg', 'order_note'])
        f3 = [row for row in rows[1:] if row[1] == 'GR-6']
        self.assertEqual([(row[3], row[4], row[5]) for row in f3], [
            (self.ahead(0).isoformat(), '0.000', '0.000'), (self.ahead(1).isoformat(), '11.000', '-11.000'),
            (self.ahead(2).isoformat(), '12.088', '-23.088'), (self.ahead(3).isoformat(), '13.283', '-36.371')])
        self.assertEqual(f3[0][8:13], ['2', 'supplier', self.ahead(1).isoformat(), self.ahead(-2).isoformat(),
                                       'critical'])
        self.assertEqual(len(rows) - 1, 4 + 4 + 1)       # Tromso: Grower 6 and Grower 4 to D3, Start 2 today only
        unknown = self.client.get(self.url, {'ui': 'classic', 'site': 'not-a-site'})
        self.assertEqual(len(unknown.context['lines']), 5)    # an unknown site is no filter

    def test_a_feeds_name_is_no_formula_in_the_file(self):
        """HRP-C5: a feed named "=1+0" was a formula to the spreadsheet that opened it; a projected stock below zero is a number."""
        Feed.objects.filter(code='GR-6').update(name='=1+0')
        rows = list(csv.reader(io.StringIO(self.client.get(self.url, {'format': 'csv'}).content.decode())))
        named = [row for row in rows if row[1] == 'GR-6']
        self.assertEqual({row[2] for row in named}, {"'=1+0"})
        self.assertIn('-11.000', [row[5] for row in named])

    def test_the_file_for_a_spreadsheet_of_the_readers_language(self):
        """HRP-C4: beside the program's file, on both pages."""
        norwegian = {'accept-language': 'nb'}
        for page in (self.url, reverse('inventory:feed_plan_line', args=[self.tromso.pk, Feed.objects.get(code='GR-6').pk])):
            for look in ('classic', 'next'):
                self.assertContains(self.client.get(page, {'ui': look}), 'format=excel')
            response = self.client.get(page, {'format': 'excel'}, headers=norwegian)
            self.assertIn('-excel.csv', response['Content-Disposition'])
            text = response.content.decode()
            self.assertTrue(text.startswith('\ufeffsite;feed_code;feed;date;need_kg;'))
            rows = list(csv.reader(io.StringIO(text), delimiter=';'))
            self.assertIn((self.ahead(1).isoformat(), '11,000', '-11,000'),
                          [(row[3], row[4], row[5]) for row in rows if row[1] == 'GR-6'])

    def test_a_feed_at_a_site_shows_its_eaters_its_days_and_its_chart(self):
        url = reverse('inventory:feed_plan_line', args=[self.tromso.pk, self.f2.pk])
        growth = reverse('farm:production_plan', args=[self.t4.pk, self.c.pk])
        for look in ('classic', 'next'):
            html = self.client.get(url, {'ui': look}).content.decode()
            said = html if look == 'classic' else str(props_of(html, 'list-page'))
            for text in ('Batches in units that eat it', f'T-04 · {self.c.code}', growth, '56.16 kg',
                         f'T-03 · {self.b.code}', '10 kg', 'No target', '33.84 kg', 'Day by day'):
                self.assertIn(text, said, (look, text))
            self.assertEqual([chart['span'] for chart in props_of(html, 'charts')['charts']], [12])
        # the target as entered, to its last decimal (FP1-12)
        self.assertIn('133.1 g, reached on', self.client.get(reverse(
            'inventory:feed_plan_line', args=[self.bergen.pk, self.f2.pk]), {'ui': 'classic'}).content.decode())
        rows = list(csv.reader(io.StringIO(self.client.get(url, {'format': 'csv'}).content.decode())))
        self.assertEqual([row[5] for row in rows[1:]], ['77.900', '64.590', '49.949', '33.844'])
        self.assertEqual(self.client.get(reverse('inventory:feed_plan_line', args=[self.tromso.pk, self.mill.pk]))
                         .status_code, 404)

    def test_read_with_the_storage_right_and_linked_from_storage_feeding_and_the_production_plans(self):
        stranger = get_user_model().objects.create_user('per', 'per@example.com', 'eski-sifre-123')
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f1.pk]))
                         .status_code, 403)
        self.client.force_login(self.user)
        for page, look in ((reverse('inventory:storage'), 'classic'), (reverse('inventory:storage'), 'next'),
                           (reverse('farm:productionplan_list'), 'classic')):
            self.assertContains(self.client.get(page, {'ui': look}), f'href="{self.url}"')
        props = props_of(self.client.get(reverse('farm:productionplan_list'), {'ui': 'next'}).content.decode(),
                         'list-page')
        self.assertIn(self.url, str(props['foot']))
        menu = self.client.get(reverse('inventory:storage')).content.decode()
        self.assertIn(f'href="{self.url}"', menu)

    def test_who_has_the_storage_right_alone_sees_no_fish_figures_of_the_batches(self):
        # FP1-7: the fish, their weight and their target are the production plans' figures
        keeper = get_user_model().objects.create_user('siri', 'siri@example.com', 'eski-sifre-123')
        keeper.groups.add(role('Store reader', 'view_inventoryoperation'))
        self.client.force_login(keeper)
        url = reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f2.pk])
        for look in ('classic', 'next'):
            html = self.client.get(url, {'ui': look}).content.decode()
            said = html if look == 'classic' else str(props_of(html, 'list-page'))
            self.assertIn(f'T-01 · {self.a.code}', said)
            self.assertIn('40.05 kg', said)
            for hidden in ('Average now', '1,000', '133.1 g'):
                self.assertNotIn(hidden, said, (look, hidden))

    def test_cleaner_fish_beside_production_fish_are_said_not_counted(self):
        for look in ('classic', 'next'):
            html = self.client.get(self.url, {'ui': look}).content.decode()
            self.assertIn('Nor the feed of cleaner fish kept beside production fish.',
                          html if look == 'classic' else str(props_of(html, 'list-page')))

    def test_cleaner_fish_alone_in_a_tank_are_its_fish_and_their_feed_is_planned(self):
        """FED-C1: 1,000 lumpfish of 50 g alone in a tank in Bergen on a table of 10 % at FCR 1.00 eat 5, 5.5, 6.05 and
        6.655 kg over the 4 days the plan looks ahead without a target; the need said nothing of them."""
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', local_name='Rognkjeks', freshwater=False,
                            cleaner_fish_type='lumpfish')
        block = Feed.objects.create(name='Lumpfish block', code='LB', feed_type='grower', manufacturer=self.mill)
        tank = make_unit('T-09', self.t1.production_department, water_type='saltwater')
        ProtocolAssignment.objects.create(protocol=self.protocol('Lumpfish', lump, [(0, None, block, None)]), unit=tank,
                                          valid_from=self.day(10))
        self.water(tank)
        batch = self.stock([(tank, 1000, '50')], lump)
        need = feed_plan.need()
        self.assertEqual(need.by_site_feed_day()[(self.bergen.pk, block.pk)],
                         {self.ahead(0): D(5), self.ahead(1): D('5.5'), self.ahead(2): D('6.05'), self.ahead(3): D('6.655')})
        self.assertEqual([stay.batch for stay in need.stays if stay.unit == tank], [batch])
        from farm.harvest import forecast
        self.assertEqual(forecast.plan_of(tank, batch.pk).forecast.curve.points[0].feed_kg, D(5))     # and its growth plan

    def test_the_page_stays_fast_and_its_queries_do_not_grow_with_its_rows(self):
        started = clock.perf_counter()
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url, {'ui': 'next'})
        first = clock.perf_counter() - started
        for index in range(6):          # six more batches in six more units
            unit = make_unit(f'T-1{index}', self.t1.production_department)
            ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=unit,
                                              valid_from=self.day(10))
            self.water(unit)
            self.stock([(unit, 1000, '100')], self.salmon)
        started = clock.perf_counter()
        with CaptureQueriesContext(connection) as more:
            self.client.get(self.url, {'ui': 'next'})
        second = clock.perf_counter() - started
        print(f'\nfeed plan page: 4 batches in units {first:.2f} s, {len(few)} queries; '
              f'10 batches in units {second:.2f} s, {len(more)} queries')
        self.assertLessEqual(len(more), len(few) + 2)       # flat: 6 more batches add no query of their own


class LeadTimeFormTests(FeedPlanWorld, TestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Buyer', 'view_supplier', 'change_supplier', 'view_feed', 'change_feed',
                                  'view_platformsettings', 'change_platformsettings'))
        self.user = type(self.user).objects.get(pk=self.user.pk)

    def test_a_new_supplier_delivers_in_3_days_and_the_bounds_are_the_databases(self):
        made = Supplier.objects.create(name='Other mill', code='OM', supplies=['feed'])
        self.assertEqual(made.lead_time_days, 3)
        for table, column in (('suppliers', 'lead_time_days'), ('feeds', 'lead_time_days')):
            with self.subTest(table=table), self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(f'UPDATE {table} SET {column} = 366')

    def test_the_feed_form_says_the_delivery_time_in_force_and_where_it_comes_from(self):
        form = self.client.get(reverse('farm:feed_edit', args=[self.f2.pk]), {'ui': 'classic'}).content.decode()
        self.assertIn('In force now: 2 days (supplier).', form)
        form = self.client.get(reverse('farm:feed_edit', args=[self.f1.pk]), {'ui': 'classic'}).content.decode()
        self.assertIn('In force now: 5 days (this feed).', form)

    def test_the_supplier_and_the_feed_forms_save_the_delivery_times(self):
        from farm.tests.test_feeds import feed_data
        from farm.tests.test_suppliers import supplier_data
        def edit_feed(**fields):
            self.f2.refresh_from_db()
            return self.client.post(reverse('farm:feed_edit', args=[self.f2.pk]), feed_data(
                name='Grower 4', code='GR-4', manufacturer=str(self.mill.pk), version=str(self.f2.version), **fields))

        response = self.client.post(reverse('farm:supplier_edit', args=[self.mill.pk]), supplier_data(
            name='Feed mill AS', code='FM', lead_time_days='4', version=str(self.mill.version)))
        self.assertEqual(response.status_code, 302)
        self.mill.refresh_from_db()
        self.assertEqual(self.mill.lead_time_days, 4)
        self.assertEqual(edit_feed(lead_time_days='6').status_code, 302)
        self.f2.refresh_from_db()
        self.assertEqual((self.f2.lead_time().days, self.f2.lead_time().source), (6, 'feed'))
        refused = edit_feed(lead_time_days='400')
        self.assertIn('lead_time_days', refused.context['form'].errors)
        refused = self.client.post(reverse('farm:supplier_edit', args=[self.mill.pk]), supplier_data(
            name='Feed mill AS', code='FM', lead_time_days='', version=str(self.mill.version)))
        self.assertIn('lead_time_days', refused.context['form'].errors)      # a supplier always has one
        self.assertEqual(edit_feed(lead_time_days='').status_code, 302)
        self.f2.refresh_from_db()
        self.assertEqual((self.f2.lead_time_days, self.f2.lead_time().days, self.f2.lead_time().source),
                         (None, 4, 'supplier'))

    def test_the_rules_are_changed_on_the_platform_settings(self):
        url = reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk])
        response = self.client.post(url, platform_settings_data(feed_plan_margin_days=5, feed_plan_default_days=30,
                                                                feed_plan_warning_days=3, feed_plan_order_margin_days=4))
        self.assertEqual(response.status_code, 302)
        need = feed_plan.need()
        self.assertEqual((need.margin_days, need.default_days, need.warning_days, need.order_margin_days), (5, 30, 3, 4))
        refused = self.client.post(url, platform_settings_data(feed_plan_order_margin_days=366))
        self.assertIn('feed_plan_order_margin_days', refused.context['form'].errors)
        refused = self.client.post(url, platform_settings_data(feed_plan_default_days=0))
        self.assertIn('feed_plan_default_days', refused.context['form'].errors)


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class KeptPagesTests(FeedPlanWorld, TestCase):
    """The pages the browser test (frontend/test/prodrest.pages.ts) draws: the props the real views give on this farm."""

    def test_the_pages_are_kept_for_the_browser(self):
        url = reverse('inventory:feed_plan')
        for language in ('en', 'nb', 'tr'):
            html = render_next(self.client, url, language=language)
            keep(f'feeding-feed-plan-{language}', {'island': 'list-page', 'props': props_of(html, 'list-page')})
            if language == 'en':
                keep('feeding-feed-plan-charts-en', {'island': 'charts', 'props': props_of(html, 'charts')})
        html = render_next(self.client, reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f2.pk]),
                           language='en')
        keep('feeding-feed-plan-line-en', {'island': 'list-page', 'props': props_of(html, 'list-page')})

    def test_the_widest_table_is_kept_in_both_looks(self):
        """A long feed and a long site, a lot that expires, an amount with its reorder level, a feed without a delivery time and
        a batch not counted far enough: what the table of an office screen has to hold (prodrest.pages.ts, 1280 px)."""
        PlatformSettings.objects.update(feed_plan_cover_days=3)
        Site.objects.filter(pk=self.bergen.pk).update(name='Bergen Hatchery and Research Station')
        Feed.objects.filter(pk=self.f1.pk).update(name='Trial diet EPA+DHA 1.0 % 3 mm')
        Feed.objects.filter(pk=self.f3.pk).update(manufacturer=None)
        services.receive(self.user, supplier=self.mill, day=self.day(1),
                         lines=[(self.f2, 'TONIGHT', self.today, self.bergen_store, D(30), None, '')])
        self.user.groups.add(role('Feed editor', 'change_feed'))
        url = reverse('inventory:feed_plan')
        for language in ('en', 'nb', 'tr'):
            props = props_of(render_next(self.client, url, language=language), 'list-page')
            self.assertEqual(len(props['table']['rows']), 5)
            keep(f'feeding-feed-plan-wide-{language}', {'island': 'list-page', 'props': props})
            html = self.client.get(url, {'ui': 'classic'}).content.decode()
            keep(f'feeding-feed-plan-classic-{language}', {
                'look': 'classic', 'html': re.search(r'<main.*?</main>', html, re.S).group(0)})


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class StockTests(FeedPlanWorld, TestCase):
    """What is on hand: expired lots counted and said, lots that expire before they are eaten said, a transfer between
    sites moving the stock with it, a batch on two sites drawing on both."""

    def lot(self, kilos, expiry, location, days_ago=5, number=''):
        services.receive(self.user, supplier=self.mill, day=self.day(days_ago),
                         lines=[(self.f2, number, expiry, location, D(kilos), None, '')])

    def test_expired_lots_count_and_are_said_and_so_is_a_lot_that_expires_before_it_is_eaten(self):
        # Tromso's Grower 4: 100 kg without an expiry, 5 kg expired two days ago, 30 kg expiring today. Eaten first
        # expiring first: today's 22.1 kg comes out of the 30 kg lot, whose 7.9 kg left expire tonight.
        self.lot(5, self.day(2), self.tromso_store, number='OLD')
        self.lot(30, self.today, self.tromso_store, number='TODAY')
        tf2 = self.line(feed_plan.plan(), self.tromso, self.f2)
        self.assertEqual((tf2.on_hand, tf2.expired_kg, tf2.expiring), (D(135), D(5), (D('7.9'), self.today)))
        self.assertEqual((tf2.status, tf2.why), ('warning', f'5 kg expired; 7.9 kg expires before it is eaten '
                                                            f'({shown(self.today)}).'))
        # a lot expiring after its feed is eaten is no warning
        bergen = self.line(feed_plan.plan(), self.bergen, self.f1)
        self.assertEqual((bergen.expired_kg, bergen.expiring), (D(0), None))
        for look in ('classic', 'next'):
            html = self.client.get(reverse('inventory:feed_plan'), {'ui': look}).content.decode()
            said = html if look == 'classic' else str(props_of(html, 'list-page'))
            self.assertIn('5 kg expired; 7.9 kg expires before it is eaten', said, look)

    def test_a_transfer_between_sites_moves_the_stock_of_both_rows(self):
        lot = InventoryItem.objects.get(feed=self.f2).lots.get()
        services.transfer(self.user, source=self.bergen_store, lot=lot, destination=self.tromso_store, day=self.day(0),
                          quantity=D(15))
        plan = feed_plan.plan()
        bergen, tromso = self.line(plan, self.bergen, self.f2), self.line(plan, self.tromso, self.f2)
        # Bergen 25 kg: 25, 25, 6.85, −13.115 → runs out on D3, a day earlier; Tromso 115 kg
        self.assertEqual((bergen.on_hand, bergen.runs_out, tromso.on_hand), (D(25), self.ahead(3), D(115)))

    def test_a_batch_on_two_sites_draws_its_need_from_each_site(self):
        before = feed_plan.need().by_site_feed_day()
        bergen_unit, tromso_unit = make_unit('T-05', self.t1.production_department), make_unit('T-06',
                                                                                              self.t3.production_department)
        for unit in (bergen_unit, tromso_unit):
            ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=unit,
                                              valid_from=self.day(10))
            self.water(unit)
        split = self.stock([(bergen_unit, 100, '100'), (tromso_unit, 200, '100')], self.salmon)
        after = feed_plan.need().by_site_feed_day()
        # today's meals: 100 × 100 g × 10 % = 1 kg of Start 2 at Bergen, 2 kg at Tromso
        self.assertEqual(after[(self.bergen.pk, self.f1.pk)][self.today] - before[(self.bergen.pk, self.f1.pk)][self.today],
                         D(1))
        self.assertEqual(after[(self.tromso.pk, self.f1.pk)][self.today], D(2))
        self.assertEqual({stay.site for stay in feed_plan.need().stays if stay.batch == split}, {self.bergen, self.tromso})


class ConfidentialWorld(FeedPlanWorld):
    """The module's farm with confidential work: T-04 (batch C) is booked to a sealed experiment (`work`), with two more
    of its tanks at Tromso, T-06 and T-07, empty; its lead is in its team, the planner is not."""

    def setUp(self):
        super().setUp()
        from core.codes import next_code
        from experiments.models import Experiment, ExperimentGroup, Member, Replicate, ReplicateUnit
        experiment = Experiment.objects.create(
            code=next_code(Experiment, f'E-{self.today.year}-'), name='XQZ trial', site=self.tromso, species=self.salmon,
            duration_days=56, starts_on=self.day(3), hypothesis='XQZ', primary_endpoint='bfcr', notes='')
        group = ExperimentGroup.objects.create(experiment=experiment, name='XQZ group')
        replicate = Replicate.objects.create(group=group, number=1)
        ReplicateUnit.objects.create(replicate=replicate, unit=self.t4, from_on=self.day(3), until_on=self.ahead(53))
        # two more tanks of the work at Tromso, empty for now (test_sealed_work_adds_no_notice_for_an_outsider_...)
        sea = self.t4.production_department
        self.t6, self.t7 = make_unit('T-06', sea), make_unit('T-07', sea)
        for unit in (self.t6, self.t7):
            ReplicateUnit.objects.create(replicate=replicate, unit=unit, from_on=self.day(3), until_on=self.ahead(53))
        # started past the service, as experiments/tests/world.py does: a draft seals nothing yet
        Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual',
                                                           allocation_note='XQZ by hand')
        self.lead = get_user_model().objects.create_user('lead', 'lead@example.com', 'eski-sifre-123')
        self.lead.groups.add(*self.user.groups.all())          # the planner's rights, and the work's team
        Member.objects.create(experiment=experiment, user=self.lead, role='lead')
        self.drill = reverse('inventory:feed_plan_line', args=[self.tromso.pk, self.f2.pk])
        self.work, self.replicate = experiment, replicate


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class ConfidentialTests(ConfidentialWorld, TestCase):
    """T-04 (batch C) is booked to a sealed experiment (FP1-1, the coordinator's decision of 30.11.2026): its feed is a
    stock figure, counted for every viewer; who is not in the work sees it only as one signed difference per site and
    feed, with no unit, batch or experiment named; and the need a service hands on (`plain`, a later AI agent) leaves it
    out."""

    def test_the_sealed_need_is_counted_for_whoever_looks_and_named_only_to_the_team(self):
        canaries = ('T-04', self.c.code, 'XQZ')
        for look in ('classic', 'next'):
            page = self.client.get(reverse('inventory:feed_plan'), {'ui': look})
            lines = {(line.site, line.feed): line for line in page.context['lines']}
            # the planner is not in the work: Tromso's Grower 4 still needs C's 56.1561 kg (66.1561 kg in all)
            self.assertEqual(lines[(self.tromso, self.f2)].need_kg, D('66.1561'))
            drill = self.client.get(self.drill, {'ui': look}).content.decode()
            said = drill if look == 'classic' else str(props_of(drill, 'list-page'))
            self.assertIn('Difference from confidential work', said)
            self.assertIn('56.16 kg', said)
            self.assertIn(f'T-03 · {self.b.code}', said)
            for text in (page.content.decode(), drill):
                for canary in canaries:
                    self.assertFalse(said_in(canary, text), (look, canary))
        for csv_url in (reverse('inventory:feed_plan'), self.drill):
            body = self.client.get(csv_url, {'format': 'csv'}).content.decode()
            for canary in canaries:
                self.assertFalse(said_in(canary, body), canary)
        # the experiment's lead sees it named
        self.client.force_login(self.lead)
        said = self.client.get(self.drill, {'ui': 'classic'}).content.decode()
        self.assertIn(f'T-04 · {self.c.code}', said)
        self.assertNotIn('Difference from confidential work', said)

    def test_the_need_a_service_hands_on_leaves_the_sealed_work_out(self):
        plain = feed_plan.plain()
        self.assertFalse(plain['complete'])
        self.assertEqual({row['batch'] for row in plain['stays']}, {self.a.code, self.b.code})
        tromso_f2 = sum((row['kg'] for row in plain['rows'] if row['site'] == 'Tromso' and row['feed'] == 'Grower 4'),
                        D(0))
        self.assertEqual(tromso_f2, D(10))                 # B's alone: C's 56.1561 kg is not handed on
        self.assertNotIn('T-04', str(plain))

    def test_the_need_handed_to_a_service_holds_no_cell_diet_or_reason_of_confidential_work(self):
        # The owner: no sealed data to an AI. `plain` reads the need as an anonymous viewer, a person with no team place
        # and no share, through the same managers as every page (the coordinator, review REVIEW-5: one way to hide).
        # The work's T-04 eats (a sealed cell). T-07, the work's, is stocked with 121 g salmon on the work's own diet
        # for fish up to 100 g (a sealed diet): read as the system, its plan stops today with a reason that names the
        # diet. No cell, diet, reason or batch of the work reaches the service, though the work holds a live share of
        # its data to a person and another to a role (review REVIEW-6 F6-1: an anonymous viewer is granted none).
        from django.contrib.auth.models import Group
        from experiments.models import Experiment, ExperimentShare
        diet = self.protocol('XQZ diet', self.salmon, [(0, 100, self.f2, None)])
        batch = self.stock_the_work(self.t7)
        ProtocolAssignment.objects.create(protocol=diet, unit=self.t7, valid_from=self.day(3), notes='XQZ diet')
        work = Experiment.objects.get(name='XQZ trial')
        auditors = Group.objects.create(name='Auditors')
        auditors.user_set.add(get_user_model().objects.create_user('auditor', 'auditor@example.com', 'eski-sifre-123'))
        for grantee in ({'user': self.user}, {'group': auditors}):
            ExperimentShare.objects.create(experiment=work, part='data', reason='Audit',
                                           valid_until=timezone.now() + timedelta(days=5), **grantee)
        stopped = next(stay for stay in feed_plan.need().stays if stay.batch == batch)
        self.assertIn('XQZ diet', stopped.why)                     # as the system reads it
        plain = feed_plan.plain()
        for canary in ('T-04', 'T-06', 'T-07', 'XQZ', self.c.code, batch.code):
            self.assertFalse(said_in(canary, str(plain)), canary)
        self.assertFalse(plain['complete'])
        self.assertEqual({row['batch'] for row in plain['stays']}, {self.a.code, self.b.code})

    def stock_the_work(self, unit):
        """One of the work's empty tanks at Tromso stocked with 121 g salmon, a batch of its own: T-06 fed by the Salmon
        protocol with no water measured there (planned at a stand-in temperature), T-07 with no protocol (its plan stops
        today: it eats nothing). Returns the batch."""
        if unit == self.t6:
            ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=self.t6,
                                              valid_from=self.day(10))
        boss = get_user_model().objects.filter(username='boss').first() or get_user_model().objects.create_superuser(
            'boss', 'boss@example.com', 'eski-sifre-123')
        operation = stock_services.record_input(boss, species=self.salmon, input_stage='smolt', origin='own_hatchery',
                                                day=self.day(2), lines=[(unit, 1000 if unit == self.t6 else 500,
                                                                         D(121))])
        return operation.movements.first().batch

    def pages(self, *urls):
        """What the person signed in reads of the plan at `urls`: each page's props (its CSRF token, new each time, left
        out) and charts in both looks, and its file."""
        found = {}
        for url in urls:
            for look in ('classic', 'next'):
                context = self.client.get(url, {'ui': look}).context
                found[(url, look)] = ({**context['props'], 'csrfToken': None}, context['charts'])
            found[(url, 'csv')] = self.client.get(url, {'format': 'csv'}).content
        return found

    def test_a_sealed_batch_that_eats_nothing_changes_nothing_an_outsider_reads(self):
        # Review REVIEW-3 F3-1: T-07, the work's, is stocked with no protocol, so its plan stops today and it eats
        # nothing. Of confidential work the planner, not in it, meets its kilos and nothing else (the owner,
        # 2026-12-03): with no kilo, the whole page (every row, status, chip, order, notice and line), the feeds' pages,
        # the charts and the files read as before. Tromso · Start 2 (10 kg, needed by nobody) stays OK.
        urls = (reverse('inventory:feed_plan'), self.drill,
                reverse('inventory:feed_plan_line', args=[self.tromso.pk, self.f1.pk]))
        before = self.pages(*urls)
        batch = self.stock_the_work(self.t7)
        self.assertTrue(next(stay for stay in feed_plan.need().stays if stay.batch == batch).why)
        self.assertEqual(self.pages(*urls), before)
        rows = {row['key']: row for row in before[(urls[0], 'next')][0]['table']['rows']}
        self.assertIsNone(rows[f'{self.tromso.pk}-{self.f1.pk}']['status'])                  # OK
        # the work's team reads it: every Tromso row says its feed is not fully counted, and the notice names the batch
        self.client.force_login(self.lead)
        props = self.client.get(urls[0], {'ui': 'next'}).context['props']
        rows = {row['key']: row for row in props['table']['rows']}
        self.assertEqual(rows[f'{self.tromso.pk}-{self.f1.pk}']['status'], feed_plan.WARNING)
        self.assertEqual(rows[f'{self.tromso.pk}-{self.f1.pk}']['cells']['status']['sub'],
                         ['Incomplete: the feed of a batch here is not fully counted.'])
        incomplete = next(notice for notice in props['notices'] if notice['key'] == 'incomplete')
        self.assertIn(f'T-07 · {batch.code}', ' '.join(item['text'] for item in incomplete['which']['items']))

    def test_an_outsider_is_not_warned_of_a_sealed_batch_at_a_stand_in_temperature(self):
        # Review REVIEW-3 F3-3: T-06, the work's, eats Grower 4 at a stand-in temperature (nothing measured there). A
        # warning would tell the planner, not in the work, that a batch is there: its kilos count, in the total and the
        # anonymous line, with no warning on any notice or line.
        self.stock_the_work(self.t6)
        hidden = D('56.1561') * 2                              # C's and T-06's: 12.1 + 13.31 + 14.641 + 16.1051 each
        for url in (reverse('inventory:feed_plan'), self.drill):
            for look in ('classic', 'next'):
                props = self.client.get(url, {'ui': look}).context['props']
                self.assertNotIn('stand-in', [notice['key'] for notice in props['notices']], (url, look))
        eaters = next(section for section in props['sections'] if section['key'] == 'eaters')
        anonymous = next(row for row in eaters['rows'] if row['key'] == 'confidential')
        self.assertEqual(anonymous['cells']['kg']['text'], delta(hidden))
        self.assertEqual([row['cells']['unit'].get('alert') for row in eaters['rows']], [None, None])

    def test_the_team_is_warned_of_its_batch_at_a_stand_in_temperature(self):
        # Review REVIEW-3 F3-3: the work's lead reads T-06 named, and its stand-in temperature said: on the notice and
        # on its line, as on Production plans.
        batch = self.stock_the_work(self.t6)
        self.client.force_login(self.lead)
        for look in ('classic', 'next'):
            props = self.client.get(self.drill, {'ui': look}).context['props']
            standing = next(notice for notice in props['notices'] if notice['key'] == 'stand-in')
            self.assertEqual([item['text'].partition(':')[0] for item in standing['which']['items']], [f'T-06 · {batch.code}'])
            eaters = next(section for section in props['sections'] if section['key'] == 'eaters')
            rows = {row['key']: row for row in eaters['rows']}
            self.assertNotIn('confidential', rows)
            self.assertEqual(rows[f'{self.t6.pk}-{batch.pk}']['cells']['unit']['alert']['kind'], 'warning')
            self.assertIsNone(rows[f'{self.t4.pk}-{self.c.pk}']['cells']['unit'].get('alert'))   # measured at T-04

    def test_the_work_s_kilos_move_the_run_out_and_order_by_days_for_whoever_looks(self):
        # Review REVIEW-4 F4-4, the owner's words of 2026-12-03: sealed feed counts for everyone "as amounts in the
        # site's need, stock run-out and order dates", a correct order day over hiding the amount. T-06, the work's, is
        # stocked: Tromso · Grower 4 needs 66.1561 kg + T-06's 12.1 + 13.31 + 14.641 + 16.1051 against 100 kg on hand,
        # a day's end 65.8, 39.18, 9.898, −22.3122 kg: it runs out on D3, order by D3 − 2 − 1 = D0, today: critical.
        # The planner, not in the work, reads the days and the status the work's lead reads.
        key = f'{self.tromso.pk}-{self.f2.pk}'

        def judged(user):
            self.client.force_login(user)
            props = self.client.get(reverse('inventory:feed_plan'), {'ui': 'next'}).context['props']
            row = {row['key']: row for row in props['table']['rows']}[key]
            body = self.client.get(reverse('inventory:feed_plan'), {'format': 'csv'}).content.decode()
            days = {(each['runs_out_on'], each['order_by'], each['status']) for each in csv.DictReader(io.StringIO(body))
                    if each['site'] == 'Tromso' and each['feed_code'] == 'GR-4'}
            return (row['cells']['runs_out']['text'], row['cells']['order_by']['text'], row['status'],
                    row['cells']['status'], days)

        before = judged(self.user)
        self.assertEqual(before[:3], ('Enough for the days planned', '–', None))
        self.stock_the_work(self.t6)
        planner = judged(self.user)
        self.assertEqual(planner[:3], (shown(self.ahead(3)), shown(self.ahead(0)), feed_plan.CRITICAL))
        self.assertEqual(planner[4], {(self.ahead(3).isoformat(), self.ahead(0).isoformat(), feed_plan.CRITICAL)})
        self.assertEqual(planner, judged(self.lead))

    def test_the_stock_on_hand_is_the_storage_page_s_for_the_same_person(self):
        # The coordinator's rule (review REVIEW-5): every part is read as the page that owns it reads it for the person.
        # The feed on hand is the store's: the Storage page's Stock tab (inventory/views.py `_stock`, read.buckets: the
        # store's book, every feeding drawing on it, a sealed tank's too, review F5). 5 kg of Grower 4 fed today in
        # T-04, the work's, leave 95 kg at Tromso: on both pages, for the planner (not in the work) and for the lead.
        from farm.feeding import services as feeding_services
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'eski-sifre-123')
        feeding_services.record_feeding(boss, unit=self.t4, day=self.today, feed=self.f2, amount_kg=D(5))
        for user in (self.user, self.lead):
            self.client.force_login(user)
            totals = self.client.get(reverse('inventory:storage'), {'tab': 'stock', 'ui': 'classic'}).context['totals']
            store = {(row['site'].pk, row['item'].feed_id): row['quantity'] for row in totals if row['quantity']}
            lines = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).context['lines']
            planned = {(line.site.pk, line.feed.pk): line.on_hand for line in lines if line.on_hand}
            self.assertEqual(planned, store, user.username)
            self.assertEqual(store[(self.tromso.pk, self.f2.pk)], D(95))

    def test_a_plan_of_confidential_work_moves_fish_in_the_systems_need_only(self):
        """11-G6: A's transport from T-02 into the work's T-04 is the work's plan. The system counts its fish on in T-04; the
        planner's reading keeps them in T-02 and names neither the plan nor the unit; the signed line makes up the kilos."""
        HandlingPlanItem.objects.filter(unit=self.t2).update(destination_unit=self.t4, planned_count=500, date=self.ahead(3))
        coming = [stay for stay in feed_plan.need().stays if stay.departure is not None]
        self.assertEqual([(stay.unit, stay.batch, stay.fish) for stay in coming], [(self.t4, self.a, 500)])
        page = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'})
        self.assertNotContains(page, 'planned to')
        self.assertNotContains(page, 'T-04')
        for line in page.context['lines']:
            self.assertEqual(sum((eater.kg for eater in line.eaters), D(0)) + line.hidden_kg, line.need_kg,
                             (line.site.name, line.feed.name))

    def test_the_eaters_and_the_signed_line_add_up_to_the_need_of_every_row(self):
        # Review REVIEW-6 F6-2, the coordinator's call: one signed line, the row's need less its eaters' kilos,
        # whichever way confidential work makes them differ, so the eaters and the line always add up to the need.
        # Positive at Tromso · Grower 4: C (T-04, the work's) eats 56.1561 kg the planner's reading does not hold.
        # Negative at
        # Bergen · Grower 4: A's transport from T-02 goes into T-04, so the plan item is the work's (sealed through its
        # destination); the planner's reading has no fast before it and counts A in T-02 eating on D4 too, 146.41 g ×
        # 10 % × 500 = 7.3205 kg the system does not.
        HandlingPlanItem.objects.filter(unit=self.t2).update(destination_unit=self.t4)
        lines = {(line.site, line.feed): line for line in self.client.get(reverse('inventory:feed_plan'),
                                                                           {'ui': 'classic'}).context['lines']}
        for line in lines.values():
            self.assertEqual(sum((eater.kg for eater in line.eaters), D(0)) + line.hidden_kg, line.need_kg,
                             (line.site.name, line.feed.name))
        self.assertEqual(lines[(self.tromso, self.f2)].hidden_kg, D('56.1561'))
        self.assertEqual(lines[(self.bergen, self.f2)].hidden_kg, D('-7.3205'))
        self.assertEqual(lines[(self.bergen, self.f2)].need_kg, D('52.756'))                  # the system's, unchanged
        for site, sign in ((self.tromso, '+56.16 kg'), (self.bergen, '−7.32 kg')):
            drill = reverse('inventory:feed_plan_line', args=[site.pk, self.f2.pk])
            sections = self.client.get(drill, {'ui': 'next'}).context['props']['sections']
            rows = {row['key']: row for section in sections for row in section['rows']}
            self.assertEqual(rows['confidential']['cells']['kg']['text'], sign)
            self.assertEqual(rows['confidential']['cells']['unit']['text'], 'Difference from confidential work')

    def test_a_feed_only_the_work_eats_keeps_its_row_with_the_difference_alone(self):
        # Review REVIEW-6 F6-4, the coordinator's call: a feed eaten only by confidential work keeps its row, its kilos
        # in the one signed line and no batch named, as the owner's "only kilos" per feed gives it (the Storage page
        # shows the feed's stock anyway). T-07, the work's, eats Trial feed on the work's own protocol.
        trial = Feed.objects.create(name='Trial feed', code='TF-1', feed_type='grower', manufacturer=self.mill)
        diet = self.protocol('Trial diet', self.salmon, [(0, None, trial, None)])
        batch = self.stock_the_work(self.t7)
        ProtocolAssignment.objects.create(protocol=diet, unit=self.t7, valid_from=self.day(3))
        line = next(line for line in self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).context['lines']
                    if line.site == self.tromso and line.feed == trial)
        self.assertEqual(line.eaters, ())
        self.assertGreater(line.need_kg, 0)
        self.assertEqual(line.hidden_kg, line.need_kg)
        drill = self.client.get(reverse('inventory:feed_plan_line', args=[self.tromso.pk, trial.pk]), {'ui': 'next'})
        said = str(drill.context['props'])
        for canary in ('T-07', batch.code, 'Trial diet', 'XQZ'):
            self.assertFalse(said_in(canary, said), canary)

    def test_the_two_readings_stay_within_their_budget(self):
        # Review REVIEW-6 F6-5: whoever has confidential work hidden from them is read twice (the system's need for the
        # totals, their own for the names); the work's lead, from whom nothing is hidden, once. Measured and held: the
        # planner's page costs at most twice the lead's queries and a few more (the seal's own reach and the grant
        # tables), never a query per batch.
        self.stock_the_work(self.t6)

        def measured(user):
            self.client.force_login(user)
            started = clock.perf_counter()
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse('inventory:feed_plan'), {'ui': 'next'})
            return len(queries), clock.perf_counter() - started

        lead, lead_time = measured(self.lead)
        planner, planner_time = measured(self.user)
        print(f'\nfeed plan page with confidential work: the lead (one reading) {lead_time:.2f} s, {lead} queries; '
              f'the planner (two readings) {planner_time:.2f} s, {planner} queries')
        self.assertLessEqual(planner, 2 * lead + 6)

    def person(self, username, *codenames):
        """A planner like the module's, signed in, with these rights of their own (app.codename)."""
        from django.contrib.auth.models import Permission
        user = get_user_model().objects.create_user(username, f'{username}@example.com', 'eski-sifre-123')
        user.groups.add(*self.user.groups.all())
        for codename in codenames:
            app, name = codename.split('.')
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=name))
        self.client.force_login(user)
        return user

    def tromso_grower(self):
        """The Line of Tromso · Grower 4 as the person signed in reads it (C, the work's, eats it)."""
        return next(line for line in self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).context['lines']
                    if line.site == self.tromso and line.feed == self.f2)

    def assertAddsUp(self, line):
        self.assertEqual(sum((eater.kg for eater in line.eaters), D(0)) + line.hidden_kg, line.need_kg)

    def test_a_share_of_the_data_or_the_results_names_the_work_s_fish_never_its_water(self):
        # Review REVIEW-6 §6, case 2: a share of the work's data, or of its results (which gives the data), shows its
        # holder the work's batches, named, but never its water. C in T-04, measured at 10 °C two hours ago (inside the
        # cell), is planned for them at the stand-in, said so; the work's lead reads it measured. The difference is
        # whatever that makes (none here: the tables give 10 % at any of these temperatures), and the eaters and the
        # line add up to the need.
        from experiments.models import ExperimentShare
        for part in ('data', 'results'):
            with self.subTest(part):
                holder = self.person(f'{part}-holder')
                ExperimentShare.objects.create(experiment=self.work, user=holder, part=part, reason='Audit',
                                               valid_until=timezone.now() + timedelta(days=5))
                line = self.tromso_grower()
                c = next(eater.stay for eater in line.eaters if eater.stay.unit == self.t4)
                self.assertTrue(feed_plan_page.temperature_note(c))                     # a stand-in, said
                self.assertEqual(line.hidden_kg, D(0))
                self.assertAddsUp(line)
        self.client.force_login(self.lead)
        c = next(eater.stay for eater in self.tromso_grower().eaters if eater.stay.unit == self.t4)
        self.assertEqual(feed_plan_page.temperature_note(c), '')                        # measured, for the team

    def test_a_person_holding_oversee_reads_every_farm_fact_named(self):
        # Review REVIEW-6 §6, case 4: Oversee shows every farm fact of confidential work, never its science. C is named
        # to its holder at its measured temperature, with no difference left.
        self.person('keeper', 'experiments.oversee_experiment')
        line = self.tromso_grower()
        c = next(eater.stay for eater in line.eaters if eater.stay.unit == self.t4)
        self.assertEqual(feed_plan_page.temperature_note(c), '')
        self.assertEqual(line.hidden_kg, D(0))
        self.assertAddsUp(line)

    def test_the_platform_admin_reads_a_sealed_work_named_and_a_private_one_as_a_difference(self):
        # Review REVIEW-6 §6, case 4: the platform admin reads a sealed work's farm facts for support (owner amendment
        # C4), but not a private one's. Sealed: C is named; private: C is not, its 56.1561 kg the difference.
        get_user_model().objects.create_superuser('admin', 'admin@example.com', 'eski-sifre-123')
        self.client.force_login(get_user_model().objects.get(username='admin'))
        line = self.tromso_grower()
        self.assertIn(self.t4, {eater.stay.unit for eater in line.eaters})
        self.assertEqual(line.hidden_kg, D(0))
        type(self.work).objects.filter(pk=self.work.pk).update(audience='private')
        line = self.tromso_grower()
        self.assertNotIn(self.t4, {eater.stay.unit for eater in line.eaters})
        self.assertEqual(line.hidden_kg, D('56.1561'))
        self.assertAddsUp(line)

    def test_a_share_of_the_water_never_names_fish_stocked_before_the_cell(self):
        # Review REVIEW-6 §6, case 3 (F6-7): T-03 (B, stocked two days back) is placed in the work from yesterday, so
        # B's stocking predates the cell. A holder of the work's water reads T-03 (its systems come with the water) but
        # not its fish: B is named to them nowhere, and its kilos are the difference of the rows it eats.
        from experiments.models import ExperimentShare, ReplicateUnit
        ReplicateUnit.objects.create(replicate=self.replicate, unit=self.t3, from_on=self.day(1),
                                     until_on=self.ahead(53))
        holder = self.person('water-holder')
        ExperimentShare.objects.create(experiment=self.work, user=holder, part='water', reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))
        page = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'})
        for line in page.context['lines']:
            self.assertNotIn(self.t3, {eater.stay.unit for eater in line.eaters}, (line.site.name, line.feed.name))
            self.assertAddsUp(line)
        grower_6 = next(line for line in page.context['lines'] if line.site == self.tromso and line.feed == self.f3)
        self.assertEqual(grower_6.hidden_kg, grower_6.need_kg)                 # B alone eats Grower 6
        for props in (page.context['props'], self.client.get(self.drill, {'ui': 'next'}).context['props']):
            self.assertNotIn(self.b.code, str(props))                          # no notice names B either

    def test_sealed_work_adds_no_notice_for_an_outsider_only_its_kilos(self):
        # The owner approved the kilos of confidential work in the totals and one anonymous line of them, nothing more
        # (2026-12-03): no count of its batches and no notice that only it makes appear (NonInterferenceTests). The
        # work's two empty tanks at Tromso are stocked: T-06 with a batch eating at a stand-in temperature (no water
        # measured), T-07 with a batch whose plan stops today (no protocol). The planner's notices read the same
        # before and after.
        def notices():
            said = {}
            with override_settings(ISLANDS_MANIFEST=MANIFEST):
                for url in (reverse('inventory:feed_plan'), self.drill):
                    html = self.client.get(url, {'ui': 'next'}).content.decode()
                    props = props_of(html, 'list-page')
                    said[url] = (props['notices'], props['lines'])
                    classic = self.client.get(url, {'ui': 'classic'}).content.decode()
                    for canary in ('T-04', 'T-06', 'T-07', self.c.code, 'XQZ'):
                        self.assertFalse(said_in(canary, html + classic), (url, canary))
            return said

        before = notices()
        ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=self.t6,
                                          valid_from=self.day(10))
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'eski-sifre-123')
        stock_services.record_input(boss, species=self.salmon, input_stage='smolt', origin='own_hatchery',
                                    day=self.day(2), lines=[(self.t6, 1000, D(121)), (self.t7, 500, D(121))])
        need = next(line for line in feed_plan.plan().lines if line.site == self.tromso and line.feed == self.f2)
        self.assertEqual(need.need_kg, D('66.1561') + D('12.1') + D('13.31') + D('14.641') + D('16.1051'))  # T-06 too
        self.assertEqual(notices(), before)


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class SnapshotTests(ConfidentialWorld, TransactionTestCase):
    """The answer's readings see one snapshot (core.atomic.snapshot; review REVIEW-6 F6-5, the coordinator): the system's
    need, the person's reading and the store's run in one read-only REPEATABLE READ transaction. Outside a test's own
    transaction, as a request runs in production; the database is put back after each test (serialized_rollback)."""
    serialized_rollback = True

    def feeding_meanwhile(self):
        """2 kg of Start 2 recorded today in T-01, from another connection and committed: a feeding saved while an
        answer is being read."""
        from core import sealing
        from farm.feeding import services as feeding_services
        failed = []

        def write():                            # all of it on the thread's own connection, committed there
            try:
                boss = get_user_model().objects.filter(username='boss').first() or (
                    get_user_model().objects.create_superuser('boss', 'boss@example.com', 'eski-sifre-123'))
                with sealing.as_viewer(boss):
                    feeding_services.record_feeding(boss, unit=self.t1, day=self.today, feed=self.f1, amount_kg=D(2))
            except Exception as error:          # reported in the test's own thread
                failed.append(error)
            finally:
                connection.close()

        writer = threading.Thread(target=write)
        writer.start()
        writer.join()
        if failed:
            raise failed[0]

    def test_a_feeding_saved_between_the_two_readings_is_in_neither_of_them(self):
        # The planner's page reads the system's need, then theirs (the work is hidden from them), then the store's. A
        # feeding of T-01's batch A (named to them) is committed between the two readings. Read in one snapshot it is
        # in none of them, so Bergen's rows keep no difference and the store its 30 kg of Start 2; the next answer has
        # it in all of them, and still no difference. Read without one, their reading alone would have it: what is
        # left of A's ration today would drop by 1.85 kg (10 − 8.15) and show as a difference of +1.85 kg.
        original = feed_plan.need_as_read

        def between(total=None):
            self.feeding_meanwhile()
            return original(total)

        with mock.patch.object(feed_plan, 'need_as_read', between):
            lines = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).context['lines']
        bergen = {line.feed: line for line in lines if line.site == self.bergen}
        self.assertEqual({feed.name: line.hidden_kg for feed, line in bergen.items()},
                         {'Start 2': D(0), 'Grower 4': D(0)})
        self.assertEqual(bergen[self.f1].on_hand, D(30))
        self.assertEqual(bergen[self.f1].need_today, D(15))
        lines = self.client.get(reverse('inventory:feed_plan'), {'ui': 'classic'}).context['lines']
        bergen = {line.feed: line for line in lines if line.site == self.bergen}
        self.assertEqual(bergen[self.f1].hidden_kg, D(0))
        self.assertEqual(bergen[self.f1].on_hand, D(28))
        self.assertEqual(bergen[self.f1].need_today, D('13.15'))           # A in T-01: 8.15 left, T-02: 5

    def test_every_answer_reads_without_writing(self):
        # Read only: the page, a feed at a site and both files, as the planner (two readings) and as the lead (one), all
        # inside their read-only transaction, which the database would refuse a write in.
        for user in (self.user, self.lead):
            self.client.force_login(user)
            for url, query in ((reverse('inventory:feed_plan'), {'ui': 'next'}), (self.drill, {'ui': 'classic'}),
                               (reverse('inventory:feed_plan'), {'format': 'csv'}), (self.drill, {'format': 'csv'})):
                self.assertEqual(self.client.get(url, query).status_code, 200, (user.username, url, query))

    def test_the_need_handed_to_a_service_reads_one_snapshot_too(self):
        # plain(): the system's need, then the anonymous reading; a feeding saved between them is in neither, so Bergen's
        # Start 2 today is 15 kg in the rows handed on, as the system read it.
        original = feed_plan.need

        def then():
            found = original()
            self.feeding_meanwhile()
            return found

        with mock.patch.object(feed_plan, 'need', then):
            plain = feed_plan.plain()
        today = sum((row['kg'] for row in plain['rows'] if row['site'] == 'Bergen' and row['feed'] == 'Start 2'
                     and row['day'] == self.today), D(0))
        self.assertEqual(today, D(15))

