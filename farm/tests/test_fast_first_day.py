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
from ..models import FeedingRecord, HandlingPlanItem, HandlingRule
from .test_cleaner_fish import CleanerFishTestCase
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
                # (the card a widget is drawn on: a farm's own template, so that no part moves into the new look's
                # feeding: monitoring.cards.render.flow_moves)
                card = SimpleNamespace(day=day, lines=lines, feeding=None, template=SimpleNamespace(builtin=False))
                html = render_to_string(template, {'card': card, 'view': SimpleNamespace(opts={})})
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

    def test_feed_given_on_the_first_day_grows_the_fish_as_without_the_fast(self):
        # The coordinator's decision after review 4 (M1): a day inside a fast credits feed exactly as it would without the
        # fast, so growth never depends on the plan's state; the fast stops the ration and the board's meals only. 1 kg
        # at 08:00 and 1 kg at 13:00, within the day's 6.08 kg: both credited, 1.6 kg grown, 609.6 kg: 60.96 g.
        for clock, kilos in (('08:00', '1'), ('13:00', '1')):
            self.assertEqual(self.post(time=clock, amount_kg=kilos).status_code, 204)
        share = self.today_of_t1().production[0]
        self.assertEqual((share.fed_kg, share.credited_kg, share.over_kg, share.end_g),
                         (D(2), D(2), D(0), D('60.96')))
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
        # Review 4, L1: the fish's last feeding, not the one entered: with 14:00 recorded, a 13:00 entered after it says
        # the fast from 14:00, 34 h
        self.assertEqual(self.post(time='14:00').status_code, 204)
        late = self.post(time='13:00')
        self.assertEqual(fast_said(late)[-1], f'This feeding is after the fast began ({shown(self.today)} 12:00): the '
                                              f'fish fast 34.0 h before {shown(self.day(-2))}, and the rule asks for '
                                              f'36 h.')


class DuringTheFastTests(FrozenClock, FirstDayCase):
    """The transport tomorrow: its fast of 36 h began at 12:00 yesterday, and today is a fasting day whole. Feed given
    during a fast grows the fish as on a day without it (the coordinator's decision after review 4, M1): what the fish
    grew from what they ate never depends on whether the plan is open, done, cancelled, moved or entered late. 1 kg
    today: credited, 0.8 kg grown, 60.8 g to 60.88 g."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    ahead = 1

    def test_feed_given_during_the_fast_grows_the_fish_as_without_it(self):
        self.assertEqual(self.post(time='08:00', amount_kg='1').status_code, 204)
        share = self.today_of_t1().production[0]
        self.assertEqual((share.fed_kg, share.credited_kg, share.over_kg, share.end_g), (D(1), D(1), D(0), D('60.88')))

    def test_the_estimate_does_not_depend_on_the_plan(self):
        # open, cancelled, moved past today, gone, and entered after the feeding: the same 60.88 g every time
        self.assertEqual(self.post(time='08:00', amount_kg='1').status_code, 204)
        item = HandlingPlanItem.objects.get()
        seen = [self.today_of_t1().production[0].end_g]
        item.cancelled_reason = 'Postponed'
        item.save()
        seen.append(self.today_of_t1().production[0].end_g)
        item.cancelled_reason = ''
        item.date = self.day(-20)
        item.save()
        seen.append(self.today_of_t1().production[0].end_g)
        HandlingPlanItem.objects.filter(pk=item.pk).delete()
        seen.append(self.today_of_t1().production[0].end_g)
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-1), unit=self.t1, batch=self.batch)
        seen.append(self.today_of_t1().production[0].end_g)
        self.assertEqual(seen, [D('60.88')] * 5)
        # the fast still stops the ration: the board says it
        self.assertTrue(feeding_read.meal_lines(self.today_of_t1(), {}, self.today)[0]['fasting'])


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


class DegreeDayFastTests(FrozenClock, FirstDayCase):
    """A harvest two days ahead under a purge of 20 degree-days alone: at 10 °C a day it starts at the start of today, a
    fasting day whole. A feeding after it began says the rule, not hours against degree-days (review 4, L1)."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        HandlingPlanItem.objects.all().delete()
        HandlingRule.objects.filter(kind='harvest').update(min_fasting_hours=None, min_fasting_degree_days=D(20))
        HandlingPlanItem.objects.create(kind='harvest', date=self.day(-2), unit=self.t1, batch=self.batch,
                                        facility=self.facility)

    def test_a_feeding_during_a_purge_in_degree_days_says_the_rule(self):
        response = self.post(time='08:00')
        self.assertEqual(response.status_code, 204)
        said = [str(each) for each in get_messages(response.wsgi_request)
                if str(each).startswith('This feeding is after the fast')]
        self.assertEqual(said, [f'This feeding is after the fast began ({shown(self.today)} 00:00): the fast before '
                                f'{shown(self.day(-2))} now counts from the last feeding, and the rule asks for 20 '
                                f'degree-days.'])


class CleanerFishFirstDayTests(FrozenClock, CleanerFishTestCase):
    """The cleaner-fish cage (2,000 salmon, 10,000 lumpfish) with a transport two days ahead under 36 h: its fast starts
    at 12:00 today. The fast is counted from the production fish's feedings (the handling check reads those, D-1): a
    cleaner-fish feeding needs no time on the first day and never says the fast is short (review 4, L1)."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        HandlingRule.objects.update_or_create(kind='transport', species=None, is_deleted=False,
                                              defaults={'min_fasting_hours': 36, 'min_fasting_degree_days': None})
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-2), unit=self.cage, batch=self.salmon_batch)

    def test_a_cleaner_fish_feeding_needs_no_time_and_warns_of_nothing(self):
        feeding_services.record_feeding(self.user, unit=self.cage, day=self.today, feed=self.block,
                                        amount_kg=D('1'), target='cleaner_fish')
        url = reverse('farm:feeding_record', args=[self.cage.pk])
        for target, feed, warned in (('cleaner_fish', self.block, False), ('production', self.feed, True)):
            with self.subTest(target=target):
                response = self.client.post(url, {
                    'token': str(uuid.uuid4()), 'date': self.today.isoformat(), 'feed': str(feed.pk),
                    'amount_kg': '1', 'meals': '1', 'time': '13:00', 'feeder': '', 'notes': '', 'target': target},
                    headers={'X-Modal': '1'})
                self.assertEqual(response.status_code, 204)
                said = [str(each) for each in get_messages(response.wsgi_request)
                        if str(each).startswith('This feeding is after the fast')]
                self.assertEqual(bool(said), warned, said)
