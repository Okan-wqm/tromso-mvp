"""The fish an open plan takes away, in the plan ahead and the feed plan (behaviour catalogue 11-G6), worked by hand on the feed
plan's farm (test_feed_plan.py) with no handling rule, so no day fasts: a day's feed is 10 % of the biomass and grows the fish
10 %; the plans end 2 days after the target (133.1 g, reached on D2 from 100 g today)."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from core.island_props import props_of
from farm.harvest import forecast
from farm.models import HandlingPlanItem, HandlingRule, ProtocolAssignment
from farm.tests.helpers import make_facility
from farm.tests.test_stock import make_unit

from .. import feed_plan
from .test_feed_plan import FeedPlanWorld, shown

D = Decimal


class PlannedToLeaveTests(FeedPlanWorld, TestCase):
    def setUp(self):
        super().setUp()
        HandlingRule.objects.all().delete()
        HandlingPlanItem.objects.all().delete()
        self.t5 = make_unit('T-05', self.t3.production_department)
        ProtocolAssignment.objects.create(protocol=ProtocolAssignment.objects.get(unit=self.t1).protocol, unit=self.t5,
                                          valid_from=self.day(10))
        self.water(self.t5)
        self.facility = make_facility()

    def plan(self, on, **fields):
        fields = {'planned_count': 800, **fields}
        if 'destination_unit' in fields:
            return HandlingPlanItem.objects.create(kind='transport', date=self.ahead(on), unit=self.t1, batch=self.a, **fields)
        return HandlingPlanItem.objects.create(kind='harvest', date=self.ahead(on), unit=self.t1, batch=self.a,
                                               facility=self.facility, **fields)

    def stays(self):
        return [stay for stay in feed_plan.need().stays if stay.batch == self.a and stay.unit != self.t2]

    def fed(self, stay):
        return [kg for _day, _feed, kg in stay.days()]

    def test_fish_planned_for_harvest_eat_to_their_day_and_not_after_it(self):
        self.plan(1)
        stay, = self.stays()
        # 1,000 fish: 10 and 11 kg; at the end of D1 800 of 121 g leave; 200 fish: 200 × 12.1 g, × 1.1, × 1.1
        self.assertEqual(self.fed(stay), [D(10), D(11), D('2.42'), D('2.662'), D('2.9282')])
        self.assertEqual([point.fish for point in stay.curve.points], [1000, 200, 200, 200, 200])
        self.assertEqual((stay.reached, stay.why), (self.ahead(2), ''))
        self.assertEqual(stay.planned.departures_said,
                         [f'800 fish are planned to leave on {shown(self.ahead(1))}: not counted after that day.'])
        # the biomass that left was gained: FCR 1.00 and no deaths, so the economic FCR is 1.00 too
        self.assertEqual(stay.curve.economic_fcr, 1)

    def test_a_transports_fish_are_fed_where_they_go_from_the_next_day(self):
        before = feed_plan.need().by_site_feed_day()
        self.plan(1, destination_unit=self.t5)
        here, there = self.stays()
        self.assertEqual((there.unit, there.site, there.fish, there.weight_g), (self.t5, self.tromso, 800, D(121)))
        self.assertEqual(self.fed(here), [D(10), D(11), D('2.42'), D('2.662'), D('2.9282')])
        self.assertEqual(list(there.days()), [(self.ahead(2), self.f2.pk, D('9.68')), (self.ahead(3), self.f2.pk, D('10.648')),
                                              (self.ahead(4), self.f2.pk, D('11.7128'))])
        after = feed_plan.need().by_site_feed_day()
        moved = {self.ahead(2): D('9.68'), self.ahead(3): D('10.648'), self.ahead(4): D('11.7128')}
        for day, kg in moved.items():                      # what Bergen's store no longer gives, Tromso's does
            self.assertEqual(before[(self.bergen.pk, self.f2.pk)][day] - after[(self.bergen.pk, self.f2.pk)][day], kg)
            self.assertEqual(after[(self.tromso.pk, self.f2.pk)][day] - before[(self.tromso.pk, self.f2.pk)].get(day, 0), kg)

    def test_all_the_fish_leaving_ends_the_plan_and_is_no_gap(self):
        self.plan(1, planned_count=1000)
        stay, = self.stays()
        self.assertEqual((self.fed(stay), stay.end, stay.reached), ([D(10), D(11)], self.ahead(1), None))
        self.assertEqual((stay.why, stay.short_of_target), ('', False))
        self.assertEqual(str(stay.planned.why), f'All its fish are planned to leave by {shown(self.ahead(1))}.')

    def test_kilos_without_a_number_are_fish_of_the_weight_they_have_then(self):
        self.plan(1, planned_count=None, planned_kg=D('60.5'))                          # 60.5 kg ÷ 121 g = 500 fish
        stay, = self.stays()
        self.assertEqual([point.fish for point in stay.curve.points], [1000, 500, 500, 500, 500])

    def test_a_plan_that_cannot_be_counted_keeps_its_fish_and_says_so(self):
        for fields, said in (
                ({'on': -1}, 'The plan for %s is overdue: its fish are still counted here.'),
                ({'on': 1, 'planned_count': None}, 'The plan for %s gives no number of fish: they are all still counted here.'),
                ({'on': 1, 'destination_unit': None},
                 'The transport planned for %s has no destination yet: its fish are still counted here.')):
            with self.subTest(said):
                item = self.plan(**fields)
                stay, = self.stays()
                self.assertEqual(self.fed(stay), [D(10), D(11), D('12.1'), D('13.31'), D('14.641')])
                self.assertEqual(stay.planned.departures_said, [said % shown(item.date)])
                item.delete()
        cancelled = self.plan(1, cancelled_reason='Not now')
        self.assertEqual(self.stays()[0].planned.departures_said, [])
        cancelled.delete()

    def test_every_page_that_reads_the_plan_ahead_says_it(self):
        self.plan(1, destination_unit=self.t5)
        gone = f'800 fish are planned to go to T-05 on {shown(self.ahead(1))}: counted there from the day after.'
        for look in ('classic', 'next'):
            for url in (reverse('inventory:feed_plan'), reverse('farm:productionplan_list'),
                        reverse('farm:production_plan', args=[self.t1.pk, self.a.pk]),
                        f"{reverse('farm:batch_plan')}?batch={self.a.pk}"):
                with self.subTest(look=look, url=url):
                    self.assertContains(self.client.get(url, {'ui': look, **({'batch': self.a.pk} if 'batch' in url else {})}),
                                        gone)
        rows = props_of(self.client.get(reverse('farm:batch_plan'), {'batch': self.a.pk, 'ui': 'next'}).content.decode(), 'list-page')['table']['rows']
        self.assertEqual([row['cells']['unit']['text'] for row in rows],
                         ['T-01', f'T-05 from {shown(self.ahead(1))}', 'T-02'])
        self.assertEqual(forecast.projection(self.t1.pk, self.a.pk)['planned_departures'], [gone])
