"""A feeding entered without its time before a plan's fast exists (REVIEW-06-08 L7): where the fast puts it, whichever
was entered first.

The code's one rule (farm.feeding.read.fed_moment): a feeding without a time counts from the end of its day, so a fast
is never overstated. The plan does the same with it: the fast it asks for starts at its moment (12:00 below), an
untimed feeding of that day counts from 24:00, and the fish's fast before the handling is that much shorter. Entered
after the plan, the feeding service refuses it without its time (the first-day rule, 6-G8); entered before, it stands,
and now the plan says what it does to the fast wherever the fast is said (the meal board, the plans list), with what to
do: void it and enter it again with the time of its last meal. The handling check counts the same hours.

The fish (farm/tests/test_production_plan.py, PlanTestCase) on a site that reads UTC, 09:00 on 02.12.2026; a transport
of 04.12.2026 under a 36 h rule asks the fast to start at 12:00 today."""
import uuid
from datetime import UTC, datetime, time
from decimal import Decimal

from django.urls import reverse

from core.testing import FrozenClock

from ..feeding import services as feeding_services
from ..feeding.read import last_fed_at
from ..handling import check, fasting
from ..models import FeedingRecord, HandlingPlanItem
from .test_production_plan import PlanTestCase, shown

D = Decimal


class UntimedBeforeThePlanTests(FrozenClock, PlanTestCase):
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.rule('transport', 36)

    def plan(self):
        return HandlingPlanItem.objects.create(kind='transport', date=self.day(-2), unit=self.t1, batch=self.batch)

    def untimed(self):
        return feeding_services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.feed,
                                               amount_kg=D('1.5'), meals=1)

    def said(self):
        return (f'The feeding of {shown(self.today)} has no time: it counts from the end of its day, so the fish fast '
                f'24.0 h before {shown(self.day(-2))}, and the rule asks for 36 h. Void it and enter it again with the '
                f'time of its last meal.')

    def test_entered_before_the_plan_it_counts_from_the_end_of_its_day_and_the_plan_says_so(self):
        record = self.untimed()                    # no plan yet: the first-day rule does not ask its time
        self.plan()
        # the one rule: from the end of its day
        self.assertEqual(last_fed_at(self.t1, self.day(-2)).moment.astimezone(UTC),
                         datetime(2026, 12, 3, 0, 0, tzinfo=UTC))
        # the plan's fast says it, on its first day before the stop and after it
        self.assertIn(self.said(), fasting.fasting_on(self.t1, self.today))
        self.assertIn(self.said(), fasting.fasting_on(self.t1, self.day(-1)))
        board = self.client.get(reverse('farm:meal_board'))
        self.assertContains(board, 'Feed until 12:00')
        self.assertContains(board, self.said())
        self.assertContains(self.client.get(reverse('farm:handlingplanitem_list')), self.said())
        # the handling check finds the same 24 h
        [warning] = check.assess('transport', self.t1, self.day(-2)).warnings
        self.assertEqual(warning.fasted_hours, 24)
        # entered again with its time, the fast is the plan's and nothing is said
        feeding_services.void_feeding(self.user, record, 'Entered without its time')
        feeding_services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.feed, amount_kg=D('1.5'),
                                        meals=1, time=time(8, 0))
        self.assertNotIn('has no time', fasting.fasting_on(self.t1, self.today))
        self.assertEqual(check.assess('transport', self.t1, self.day(-2)).warnings, [])      # 40 h of 36

    def test_entered_after_the_plan_it_needs_its_time(self):
        self.plan()
        refused = self.client.post(reverse('farm:feeding_record', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'date': self.today.isoformat(), 'feed': str(self.feed.pk), 'amount_kg': '1.5',
            'meals': '1', 'time': '', 'feeder': '', 'notes': ''}, headers={'X-Modal': '1'})
        self.assertEqual(refused.context['form'].errors['time'],
                         ['Record the time of the last meal: feeding must stop at 12:00.'])
        self.assertFalse(FeedingRecord.objects.filter(date=self.today).exists())
        self.assertNotIn('has no time', fasting.fasting_on(self.t1, self.today))
