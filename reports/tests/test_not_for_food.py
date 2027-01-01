"""HRP-3: fish harvested but destroyed or sent to ensilage are a loss. No report to an authority may call them harvested, and
no planned-slaughter notice may hold them; the list of harvests adds them up apart from the fish that went to food."""
from core.testing import rewriting
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from farm.models import HandlingPlanItem, HarvestRecord
from farm.stock import services as stock_services

from .. import compute, due
from ..compute import slaughter
from ..kinds import ReportKind
from ..models import Report
from ..periods import WEEK, Period
from .helpers import OCTOBER, ReportTestCase, day
from .test_daily_losses import JanuaryTestCase, categories, jan
from .test_due import TODAY, DueTestCase

WEEK_43 = Period(WEEK, date(2026, 10, 19))


def harvest(test, unit, batch, on, count, purpose='food', reason='', kilos=None, **fields):
    return stock_services.record_harvest(
        test.user, unit=unit, batch=batch, day=on, count=count, measured_weight_kg=Decimal(kilos or count),
        facility=test.facility, purpose=purpose, loss_reason=reason, **fields)


class MonthlyReportTests(ReportTestCase):
    """The form before January 2027."""

    def setUp(self):
        super().setUp()
        self.batch = stock_services.record_input(
            self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery', day=day(10, 1), year_class=2026,
            lines=[(self.m1, 1000, Decimal(1000))]).movements.get().batch

    def test_destroyed_and_ensiled_fish_are_lost_not_harvested(self):
        harvest(self, self.m1, self.batch, day(10, 12), 300)
        harvest(self, self.m1, self.batch, day(10, 13), 200, 'destruction', 'sick')
        harvest(self, self.m1, self.batch, day(10, 14), 150, 'ensilage', 'slaughter_reject')
        result = compute.compute(self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea))
        self.assertEqual(result.problems, [])
        row, = result.content['units'].values()
        self.assertEqual([item['fish'] for item in row['harvested']], [300])
        self.assertEqual(row['losses'], [{'species': 'SAL', 'cause': 'discarded', 'fish': 200, 'kg': '200.0'},
                                         {'species': 'SAL', 'cause': 'discarded', 'fish': 150, 'kg': '150.0'}])
        self.assertEqual([item['fish'] for item in row['stock']], [350])
        self.assertIn('Harvested in the month and then destroyed or sent to ensilage: 350 fish. They are reported as lost, not '
                      'as harvested (question T3).', result.warnings)
        self.assertEqual(result.questions, ['T3'])
        self.assertReportsAddUp()

    def test_a_harvest_for_food_and_one_recorded_before_it_was_asked_stay_harvested(self):
        operation = harvest(self, self.m1, self.batch, day(10, 12), 300)
        with rewriting(HarvestRecord):
            HarvestRecord.all_objects.filter(pk=operation.pk).delete()              # as the oldest harvests: no record
        result = compute.compute(self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea))
        row, = result.content['units'].values()
        self.assertEqual(([item['fish'] for item in row['harvested']], row['losses'], result.questions), ([300], [], []))

    def test_the_report_page_names_the_cause(self):
        harvest(self, self.m1, self.batch, day(10, 13), 200, 'destruction', 'sick')
        kept = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('reports:report_detail', args=[kept.pk]), {'ui': look}), 'Discarded')

    def test_the_smolt_report_counts_them_as_culled(self):
        young = self.stock(self.k1, 5000, '20', day(10, 1))
        harvest(self, self.k1, young, day(10, 12), 400, 'destruction', 'sick', kilos=8)
        stock_services.record_cull(self.user, unit=self.k1, batch=young, day=day(10, 13), count=30, reason='grading')
        kept = self.report(Report.Kind.SMOLT, OCTOBER)
        result = compute.compute(kept)
        row, = result.content['units'].values()
        self.assertEqual((row['culled'], row['died'], row['fish_at_end']), (430, 0, 4570))
        self.assertFalse([warning for warning in result.warnings if 'has harvests or count adjustments' in warning])
        # a harvest that empties the unit writes its missing fish as an adjustment, which is no cull
        harvest(self, self.k1, young, day(10, 14), 4500, 'destruction', 'sick', kilos=90, everything=True)
        result = compute.compute(kept)
        row, = result.content['units'].values()
        self.assertEqual(row['culled'], 4930)
        self.assertTrue([warning for warning in result.warnings if 'has harvests or count adjustments' in warning])


class PlannedSlaughterTests(DueTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.m1, 1000, '4000', day(10, 1))

    def owed(self):
        return [row.period.key for row in due.due(TODAY).rows if row.kind == ReportKind.SLAUGHTER_PLANNED]

    def notice(self):
        return slaughter.compute(self.facility, WEEK_43)

    def test_a_week_of_destroyed_fish_owes_no_notice_and_the_notice_holds_none_of_them(self):
        harvest(self, self.m1, self.batch, day(10, 20), 200, 'destruction', 'sick', kilos=800)
        self.assertEqual(self.owed(), [])
        result = self.notice()
        self.assertEqual((result.content['localities'], result.content['items']), ({}, []))
        harvest(self, self.m1, self.batch, day(10, 21), 100, kilos=400)
        self.assertEqual(self.owed(), ['2026-W43'])
        site, = self.notice().content['localities'].values()
        self.assertEqual({weekday: kilos for weekday, kilos in site['species']['SAL'].items() if kilos}, {'wednesday': 400})

    def test_a_plan_whose_fish_were_destroyed_is_no_slaughter_and_is_said(self):
        plan = HandlingPlanItem.objects.create(
            kind='harvest', date=day(10, 20), unit=self.m1, batch=self.batch, planned_kg=Decimal(800),
            facility=self.facility, created_by=self.user)
        self.assertEqual(self.owed(), ['2026-W43'])                            # as long as it may go to food
        operation = harvest(self, self.m1, self.batch, day(10, 20), 200, 'ensilage', 'sick', kilos=800, plan_item=plan)
        self.assertEqual(self.owed(), [])
        result = self.notice()
        self.assertEqual((result.content['localities'], result.content['items']), ({}, []))
        self.assertIn('The fish of the planned harvest of M-01 on 20.10.2026 did not go to food (destroyed or ensilage): it is '
                      'not in this report; correct the notice if it was filed.', result.warnings)
        # voided: the plan is open again, and owed again
        stock_services.void(self.user, operation, 'Recorded on the wrong unit')
        self.assertEqual(self.owed(), ['2026-W43'])
        self.assertEqual(self.notice().content['items'], [str(plan.pk)])

    def test_a_planned_harvest_destroyed_at_the_site_is_no_slaughter_of_any_facility(self):
        """HRV-LATE-1: recorded without a facility (the fish went to none), the plan counts at none: the week's notice says
        that its fish are not in it, is not owed, and can be read, filed and compared again as before."""
        plan = HandlingPlanItem.objects.create(
            kind='harvest', date=day(10, 20), unit=self.m1, batch=self.batch, planned_kg=Decimal(800),
            facility=self.facility, created_by=self.user)
        stock_services.record_harvest(
            self.user, unit=self.m1, batch=self.batch, day=day(10, 20), count=200, measured_weight_kg=Decimal(800),
            purpose='destruction', loss_reason='sick', plan_item=plan)
        self.assertEqual(self.owed(), [])
        result = self.notice()
        self.assertEqual((result.content['localities'], result.content['items']), ({}, []))
        self.assertIn('The fish of the planned harvest of M-01 on 20.10.2026 did not go to food (destroyed or ensilage): it is '
                      'not in this report; correct the notice if it was filed.', result.warnings)
        for version in (1, 2, 3):
            rows = {name: queryset.count() for name, queryset in slaughter.scope(self.facility, WEEK_43, version)}
            self.assertEqual((rows['plan_items'], rows['harvests']), (1, 0))
        # a harvest for food of the same week is the only one in it
        harvest(self, self.m1, self.batch, day(10, 21), 100, kilos=400)
        site, = self.notice().content['localities'].values()
        self.assertEqual({weekday: kilos for weekday, kilos in site['species']['SAL'].items() if kilos}, {'wednesday': 400})


class From2027Tests(JanuaryTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stocked(self.m1, 1000, '1000', date(2026, 12, 20))

    def test_they_are_a_loss_of_the_day_by_the_reason_the_harvest_says(self):
        harvest(self, self.m1, self.batch, jan(6), 300)
        harvest(self, self.m1, self.batch, jan(6), 200, 'destruction', 'infection')
        harvest(self, self.m1, self.batch, jan(6), 50, 'ensilage', 'slaughter_reject')
        result = self.january()
        self.assertEqual(result.problems, [])
        key = categories()
        self.assertEqual(self.cohorts(result, jan(6))['SAL 2026']['lost'], {
            key['Avliving: Infeksjonssykdommer']: 200, key['Utkast slakteri']: 50})
        row, = result.content['units'].values()
        self.assertEqual([item['fish'] for item in row['harvested']], [300])
        self.assertEqual(result.questions, ['T3'])

    def test_a_harvest_that_does_not_say_why_keeps_the_report_from_being_ready(self):
        harvest(self, self.m1, self.batch, jan(6), 200, 'destruction')         # recorded before the reason was asked
        result = self.january()
        self.assertEqual(self.cohorts(result, jan(6))['SAL 2026']['unplaced'], {'harvest': 200})
        self.assertEqual(result.problems, [
            'Harvested from 1 (06.01.2027): 200 fish that did not go to food, and the harvest does not say why: void it and '
            'record it again with the reason.'])


class HarvestedListTests(ReportTestCase):
    def test_food_and_not_for_food_are_added_up_apart_in_both_looks(self):
        batch = self.stock(self.m1, 1000, '1000', day(10, 1))
        harvest(self, self.m1, batch, day(10, 12), 300, kilos=310)
        harvest(self, self.m1, batch, day(10, 13), 200, 'destruction', 'sick', kilos=190)
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))
        shown = self.client.get(reverse('farm:harvests'), {'ui': 'classic'})
        self.assertEqual((shown.context['grand'].weighed_kg, shown.context['grand_not_food'].weighed_kg), (310, 190))
        self.assertEqual([(total.label, total.for_food, total.fish) for total in shown.context['by_batch']],
                         [(batch.code, False, 200), (batch.code, True, 300)])
        self.assertContains(shown, 'not for food')
        self.assertContains(shown, 'Not for food (destroyed or ensilage)')
        page = self.client.get(reverse('farm:harvests'), {'ui': 'next', 'view': 'site'})
        self.assertContains(page, 'Not for food (destroyed or ensilage)')
        self.assertContains(page, 'not for food')

    def test_the_list_and_its_totals_of_the_fish_for_food_or_of_the_others(self):
        batch = self.stock(self.m1, 1000, '1000', day(10, 1))
        harvest(self, self.m1, batch, day(10, 12), 300, kilos=310)
        harvest(self, self.m1, batch, day(10, 13), 200, 'destruction', 'sick', kilos=190)
        harvest(self, self.m1, batch, day(10, 14), 100, 'ensilage', 'sick', kilos=95)
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))
        for look in ('classic', 'next'):
            for chosen, fish in (('yes', [300]), ('no', [100, 200]), ('', [100, 200, 300]), ('elsewhere', [100, 200, 300])):
                with self.subTest(look=look, food=chosen):
                    shown = self.client.get(reverse('farm:harvests'), {'ui': look, 'food': chosen})
                    self.assertEqual([row['harvest'].fish for row in shown.context['rows']], fish)
                    self.assertEqual(sum(total.fish for total in shown.context['by_site']), sum(fish))
                    self.assertEqual({total.for_food for total in shown.context['by_site']},
                                     {'yes': {True}, 'no': {False}}.get(chosen, {True, False}))
                    self.assertEqual(shown.context['filtered'], chosen in ('yes', 'no'))
