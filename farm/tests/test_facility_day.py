"""The tonnes a day a slaughter facility takes are read by the harvest plan (XCK-12): a day with more planned is warned of on the
list, in both looks, and when a plan is saved; never refused."""
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.island_props import props_of

from ..harvest import read
from ..models import HandlingPlanItem
from ..stock.dates import shown_date
from .helpers import make_facility
from .test_harvest import HarvestTestCase

LIST = 'farm:handlingplanitem_list'


class FacilityDayTests(HarvestTestCase):
    def setUp(self):
        super().setUp()
        self.facility.capacity_tonnes_per_day = Decimal('12.5')
        self.facility.save()

    def plan(self, kilos, ahead=3, **fields):
        fields = {'kind': 'harvest', 'facility': self.facility, **fields}
        return HandlingPlanItem.objects.create(unit=self.t1, batch=self.batch, date=self.day(-ahead),
                                               planned_kg=None if kilos is None else Decimal(kilos), **fields)

    def said(self, item):
        load = read.day_loads([item]).get(item.pk)
        return load.text() if load is not None else None

    def over(self, planned, day):
        return (f'{shown_date(day)}: {planned} t planned at Fjord Slakteri, which takes 12.5 t a day: move a harvest to another '
                f'day, or agree it with the slaughterhouse.')

    def test_a_day_is_the_plans_of_that_facility_on_their_slaughter_day(self):
        first, day = self.plan('8000'), self.day(-3)
        self.assertEqual(self.said(first), '')
        self.plan('4500')                                                       # 12.5 t in all: what it takes
        self.assertEqual(self.said(first), '')
        self.plan('9000', cancelled_reason='Weather')                           # none of these is slaughtered there that day
        self.plan('9000', ahead=4)
        self.plan('9000', facility=make_facility('Kyst Slakteri', 'M456'))
        self.plan('9000', slaughter_on=self.day(-5))
        HandlingPlanItem.objects.create(kind='transport', unit=self.t1, batch=self.batch, date=day, destination_unit=self.t2,
                                        planned_kg=Decimal(9000))
        self.assertEqual(self.said(first), '')
        waited = self.plan('40.5', ahead=2, slaughter_on=day)                   # leaves a day earlier, slaughtered that day
        self.assertEqual(self.said(first), self.over('12.5405', day))
        self.assertEqual(self.said(waited), self.over('12.5405', day))

    def test_plans_without_kilos_are_said(self):
        bare = self.plan(None)
        self.assertEqual(self.said(bare), f'1 harvest planned at Fjord Slakteri on {shown_date(self.day(-3))} has no kilos: '
                                          f'whether the day is within its 12.5 t is not known.')
        self.plan('13000')
        self.assertEqual(self.said(bare), f'{self.over("13", self.day(-3))} 1 harvest without kilos is not counted.')

    def test_a_facility_with_no_tonnes_a_day_asks_nothing(self):
        plan = self.plan('90000', facility=make_facility('Kyst Slakteri', 'M456'))
        with self.assertNumQueries(0):
            self.assertIsNone(self.said(plan))

    def test_the_list_says_it_in_both_looks(self):
        self.plan('8000')
        self.plan('8000')
        elsewhere = self.plan('8000', ahead=9)
        text = self.over('16', self.day(-3))
        self.assertContains(self.client.get(reverse(LIST), {'ui': 'classic'}), text, count=2)
        rows = props_of(self.client.get(reverse(LIST), {'ui': 'next'}).content.decode(), 'list-page')['table']['rows']
        told = {row['key']: (text in str(row['cells']['before']), row.get('status')) for row in rows}
        self.assertEqual(sorted(told.values(), key=str), [(False, None), (True, 'warning'), (True, 'warning')])
        self.assertEqual(told[str(elsewhere.pk)], (False, None))

    def test_a_longer_page_reads_the_days_once(self):
        def cost():
            self.client.get(reverse(LIST))
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse(LIST))
            return len(queries)
        self.plan('8000')
        self.plan('8000', ahead=4)
        two = cost()
        for ahead in (3, 4) * 4:
            self.plan('8000', ahead=ahead)
        self.assertEqual(cost(), two)

    def test_a_plan_over_it_is_saved_and_said(self):
        self.plan('8000')
        data = {'kind': 'harvest', 'date': self.day(-3).isoformat(), 'unit': str(self.t1.pk), 'batch': str(self.batch.pk),
                'facility': str(self.facility.pk), 'planned_kg': '8000'}
        saved = self.client.post(reverse('farm:handlingplanitem_create'), data, follow=True)
        self.assertEqual(HandlingPlanItem.objects.count(), 2)
        self.assertIn(self.over('16', self.day(-3)), [str(message) for message in saved.context['messages']])
