"""The day a harvest or a transport is offered and recorded on: a plan recorded late starts on today (11-G2), and a harvest is
never planned unseen before the fish may be harvested (11-G5)."""

from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.crud import DRAFT

from ..handling import check, fasting
from ..handling.withdrawal import WithdrawalBlock
from ..models import HandlingPlanItem, ProductionPlan
from ..resources.harvest_plan import HandlingPlanItemResource
from ..stock.dates import shown_date
from .test_harvest import HarvestTestCase, no_provider, provider
from .test_protocols import ProtocolTestCase


class RecordedLateTests(HarvestTestCase):
    def test_a_plan_that_slipped_is_recorded_on_today_with_its_day_beside(self):
        for kind, fields in (('harvest', {'facility': self.facility}), ('transfer', {'destination_unit': self.t2})):
            for days_ago in (2, -3):
                with self.subTest(kind=kind, days_ago=days_ago):
                    item = HandlingPlanItem.objects.create(kind='harvest' if kind == 'harvest' else 'transport', unit=self.t1,
                                                           batch=self.batch, date=self.day(days_ago), **fields)
                    form = self.client.get(reverse(f'farm:stock_{kind}', args=[self.t1.pk]), {'plan': item.pk}).context['form']
                    self.assertEqual(form['date'].value(), self.today)
                    self.assertEqual(form['date'].help_text, f'Planned for {shown_date(item.date)}.')

    def test_the_fast_is_checked_on_the_day_it_happens(self):
        """Planned for two days ago, fed yesterday: on the plan's day the fish had fasted; today they have not."""
        self.fed(9)
        self.fed(1)
        item = HandlingPlanItem.objects.create(kind='harvest', unit=self.t1, batch=self.batch, date=self.day(2),
                                               facility=self.facility)
        url = reverse('farm:stock_harvest', args=[self.t1.pk])
        warned = self.client.get(url, {'plan': item.pk}).context['form'].handling.warnings
        self.assertEqual([warning.warning for warning in warned], ['fasting'])
        self.assertEqual(self.assess(days_ago=2).warnings, [])


class PlanListReadsTests(HarvestTestCase):
    def test_a_longer_list_costs_no_more_and_shows_the_same(self):
        """HRP-7: 36 queries for every open plan of the whole list; now the same number for two plans and for twelve."""
        self.fed(1)
        url = reverse('farm:handlingplanitem_list')

        def plan(count):
            for index in range(count):
                HandlingPlanItem.objects.create(
                    unit=self.t1, batch=self.batch, date=self.day(-3 - index % 2),
                    **({'kind': 'harvest', 'facility': self.facility} if index % 3 else
                       {'kind': 'transport', 'destination_unit': self.t2}))

        def cost():
            self.client.get(url)
            with CaptureQueriesContext(connection) as queries:
                rows = self.client.get(url).context['objects']
            return len(queries), rows
        plan(2)
        two, _rows = cost()
        plan(10)
        twelve, rows = cost()
        self.assertEqual((len(rows), twelve), (12, two))
        for row in rows:                                          # each as its own reader says it
            item = row['item']
            self.assertEqual(row['fast'].why(), fasting.fast_of(item).why())
            self.assertEqual(row['withdrawal'], [])
            self.assertEqual(row['earliest'], check.earliest(item.unit, item.batch) if item.kind == 'harvest' else None)
            self.assertIn(f'plan={item.pk}', row['record_url'])

    def test_a_page_works_out_its_own_rows_only(self):
        for index in range(3):
            HandlingPlanItem.objects.create(kind='harvest', unit=self.t1, batch=self.batch, date=self.day(-3 - index),
                                            facility=self.facility)
        with mock.patch.object(HandlingPlanItemResource, 'page_size', 2), \
                mock.patch.object(check, 'earliest_of', wraps=check.earliest_of) as asked:
            for page, dates in ((1, [self.day(-5), self.day(-4)]), (2, [self.day(-3)])):
                rows = self.client.get(reverse('farm:handlingplanitem_list'), {'page': page, 'status': 'planned'}).context['objects']
                self.assertEqual([row['item'].date for row in rows], dates)
                self.assertEqual(len(asked.call_args.args[0]), len(dates))


class PlannedInsideAWithdrawalTests(HarvestTestCase):
    def setUp(self):
        super().setUp()
        ProductionPlan.objects.create(batch=self.batch, target_weight_g=55)
        ProtocolTestCase.assign(self, ProtocolTestCase.make_protocol(self, bands=((0, None, None),), columns=('10',),
                                                                     sfr=(('1.00',),)), unit=self.t1)
        ProtocolTestCase.water(self, '10')                                      # the target is reached in 9 days
        self.create = reverse('farm:handlingplanitem_create')

    def held(self, until):
        return provider(WithdrawalBlock(self.batch, until, False, '', None))

    def offered(self):
        """(the day Production plans' link offers, the batch plan's, the day the form opens on and its note). The links write
        the day as an address does; the form reads it as a day (core.query.starting), which its box writes the page's way."""
        row = self.client.get(reverse('farm:productionplan_list')).context['objects'][0]
        part, = self.client.get(reverse('farm:batch_plan'), {'batch': self.batch.pk}).context['parts']
        form = self.client.get(row['plan_harvest_url']).context['form']
        opened = form['date'].value()
        self.assertTrue(opened is None or shown_date(opened) in str(form['date']), str(form['date']))
        return row['prefill'].get('date'), part.row['prefill'].get('date'), opened and opened.isoformat(), form['date'].help_text

    def test_plan_harvest_offers_the_later_of_the_target_and_the_withdrawals_end(self):
        target, later = self.day(-9).isoformat(), self.day(-20)
        self.assertEqual(self.offered(), (target, target, target, ''))
        with self.held(self.day(-4)):                                           # over before the target
            self.assertEqual(self.offered()[:3], (target, target, target))
        with self.held(later):
            self.assertEqual(self.offered(), (later.isoformat(), later.isoformat(), later.isoformat(), ''))

    def test_with_an_end_not_known_no_day_is_offered_and_the_form_says_why(self):
        with self.held(None):
            listed, batch, day, said = self.offered()
        self.assertEqual((listed, batch, day), (None, None, None))
        # These fish have no feeding on record: that their fast is not checked is said beside it.
        self.assertEqual(said, 'Earliest suitable harvest date: not known. Medicine withdrawal decides: end unknown. No feeding of '
                               f'these fish is recorded in the 31 days before {shown_date(self.day(0))}: the fast is not checked.')

    def test_a_plan_inside_a_withdrawal_is_said_on_the_form_and_saved(self):
        until, inside = self.day(-20), self.day(-5)
        said = (f'The fish are still in a medicine withdrawal on {shown_date(inside)} ({self.batch.code}: harvest from '
                f'{shown_date(until)}): a harvest for food is refused then.')
        data = {'kind': 'harvest', 'date': inside.isoformat(), 'unit': str(self.t1.pk), 'batch': str(self.batch.pk),
                'facility': str(self.facility.pk), 'planned_count': '100'}
        with self.held(until):
            for look in ('classic', 'next'):
                drafted = self.client.post(f'{self.create}?ui={look}', {**data, DRAFT: '1'})
                self.assertContains(drafted, said)
            saved = self.client.post(self.create, data, follow=True)
        item = HandlingPlanItem.objects.get()
        self.assertEqual(item.date, inside)
        self.assertIn(said, [str(message) for message in saved.context['messages']])

    def test_a_withdrawal_that_is_not_checked_is_said(self):
        with no_provider():
            self.assertEqual(self.offered()[3], 'The medicine withdrawal is not checked.')

    def test_a_transport_moves_live_fish_and_is_not_asked(self):
        with self.held(self.day(-20)):
            form = self.client.get(self.create, {'kind': 'transport', 'unit': self.t1.pk, 'batch': self.batch.pk}).context['form']
        self.assertEqual((form['date'].value(), form['date'].help_text), (self.today, ''))
