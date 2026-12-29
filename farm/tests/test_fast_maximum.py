"""A handling rule's longest fast (REVIEW-1 of core-fixes-5, M3). The maximum is the longest fast the rule's sources
allow, so it is never below the minimum the same rule asks for: the model's clean, the rule's form and the database
refuse it (before, a rule of "at least 72 h, at most 60 h" was taken, and every plan under it told the farm to shorten a
fast its vet had set). The starting maxima of migration farm 0064 go only to the starting rules of 0017 the farm has not
changed: the same note, word for word, the same minimum, written by no one. And the handling check compares the fish's
actual fast with the maximum, as it compares it with the minimum: a fast longer than the rule allows is said, never a
block (feeding stopped early, or a plan handled late in its day)."""
from datetime import UTC, datetime, time
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.testing import FrozenClock

from .. import withdrawal_gate as gate
from ..handling import check, fasting
from ..models import HandlingRule, WaterMeasurement
from .helpers import point_of
from .test_plan_time import PlanTimeCase
from .test_production_plan import PlanTestCase, shown

D = Decimal
SEEDING = import_module('farm.migrations.0064_plan_time_fast_maximum')
STARTING = import_module('farm.migrations.0017_handling_rules')


def starting(kind):
    return HandlingRule.objects.get(kind=kind, species__isnull=True, is_deleted=False)


class NoMaximumBelowTheMinimumTests(PlanTimeCase):
    def test_the_model_refuses_it(self):
        rule = starting('harvest')                       # at least 72 h
        rule.max_fasting_hours = 60
        with self.assertRaises(ValidationError) as caught:
            rule.full_clean()
        self.assertIn('max_fasting_hours', caught.exception.message_dict)

    def test_the_form_refuses_it(self):
        rule = starting('harvest')
        edited = self.client.post(reverse('farm:handlingrule_edit', args=[rule.pk]), {
            'kind': 'harvest', 'species': '', 'fasting_amount': '72', 'fasting_unit': 'hours',
            'min_fasting_degree_days': '', 'max_fasting_hours': '60', 'note': rule.note,
            'version': str(rule.version)})
        self.assertEqual(edited.status_code, 200)
        self.assertIn('max_fasting_hours', edited.context['form'].errors)
        rule.refresh_from_db()
        self.assertEqual(rule.max_fasting_hours, 96)              # as seeded: unchanged

    def test_the_database_refuses_it(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            HandlingRule.objects.filter(pk=starting('harvest').pk).update(max_fasting_hours=60)

    def test_nor_a_maximum_equal_to_the_minimum(self):
        """The coordinator's call of 2026-12-12: a fast is a window, never a point (a timed last meal before the fast's
        start would make every such handling "longer than the maximum")."""
        rule = starting('harvest')                       # at least 72 h
        rule.max_fasting_hours = 72
        with self.assertRaises(ValidationError) as caught:
            rule.full_clean()
        self.assertIn('max_fasting_hours', caught.exception.message_dict)
        with self.assertRaises(IntegrityError), transaction.atomic():
            HandlingRule.objects.filter(pk=rule.pk).update(max_fasting_hours=72)


class StartingMaximaTests(TestCase):
    """0064's seeding, run again on the rules as a farm may have them (the maxima cleared first, as before 0064, and the
    BIM guide's year as it was then, before 0085)."""

    def setUp(self):
        import_module('farm.migrations.0085_bim_guide_of_2022').backwards(apps, None)
        HandlingRule.objects.update(max_fasting_hours=None)

    def seed(self):
        SEEDING.write(apps, None)
        return {kind: starting(kind).max_fasting_hours for kind in ('harvest', 'transport', 'grading', 'treatment')}

    def test_its_notes_are_0017s_word_for_word(self):
        self.assertEqual(SEEDING.STARTING, {kind: (hours, note) for kind, hours, note in STARTING.RULES})

    def test_the_starting_rules_get_their_minimum_and_a_day(self):
        """The coordinator's call of 2026-12-12: each starting rule's maximum is its minimum and 24 h."""
        self.assertEqual(self.seed(), {'harvest': 96, 'transport': 48, 'grading': 48, 'treatment': 48})

    def test_a_rule_whose_note_the_farm_changed_gets_none(self):
        rule = starting('transport')
        HandlingRule.objects.filter(pk=rule.pk).update(note=rule.note + ' Our vet: 36 h in winter.')
        self.assertIsNone(self.seed()['transport'])

    def test_a_rule_whose_minimum_the_farm_changed_gets_none(self):
        HandlingRule.objects.filter(pk=starting('transport').pk).update(min_fasting_hours=72)
        self.assertIsNone(self.seed()['transport'])

    def test_a_rule_the_farm_wrote_gets_none(self):
        someone = get_user_model().objects.create_user('vet', 'vet@example.com', 'x')
        HandlingRule.objects.filter(pk=starting('grading').pk).update(created_by=someone)
        self.assertIsNone(self.seed()['grading'])


class ActualFastAboveTheMaximumTests(FrozenClock, PlanTimeCase):
    """12:00 on 05.12.2026, the day of a harvest planned at 10:00 (72 h at least, 96 h at most)."""
    NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    def handling(self, item):
        return self.client.get(reverse('farm:stock_harvest', args=[self.t1.pk]), {'plan': item.pk},
                               headers={'X-Modal': '1'}).context['form'].handling

    def test_a_fast_longer_than_the_rule_allows_is_said_never_blocked(self):
        """Last fed at 06:00 on 01.12.2026: 100 h before the plan's time."""
        self.fed(4, at=time(6, 0))
        item = self.plan(days_ahead=0, at='10:00')
        handling = self.handling(item)
        self.assertEqual(handling.warnings, [])
        self.assertIn('The fish have fasted 100.0 h, longer than the harvest rule’s maximum of 96 h.',
                      [str(note) for note in handling.notes])
        self.assertFalse(self.harvest(plan_item=item).acknowledgements.exists())

    def test_a_routine_fast_says_nothing_of_it(self):
        """Last fed at 09:30 on 02.12.2026, half an hour before the fast began: 72.5 h, inside the rule's window (the
        coordinator's call: a rule's maximum is never its minimum)."""
        self.fed(3, at=time(9, 30))
        handling = self.handling(self.plan(days_ahead=0, at='10:00'))
        self.assertEqual(handling.warnings, [])
        self.assertFalse([note for note in handling.notes if 'maximum' in str(note)])

    def test_a_fast_too_short_says_nothing_of_the_maximum(self):
        self.fed(3, at=time(12, 0))                      # 70 h before 10:00: too short, the minimum's warning
        handling = self.handling(self.plan(days_ahead=0, at='10:00'))
        self.assertFalse([note for note in handling.notes if 'maximum' in str(note)])


class ColdPurgeAboveTheMaximumTests(FrozenClock, PlanTimeCase):
    NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    def test_a_purge_short_of_its_degree_days_and_past_its_hours_says_both(self):
        """HLT-4: 50 degree-days, at most 96 h, water of 5 °C and the last meal 8 days ago: 35 degree-days and 198 hours.
        Only the degree-days that lack were said, and the one advice of the dialog was to starve the fish longer."""
        HandlingRule.objects.filter(kind='harvest').update(min_fasting_hours=None, min_fasting_degree_days=D(50),
                                                           max_fasting_hours=96)
        self.fed(8, at=time(6, 0))
        with gate.opened('test fixture: water samples straight in the database'):
            for ago in range(1, 8):
                WaterMeasurement.objects.create(
                    point=point_of(self.t1), source='manual', temperature_c=D(5), created_by=self.user,
                    measured_at=datetime(2026, 12, 9 - ago, 12, tzinfo=UTC))
        result = check.assess('harvest', self.t1, self.today, self.batch)
        self.assertEqual([each.warning for each in result.warnings], ['fasting'])
        self.assertIn('longer than the harvest rule’s maximum of 96 h.', ' '.join(map(str, result.notes)))


class PlannedFastAboveTheMaximumTests(FrozenClock, PlanTestCase):
    """A harvest purge of 50 degree-days alone at 10 °C a day is a planned fast of 120 h, longer than the harvest rule's
    96 h: the plan says so (its minimum and its maximum in hours can no longer contradict each other)."""
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def test_a_planned_fast_longer_than_the_maximum_is_said(self):
        HandlingRule.objects.filter(kind='harvest').update(min_fasting_hours=None, min_fasting_degree_days=D(50))
        from ..models import HandlingPlanItem
        item = HandlingPlanItem.objects.create(kind='harvest', date=self.day(-5), unit=self.t1, batch=self.batch,
                                               facility=self.facility)
        fast = fasting.fast_of(item)
        self.assertEqual(fast.planned_hours, 120)
        self.assertIn('The planned fast is 120 h, longer than the rule’s maximum of 96 h.', fast.why())
        self.assertIn(shown(self.day(-5)), fast.why())
