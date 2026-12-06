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
from types import SimpleNamespace

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.template.loader import render_to_string
from django.urls import reverse

from core.testing import FrozenClock

from ..feeding import read as feeding_read, services as feeding_services
from ..models import FeedingRecord, HandlingPlanItem
from .test_production_plan import PlanTestCase, shown
from .test_protocols import ProtocolTestCase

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
        dialog = self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]), headers={'X-Modal': '1'})
        self.assertContains(dialog, said)
        # before the stop the fish may be fed: "A feeding can still be recorded." (a fasting day's) is not said
        self.assertNotContains(dialog, 'A feeding can still be recorded.')
        refused = self.post()
        # The fast is counted from the record's time: on this day, the LAST meal's (review 3 of core-fixes-2, F1: a
        # record of 4 meals typed at its first, 08:00, read 40 h of a 36 h fast that was 31 h).
        self.assertEqual(refused.context['form'].errors['time'],
                         ['Record the time of the last meal: feeding must stop at 12:00.'])
        self.assertEqual(refused.context['form'].fields['time'].help_text,
                         'Optional: the time of the feeding, or of its last meal: a fast is counted from it.')
        self.assertFalse(FeedingRecord.objects.filter(date=self.today).exists())
        self.assertEqual(self.post(time='08:30').status_code, 204)
        self.assertTrue(FeedingRecord.objects.filter(date=self.today, time__isnull=False).exists())

    def test_the_service_refuses_a_feeding_of_that_day_without_its_time(self):
        # every way in, not the dialog alone (the coordinator's round 4): the rule is the feeding service's
        with self.assertRaises(ValidationError) as caught:
            feeding_services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.feed,
                                            amount_kg=D('0.760'))
        self.assertEqual(caught.exception.message_dict,
                         {'time': ['Record the time of the last meal: feeding must stop at 12:00.']})
        self.assertFalse(FeedingRecord.objects.filter(date=self.today).exists())
        feeding_services.record_feeding(self.user, unit=self.t1, day=self.day(1), feed=self.feed, amount_kg=D('0.5'))

    def test_with_the_water_outside_the_table_the_board_still_says_until_when(self):
        # Review 3, F2: a first day without a ration (6 °C, outside the table's 10–12 °C) still says the fast
        ProtocolTestCase.water(self, '6', hours=1)
        response, line = self.board_line()
        self.assertIn('outside this table', line['why'])
        self.assertEqual((line['feed_until'], line['fasting']), ('Feed until 12:00', False))
        self.assertContains(response, 'Feed until 12:00')

    def test_the_cards_and_the_days_list_say_until_when(self):
        # Review 3, L1 and L2: the monitoring card's feeding widget, both looks, and Records by unit and day
        day = self.today_of_t1()
        lines = feeding_read.meal_lines(day, {}, self.today)
        for template in ('monitoring/widgets/_feeding.html', 'monitoring/widgets/next/_feeding.html'):
            with self.subTest(template=template):
                html = render_to_string(template, {'card': SimpleNamespace(day=day, lines=lines, feeding=None),
                                                   'view': SimpleNamespace(opts={})})
                self.assertIn(f'{self.batch.code}: Feed until 12:00', html)
        self.assertEqual(self.post(time='08:30').status_code, 204)
        days = self.client.get(reverse('farm:feeding_records'), {'view': 'days'})
        self.assertContains(days, f'Fasting before the transport of {shown(self.day(-2))}: from {shown(self.today)} '
                                  f'12:00 (36 h). Feed until 12:00.')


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

    def test_with_the_water_outside_the_table_the_board_says_the_fast(self):
        # Review 3, F2: after the start, the fast, whatever stops the ration
        ProtocolTestCase.water(self, '6', hours=1)
        response, line = self.board_line()
        self.assertTrue(line['why'].startswith('Fasting before the transport of'), line['why'])
        self.assertEqual((line['fasting'], line['feed_until']), (True, ''))

    def test_feed_after_the_start_is_over_the_ration_and_never_growth_at_a_measured_temperature(self):
        # The coordinator's rule for feed given during a fast (round 4, L3): the ration is 0 from the fast's start, so
        # all of it is over the ration, credited by the one over-ration rule (Q4: never growth where the temperature is
        # measured or a profile's). 1 kg at 08:00, within the morning's 3.04 kg: credited, 0.8 kg grown; 1 kg at 13:00:
        # over the ration, nothing grown. 608 kg + 0.8 kg = 608.8 kg over 10,000 fish: 60.88 g.
        for clock, kilos in (('08:00', '1'), ('13:00', '1')):
            self.assertEqual(self.post(time=clock, amount_kg=kilos).status_code, 204)
        share = self.today_of_t1().production[0]
        self.assertEqual((share.fed_kg, share.credited_kg, share.over_kg, share.end_g),
                         (D(2), D(1), D(1), D('60.88')))
        # the dialog after the stop says the fasting day's sentence again
        self.assertContains(self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]),
                                            headers={'X-Modal': '1'}), 'A feeding can still be recorded.')

    def test_a_feeding_after_the_start_is_recorded_and_says_the_fast_is_short(self):
        # Review 3, L4: recorded (a late, real entry must be), with a warning that says how short the fast now is:
        # 12:30 today to the start of the transport's day is 35.5 h against the rule's 36 h
        def fast_said(response):
            # the warnings of the fast alone: the feed's own ("not listed as suitable", the fixture's feed) is not this
            # test's (stack run 47677867702)
            return [str(each) for each in get_messages(response.wsgi_request)
                    if each.level_tag == 'warning' and str(each).startswith('This feeding is after the fast')]
        before = self.post(time='11:30')
        self.assertEqual(before.status_code, 204)
        self.assertEqual(fast_said(before), [])
        after = self.post(time='12:30')
        self.assertEqual(after.status_code, 204)
        self.assertEqual(fast_said(after), [
            f'This feeding is after the fast began ({shown(self.today)} 12:00): the fish fast 35.5 h before '
            f'{shown(self.day(-2))}, and the rule asks for 36 h.'])
        self.assertEqual(FeedingRecord.objects.filter(date=self.today).count(), 2)


class DuringTheFastTests(FrozenClock, FirstDayCase):
    """The transport tomorrow: its fast of 36 h began at 12:00 yesterday, and today is a fasting day whole. Feed given
    during a fast is over the ration, which is 0 then, credited by the one over-ration rule (round 4, L3): at today's
    measured 10 °C never growth. The 5 kg recorded yesterday without a time count from the end of that day, after the
    fast began, but that day's ration was read at a stand-in (the water was first measured today), where feed over the
    ration counts: the estimate before today stays 60.8 g."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    ahead = 1

    def test_feed_given_during_the_fast_is_never_growth_at_a_measured_temperature(self):
        self.assertEqual(self.post(time='08:00', amount_kg='1').status_code, 204)
        share = self.today_of_t1().production[0]
        self.assertEqual((share.fed_kg, share.credited_kg, share.over_kg, share.end_g), (D(1), D(0), D(1), D('60.8')))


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
