"""A planned harvest or transport may have its time, and its fast is counted to it (REVIEW-06-08 L9; the owner's intent
of 2026-12-06: "the fast keeps its real length"). Before, a plan had a day only and its fast ran to 00:00 of that day,
so the fish's real fast was the rule plus the hours of the handling's day: a harvest at 10:00 under the 72 h rule
followed 82 h without feed, past the "no more than 72 h" its own sources cite (farm/migrations/0017_handling_rules.py).

- A plan's time (HandlingPlanItem.time, optional): its fast starts the rule's hours before that moment on the site's
  clock (farm.handling.fasting.handling_moment, start_of_fast); without one, before 00:00 of its day, as before.
- The handling check of the operation recorded from that plan on its day counts the fish's fast to the plan's time
  (the operation itself has a date only): so the fast the plan asked for is the fast the check finds.
- A rule may say the longest fast its sources allow (HandlingRule.max_fasting_hours, Setup › Reference data › Handling
  rules; the starting rules have their sources' maxima: harvest 72 h, transport, grading and treatment 48 h). A plan
  whose fast runs longer, by its degree-days or by the rule's own hours, says so wherever its fast is said.

The farm (farm/tests/test_harvest.py, HarvestTestCase): 10,000 salmon in T-01 on a site that reads UTC."""
from datetime import UTC, datetime, time

from django.urls import reverse

from core.testing import FrozenClock

from ..handling import fasting
from ..models import HandlingPlanItem, HandlingRule
from .test_harvest import HarvestTestCase
from .test_production_plan import shown


class PlanTimeCase(HarvestTestCase):
    def plan(self, days_ahead=3, at='', kind='harvest', **fields):
        data = {'kind': kind, 'date': self.day(-days_ahead).isoformat(), 'time': at, 'unit': str(self.t1.pk),
                'batch': str(self.batch.pk), 'planned_count': '9000', 'planned_kg': '4500',
                'facility': str(self.facility.pk) if kind == 'harvest' else '', 'transport': '', 'vessel': '',
                'notes': '', 'cancelled_reason': '', **fields}
        response = self.client.post(reverse('farm:handlingplanitem_create'), data)
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        return HandlingPlanItem.objects.latest('created_at')


class PlanTimeTests(FrozenClock, PlanTimeCase):
    """09:00 on 02.12.2026."""
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def test_the_starting_rules_have_their_sources_maxima(self):
        self.assertEqual(sorted(HandlingRule.objects.filter(species__isnull=True).values_list('kind', 'max_fasting_hours')),
                         [('grading', 48), ('harvest', 72), ('transport', 48), ('treatment', 48)])

    def test_a_plans_fast_is_counted_to_its_time(self):
        item = self.plan(at='10:00')                             # a harvest on 05.12.2026 at 10:00, 72 h
        self.assertEqual(item.time, time(10, 0))
        fast = fasting.fast_of(item)
        self.assertEqual(fast.starts_at.astimezone(UTC), datetime(2026, 12, 2, 10, 0, tzinfo=UTC))
        self.assertEqual(fast.why(), f'Fasting before the harvest of {shown(self.day(-3))} at 10:00: from '
                                     f'{shown(self.today)} 10:00 (72 h).')
        # today is the fast's first day: the fish are fed until 10:00
        self.assertEqual(fasting.feeding_stops(self.t1, self.today).astimezone(UTC),
                         datetime(2026, 12, 2, 10, 0, tzinfo=UTC))
        listed = self.client.get(reverse('farm:handlingplanitem_list'))
        self.assertContains(listed, f'Fasting before the harvest of {shown(self.day(-3))} at 10:00')

    def test_without_a_time_the_fast_is_counted_to_the_start_of_the_day(self):
        fast = fasting.fast_of(self.plan())
        self.assertEqual(fast.starts_at.astimezone(UTC), datetime(2026, 12, 2, 0, 0, tzinfo=UTC))
        self.assertEqual(fast.why(), f'Fasting before the harvest of {shown(self.day(-3))}: from {shown(self.today)} '
                                     f'00:00 (72 h).')

    def test_a_fast_longer_than_the_rules_maximum_is_said(self):
        rule = HandlingRule.objects.get(kind='harvest', species__isnull=True)
        edited = self.client.post(reverse('farm:handlingrule_edit', args=[rule.pk]), {
            'kind': 'harvest', 'species': '', 'fasting_amount': '72', 'fasting_unit': 'hours',
            'min_fasting_degree_days': '', 'max_fasting_hours': '60', 'note': rule.note,
            'version': str(rule.version)})
        self.assertEqual(edited.status_code, 302, edited.context and edited.context['form'].errors)
        rule.refresh_from_db()
        self.assertEqual(rule.max_fasting_hours, 60)
        fast = fasting.fast_of(self.plan(at='10:00'))
        self.assertEqual(fast.planned_hours, 72)
        self.assertIn('The planned fast is 72 h, longer than the rule’s maximum of 60 h.', fast.why())
        listed = self.client.get(reverse('farm:handlingplanitem_list'))
        self.assertContains(listed, 'longer than the rule’s maximum of 60 h')

    def test_a_fast_within_the_maximum_says_nothing_of_it(self):
        self.assertNotIn('maximum', fasting.fast_of(self.plan(at='10:00')).why())
        self.assertNotIn('maximum', fasting.fast_of(self.plan(days_ahead=4)).why())


class OnThePlansDayTests(FrozenClock, PlanTimeCase):
    """12:00 on 05.12.2026, the day of a harvest planned at 10:00 (its fast of 72 h from 02.12.2026 10:00); the fish were
    last fed at 09:30 on 02.12.2026, before it began: 72.5 h before the plan's time, 62.5 h before 00:00."""
    NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.fed(3, at=time(9, 30))
        self.item = self.plan(days_ahead=0, at='10:00')

    def test_the_check_of_the_harvest_from_its_plan_counts_to_the_plans_time(self):
        dialog = self.client.get(reverse('farm:stock_harvest', args=[self.t1.pk]), {'plan': self.item.pk},
                                 headers={'X-Modal': '1'})
        handling = dialog.context['form'].handling
        self.assertEqual(handling.warnings, [])
        self.assertTrue(any('72.5 h' in str(note) for note in handling.notes), handling.notes)
        # recorded from the plan: no acknowledgement needed, none stored
        operation = self.harvest(plan_item=self.item)
        self.assertFalse(operation.acknowledgements.exists())

    def test_a_harvest_without_the_plan_still_counts_to_the_start_of_the_day(self):
        [warning] = self.assess().warnings
        self.assertEqual(warning.fasted_hours, 62.5)
