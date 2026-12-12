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
import uuid
from datetime import UTC, date, datetime, time

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import AuditLog
from core.testing import FrozenClock

from ..handling import fasting
from ..models import HandlingPlanItem, HandlingRule, Site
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

    def test_the_farm_sets_its_rules_maximum(self):
        """A maximum at or above the rule's minimum is the farm's to set (one below it is refused:
        farm/tests/test_fast_maximum.py, where a planned fast longer than the maximum is said too)."""
        rule = HandlingRule.objects.get(kind='harvest', species__isnull=True)
        edited = self.client.post(reverse('farm:handlingrule_edit', args=[rule.pk]), {
            'kind': 'harvest', 'species': '', 'fasting_amount': '72', 'fasting_unit': 'hours',
            'min_fasting_degree_days': '', 'max_fasting_hours': '80', 'note': rule.note,
            'version': str(rule.version)})
        self.assertEqual(edited.status_code, 302, edited.context and edited.context['form'].errors)
        rule.refresh_from_db()
        self.assertEqual(rule.max_fasting_hours, 80)
        self.assertNotIn('maximum', fasting.fast_of(self.plan(at='10:00')).why())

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

    def test_a_post_without_the_plan_counts_to_the_start_of_the_day_as_the_service_does(self):
        """A NIT of REVIEW-1 of core-fixes-5: the dialog opened from the plan, its plan cleared in the post: the panel
        counts the fast to 00:00 (62.5 h, too short), as the service will, never to the plan's time it no longer names."""
        url = f'{reverse("farm:stock_harvest", args=[self.t1.pk])}?plan={self.item.pk}'
        data = {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.today.isoformat(),
                'count': '9000', 'measured_weight_kg': '470', 'facility': str(self.facility.pk), 'transport': '',
                'vessel': '', 'notes': '', 'plan_item': ''}
        response = self.client.post(url, data, headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual([warning.fasted_hours for warning in response.context['form'].handling.warnings], [62.5])

    def test_moving_the_time_of_a_plan_of_today_is_logged_critical(self):
        """A NIT of REVIEW-1 of core-fixes-5: the time of today's plan moves the fasting check of today, as its date does."""
        edited = self.client.post(reverse('farm:handlingplanitem_edit', args=[self.item.pk]), {
            'kind': 'harvest', 'date': self.today.isoformat(), 'time': '11:00', 'unit': str(self.t1.pk),
            'batch': str(self.batch.pk), 'planned_count': '9000', 'planned_kg': '4500',
            'facility': str(self.facility.pk), 'transport': '', 'vessel': '', 'notes': '', 'cancelled_reason': '',
            'version': str(HandlingPlanItem.objects.get(pk=self.item.pk).version)})
        self.assertEqual(edited.status_code, 302, edited.context and edited.context['form'].errors)
        logged = AuditLog.objects.filter(entity_id=str(self.item.pk), action='update').latest('created_at')
        self.assertEqual(logged.severity, AuditLog.Severity.CRITICAL)


class DaylightSavingNightCase(PlanTimeCase):
    """The farm on Europe/Oslo's clock: a harvest planned at 02:30 on a night the clocks change, end to end (REVIEW-1 of
    core-fixes-5, L6): the plan's moment (fasting.handling_moment, core.dates.on_clock_or_sooner: the earlier instant of
    a wall time the clocks skip or repeat), the fast's start 72 real hours before it, the plans list's sentence and the
    meal board's "Feed until" on the fast's first day."""

    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.bergen.pk).update(timezone='Europe/Oslo')

    def check_night(self, plan_day, starts_at, first_day, local_start, plan_at='02:30'):
        item = self.plan(days_ahead=(plan_day - self.today).days, at='02:30')
        fast = fasting.fast_of(HandlingPlanItem.objects.get(pk=item.pk))
        self.assertEqual(fast.starts_at.astimezone(UTC), starts_at)
        said = f'Fasting before the harvest of {shown(plan_day)} at {plan_at}: from {shown(first_day)} {local_start} (72 h).'
        self.assertEqual(fast.why(), said)
        self.assertContains(self.client.get(reverse('farm:handlingplanitem_list')), said)
        self.assertEqual(fasting.feeding_stops(self.t1, first_day).astimezone(UTC), starts_at)
        board = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})
        self.assertContains(board, f'Feed until {local_start}')


class SpringNightTests(FrozenClock, DaylightSavingNightCase):
    """01:10 CET on 26.03.2026; the harvest at 02:30 on 29.03.2026, the night the clocks skip from 02:00 to 03:00: the
    skipped 02:30 is read as 01:30 CET (00:30 UTC), and the fast of 72 h starts at 00:30 UTC on 26.03, 01:30 CET."""
    NOW = datetime(2026, 3, 26, 0, 10, tzinfo=UTC)

    def test_the_skipped_half_hour(self):
        self.check_night(date(2026, 3, 29), datetime(2026, 3, 26, 0, 30, tzinfo=UTC), date(2026, 3, 26), '01:30')


class AutumnNightTests(FrozenClock, DaylightSavingNightCase):
    """02:10 CEST on 22.10.2026; the harvest at 02:30 on 25.10.2026, the night 02:00 to 03:00 comes twice: the earlier
    02:30 (CEST, 00:30 UTC) is the moment, and the fast of 72 h starts at 00:30 UTC on 22.10, 02:30 CEST."""
    NOW = datetime(2026, 10, 22, 0, 10, tzinfo=UTC)

    def test_the_repeated_half_hour(self):
        # a time the clocks show twice is said with its offset, as every clock of that hour is
        self.check_night(date(2026, 10, 25), datetime(2026, 10, 22, 0, 30, tzinfo=UTC), date(2026, 10, 22), '02:30',
                         plan_at='02:30 (UTC+02:00)')


class UntimedReadOncePerListTests(FrozenClock, PlanTimeCase):
    """A NIT of REVIEW-1 of core-fixes-5: the plans list says each fast's feedings without a time (Fast.untimed); it reads
    them for all its rows in one statement, not one per row."""
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def test_the_feedings_without_a_time_of_many_fasts_in_one_read(self):
        items = [self.plan(days_ahead=days, at='10:00') for days in (3, 4, 5)]
        fasts = [fasting.fast_of(HandlingPlanItem.objects.get(pk=item.pk)) for item in items]
        with CaptureQueriesContext(connection) as log:
            fasting.read_untimed(fasts)
        self.assertEqual(len(log), 1)
        with CaptureQueriesContext(connection) as log:
            [fast.untimed for fast in fasts]
        self.assertEqual(len(log), 0)
