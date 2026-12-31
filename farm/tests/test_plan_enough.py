"""A plan for more fish or kilos than its unit is expected to hold on the day is asked about once, kept with its words in the
log, never refused (farm/harvest/enough.py); and the plans whose day passed (farm.harvest.read.overdue_plans)."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import platform
from core.models import AuditLog

from ..harvest import enough, forecast, read
from ..models import HandlingPlanItem
from ..stock import services
from .helpers import logged
from .test_harvest import HarvestTestCase
from .test_protocols import ProtocolTestCase

NEW = reverse('farm:handlingplanitem_create')
ACK = 'expected_ack'
KEPT = 'Planned for more than expected in the unit'


class PlanCase(HarvestTestCase):
    """10,000 fish of 50 g in T-01 (HarvestTestCase)."""

    def data(self, **fields):
        return {'kind': 'harvest', 'date': self.day(-5).isoformat(), 'unit': str(self.t1.pk), 'batch': str(self.batch.pk),
                'planned_count': '', 'planned_kg': '', 'facility': str(self.facility.pk), 'transport': '', 'vessel': '',
                'notes': '', 'cancelled_reason': '', **fields}

    def plan(self, days_ahead=5, unit=None, **fields):
        fields.setdefault('facility', self.facility)
        return HandlingPlanItem.objects.create(kind=fields.pop('kind', 'harvest'), unit=unit or self.t1, batch=self.batch,
                                               date=self.day(-days_ahead), **fields)

    def asked(self, response):
        """The question the answered form shows, and the value of its box."""
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(list(form.errors), [ACK])
        return form.errors[ACK][0], form.fields[ACK].widget.fingerprint

    def entries(self):
        return list(AuditLog.objects.filter(entity_type='planned harvest or transport').order_by('created_at'))


class FishTests(PlanCase):
    def test_more_fish_than_there_are_is_asked_once_and_kept_with_its_words(self):
        said, box = self.asked(self.client.post(NEW, self.data(planned_count='100000')))
        self.assertEqual(said, f'The plan is for 100,000 fish; T-01 is expected to have 10,000 fish of {self.batch.code} for '
                               f'it on {enough.shown_date(self.day(-5))}. Deaths until then are not counted. Check the '
                               f'number and the unit’s other plans.')
        self.assertFalse(HandlingPlanItem.objects.exists())
        saved = self.client.post(NEW, self.data(planned_count='100000', **{ACK: box}))
        self.assertEqual(saved.status_code, 302)                      # asked, never refused
        self.assertEqual(HandlingPlanItem.objects.get().planned_count, 100000)
        made, kept = self.entries()
        self.assertEqual((made.action, made.severity, kept.severity), ('create', 'normal', 'critical'))
        self.assertEqual(logged(kept, KEPT), said)

    def test_a_tick_holds_for_the_words_it_was_given_for(self):
        _said, box = self.asked(self.client.post(NEW, self.data(planned_count='100000')))
        said, other = self.asked(self.client.post(NEW, self.data(planned_count='200000', **{ACK: box})))
        self.assertIn('200,000', said)
        self.assertNotEqual(box, other)

    def test_every_fish_there_is_and_a_plan_without_numbers_ask_nothing(self):
        for count in ('10000', ''):
            with self.subTest(count=count):
                self.assertEqual(self.client.post(NEW, self.data(planned_count=count)).status_code, 302)
                HandlingPlanItem.objects.all().delete()

    def test_the_units_other_open_plans_are_counted_whatever_their_day(self):
        self.plan(2, planned_count=6000)
        self.plan(30, planned_count=1000)
        for closed in (self.plan(3, planned_count=9000, cancelled_reason='Prices fell'), self.plan(-1, planned_count=9000)):
            self.assertIn(closed.status_on(self.today), ('cancelled', 'overdue'))
        self.assertEqual(self.client.post(NEW, self.data(planned_count='3000')).status_code, 302)
        HandlingPlanItem.objects.get(planned_count=3000).delete()
        said, _box = self.asked(self.client.post(NEW, self.data(planned_count='3001')))
        self.assertIn('is expected to have 3,000 fish', said)
        self.assertIn('In the book now: 10,000 fish; planned to arrive: 0; in the unit’s other open plans: 7,000.', said)
        self.assertIn(f'The plan for {enough.shown_date(self.day(1))} is overdue: its fish are still counted here.', said)

    def test_the_fish_of_a_transport_planned_to_come_before_the_day_are_counted(self):
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(1), legs=[(self.t2, 1000)],
                                 reason='maintenance')
        coming = self.plan(4, kind='transport', facility=None, destination_unit=self.t2, planned_count=500)
        asked = self.data(unit=str(self.t2.pk), planned_count='1500')
        self.assertEqual(self.client.post(NEW, asked).status_code, 302)
        HandlingPlanItem.objects.get(planned_count=1500).delete()
        HandlingPlanItem.objects.filter(pk=coming.pk).update(date=self.day(-6))                   # after the plan's day
        self.assertIn('expected to have 1,000 fish', self.asked(self.client.post(NEW, asked))[0])
        HandlingPlanItem.objects.filter(pk=coming.pk).update(date=self.day(-4), planned_count=None)
        self.assertIn('gives no number of fish: those it brings are not counted.', self.asked(self.client.post(NEW, asked))[0])

    def test_an_edit_asks_only_when_what_it_is_asked_of_changes_and_its_own_entry_is_critical(self):
        item = self.plan(planned_count=9000)
        edit = reverse('farm:handlingplanitem_edit', args=[item.pk])
        self.assertEqual(self.client.post(edit, self.data(planned_count='10000', version='1')).status_code, 302)   # not its own
        said, box = self.asked(self.client.post(edit, self.data(planned_count='12000', version='2')))
        self.assertEqual(self.client.post(edit, self.data(planned_count='12000', version='2', **{ACK: box})).status_code, 302)
        entry = self.entries()[-1]
        self.assertEqual((entry.action, entry.severity, logged(entry, KEPT)), ('update', 'critical', said))
        self.assertIn('Planned fish', entry.changes)
        noted = self.client.post(edit, self.data(planned_count='12000', version='3', notes='Week 46'))
        self.assertEqual(noted.status_code, 302)                      # not asked again
        self.assertEqual(self.entries()[-1].severity, 'normal')
        self.assertEqual(self.client.post(edit, self.data(planned_count='12000', version='4', notes='Week 46',
                                                          cancelled_reason='Prices fell')).status_code, 302)

    def test_the_new_look_draws_the_question_with_its_box(self):
        answered = self.client.post(NEW + '?ui=next', self.data(planned_count='100000'))
        self.assertContains(answered, 'The plan is for 100,000 fish')
        self.assertContains(answered, answered.context['form'].fields[ACK].widget.fingerprint)


class KilosTests(ProtocolTestCase, PlanCase):
    """The kilos, against the average the plan ahead gives the day."""

    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(), unit=self.t1)
        self.water('12')

    def test_more_kilos_than_expected_on_the_day_are_asked_about_with_how_old_the_average_is(self):
        ahead = forecast.plan_of(self.t1, self.batch.pk).forecast
        held = 10000 * ahead.weight_on(self.day(-5)) / 1000
        self.assertGreater(held, 500)                                 # they grow until then
        within = self.client.post(NEW, self.data(planned_kg=str(int(held))))
        self.assertEqual(within.status_code, 302)
        HandlingPlanItem.objects.all().delete()
        said, box = self.asked(self.client.post(NEW, self.data(planned_kg='4500')))
        self.assertIn('The plan is for 4,500 kg; T-01 is expected to have ', said)
        self.assertIn('10,000 fish at an estimated ', said)
        self.assertIn(f'(as stocked {enough.shown_date(self.batch.input_date)})', said)
        self.assertEqual(self.client.post(NEW, self.data(planned_kg='4500', **{ACK: box})).status_code, 302)

    def test_a_plan_given_in_kilos_takes_its_fish_at_the_average_of_the_day(self):
        self.plan(5, planned_kg=200)
        weight = forecast.plan_of(self.t1, self.batch.pk).forecast.weight_on(self.day(-5))        # its fast counted
        found = enough.expected(HandlingPlanItem(kind='harvest', unit=self.t1, batch=self.batch, date=self.day(-5),
                                                 planned_count=7000))
        self.assertEqual(round(found.fish), round(10000 - 200000 / weight))
        self.assertLess(found.fish, 7000)
        self.assertIn(f'expected to have {round(found.fish):,} fish', found.asked)

    def test_the_plan_of_all_the_fish_moved_to_a_later_day_is_not_taken_from_itself(self):
        item = self.plan(5, planned_count=10000, planned_kg=500)
        edit = reverse('farm:handlingplanitem_edit', args=[item.pk])
        answered = self.client.post(edit, self.data(date=self.day(-9).isoformat(), planned_count='10000', planned_kg='500',
                                                    version='1'), follow=True)
        self.assertEqual(HandlingPlanItem.objects.get().date, self.day(-9))
        self.assertNotContains(answered, 'kilos were not checked')

    def test_an_average_measured_too_long_ago_judges_no_kilos_and_says_so(self):
        with mock.patch.object(platform, 'weigh_days', return_value=(5, 10)):                    # stocked 20 days ago
            answered = self.client.post(NEW, self.data(planned_kg='4500'), follow=True)
        self.assertEqual(HandlingPlanItem.objects.get().planned_kg, 4500)
        self.assertContains(answered, 'was last measured too long ago')
        self.assertContains(answered, 'Weigh a sample to know what the unit holds.')

    def test_no_expected_weight_on_the_day_is_said_never_guessed(self):
        far = self.today + timedelta(days=platform.plan_horizon_days() + 1)
        answered = self.client.post(NEW, self.data(date=far.isoformat(), planned_kg='4500'), follow=True)
        self.assertTrue(HandlingPlanItem.objects.exists())
        self.assertContains(answered, 'the feeding protocols give no expected weight')


class OverduePlansTests(PlanCase):
    def test_the_open_plans_whose_day_passed_are_counted_and_the_oldest_read(self):
        late = [self.plan(-days, planned_count=10) for days in (1, 4, 2)]
        self.plan(-3, cancelled_reason='Prices fell')
        self.plan(0)
        done = self.plan(-3)
        services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=10,
                                measured_weight_kg=Decimal('0.5'), facility=self.facility, plan_item=done)
        found = read.overdue_plans(most=2)
        self.assertEqual((list(found.first), found.count), ([late[1], late[2]], 3))
        listed = self.client.get(found.url)
        self.assertEqual({row['item'] for row in listed.context['objects']}, set(late))
        with CaptureQueriesContext(connection) as asked:
            read.overdue_plans(most=2)
        self.assertLessEqual(len(asked), 3)
