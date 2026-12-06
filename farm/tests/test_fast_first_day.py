"""The first day of a fast that starts inside it (the owner's decision of 2026-12-06, recorded in MVP-READY; behaviour
catalogue 6-G8): the fish may be fed that day until the moment the fast starts, their feedings recorded with their
time, so the fast keeps its real length and that day is no longer a whole day without feed. Every reader of a fasting
day says the same: the meal board ("Feed until 12:00", the day's ration pro rata, no ration after the moment), Record
meal, the feeding dialog (a feeding of that day needs its time), and the production plan's days ahead (the partial day
fed pro rata, the days after it fasting). The day's share is the real hours before the fast's start over the day's real
hours: the code keeps no meal times (FeedingProtocol: meal times and schedules were not ported), so the share of the
ration is the share of the day.

The fish (farm/tests/test_production_plan.py, PlanTestCase): 10,000 salmon at 60.8 g in T-01 on a site that reads UTC,
one band, 4 meals, SFR 1 % a day at 10 °C, FCR 1.00, 20 % uneaten. The day's ration is 6.08 kg, 4 meals of 1.52 kg. A
transport two days ahead under a 36 h rule starts its fast at 12:00 today: half the day is fed, 3.04 kg in 4 meals of
0.76 kg. The same nights across the clock changes in Oslo: farm/tests/test_fasting_clock_change.py
(FirstFastingDayTests) and farm/tests/test_harvest.py (OsloSpringTests)."""
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from django.urls import reverse

from core.testing import FrozenClock

from ..feeding import read as feeding_read
from ..models import FeedingRecord, HandlingPlanItem
from .test_production_plan import PlanTestCase, shown

D = Decimal


class FirstDayCase(PlanTestCase):
    ahead = 2              # the transport so many days ahead (2: its fast of 36 h starts at 12:00 today)

    def setUp(self):
        super().setUp()
        self.rule('transport', 36)
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-self.ahead), unit=self.t1, batch=self.batch)

    def today_of_t1(self):
        return feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]

    def board_line(self):
        response = self.client.get(reverse('farm:meal_board'))
        row = next(row for row in response.context['rows'] if row['unit'] == self.t1)
        return response, row['lines'][0]

    def post(self, **fields):
        data = {'token': str(uuid.uuid4()), 'date': self.today.isoformat(),
                'feed': str(self.feed.pk), 'amount_kg': '0.760', 'meals': '1', 'time': '', 'feeder': '', 'notes': '',
                **fields}
        return self.client.post(reverse('farm:feeding_record', args=[self.t1.pk]), data, headers={'X-Modal': '1'})


class BeforeTheMomentTests(FrozenClock, FirstDayCase):
    """09:00 on the day the transport's fast starts at 12:00."""
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def test_the_board_gives_half_the_days_ration_and_says_until_when(self):
        day = self.today_of_t1()
        self.assertEqual((day.ration_kg, day.next_meal_kg), (D('3.04'), D('0.76')))
        response, line = self.board_line()
        self.assertEqual(line['why'], '')
        self.assertTrue(line['share'].end.has_ration)
        self.assertContains(response, 'Feed until 12:00')
        # Record meal fills in the next meal of the shortened day
        meal = self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]), {'meal': 'next'},
                               headers={'X-Modal': '1'})
        self.assertEqual(meal.context['form'].initial['amount_kg'], D('0.760'))

    def test_the_dialog_says_until_when_and_a_feeding_of_that_day_needs_its_time(self):
        said = (f'Fasting before the transport of {shown(self.day(-2))}: from {shown(self.today)} 12:00 '
                f'(36 h). Feed until 12:00.')
        self.assertContains(self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]),
                                            headers={'X-Modal': '1'}), said)
        refused = self.post()
        self.assertEqual(refused.context['form'].errors['time'], ['Record the time: feeding must stop at 12:00.'])
        self.assertFalse(FeedingRecord.objects.filter(date=self.today).exists())
        self.assertEqual(self.post(time='08:30').status_code, 204)
        self.assertTrue(FeedingRecord.objects.filter(date=self.today, time__isnull=False).exists())



class AfterTheMomentTests(FrozenClock, FirstDayCase):
    """15:00 on that day: the fast has started, no ration is left of the day."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)

    def test_no_ration_after_the_fast_has_started(self):
        day = self.today_of_t1()
        share = day.production[0]
        self.assertEqual((day.next_meal_kg, share.left_kg, share.meals_left), (None, D(0), 0))
        response, line = self.board_line()
        self.assertTrue(line['why'].startswith('Fasting before the transport of'), line['why'])
        self.assertNotContains(response, 'Feed until')
        self.assertIsNone(self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]), {'meal': 'next'},
                                          headers={'X-Modal': '1'}).context['meal'])


class PlanAheadTests(FirstDayCase):
    """The production plan's days ahead: a transport five days ahead under the 36 h rule starts its fast at 12:00 three
    days ahead. Today, + 1 and + 2 grow 0.8 % a day (60.8 × 1.008³ = 62.2709047296 g; given 6.08, 6.12864 and
    6.17766912 kg); + 3 is fed half its ration, 6.22709047296 ÷ 2 = 3.11354523648 kg, of which 80 % is eaten: + 0.2490836189184
    g a fish, 62.5199883485184 g; + 4 and + 5 fast."""
    ahead = 5

    def test_the_first_day_is_fed_pro_rata_and_the_days_after_it_fast(self):
        rows = {row[0]: row for row in self.file()[2:]}
        first, second, third = (rows[self.day(-n).isoformat()] for n in (3, 4, 5))
        self.assertEqual((first[1], first[4], first[5], first[13]), ('62.5200', '3.114', '21.500', ''))
        self.assertEqual([(row[1], row[4], row[13]) for row in (second, third)],
                         [('62.5200', '0.000', 'yes'), ('62.5200', '0.000', 'yes')])
