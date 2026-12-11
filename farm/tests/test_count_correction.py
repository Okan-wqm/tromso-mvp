"""A fish count corrected (REVIEW-06-08 M3; 7-G7): a recount that finds fewer or more fish than the book (a vaccination
count, a counter at a sea transfer) is entered as what it is, a count correction, never as a mortality (which would
inflate the deaths every report counts) or an escape (which starts Fiskeridirektoratet's escape notice). Before, the
database knew the reason (AdjustmentReason.COUNT_CORRECTION) and the monthly biomass report had its "counting error"
column (reports/compute/biomass.py), but no page wrote one, and fish found above the book could not be entered at all.

The write path (farm/stock/services.py `record_count_correction`): fewer or more fish of a batch in a unit on a day, with
the reason the counts differ (required), as a count adjustment of the reason count_correction. The fish leave or join
the book at the batch's average in the unit; fish found are asked about as an arrival is (above the max biomass, a size
mix). It is a stock write like the others: the right to record stock operations, the correction window, the locks, the
withdrawal guard, the void, the log, and sealed on its unit and day (core.sealing).

The fish: StockTestCase's T-01 (5,000 kg max), 2,000 salmon of 125 g (250 kg) stocked 10 days ago."""
import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..models import EscapeRecord, StockOperation
from ..stock import integrity, read, services
from .test_stock import StockTestCase


class CountCorrectionTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=2000, weight='125', days_ago=10)

    def correct(self, delta, days_ago=2, reason='Counted at vaccination', **fields):
        return services.record_count_correction(self.user, unit=self.t1, batch=self.batch, day=self.day(days_ago),
                                                count_delta=delta, reason=reason, **fields)

    def url(self):
        return reverse('farm:stock_count', args=[self.t1.pk])

    def data(self, **fields):
        return {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(),
                'direction': 'fewer', 'count': '60', 'reason': 'Counted at vaccination', **fields}

    def test_fewer_fish_found_leave_the_book_as_a_count_correction_never_as_deaths_or_an_escape(self):
        operation = self.correct(-60)
        line = operation.movements.get()
        self.assertEqual((operation.kind, operation.notes, line.kind, line.count_delta, line.reason),
                         ('adjustment', 'Counted at vaccination', 'adjustment', -60, 'count_correction'))
        stock = read.stock_of([self.t1])[self.t1.pk]
        self.assertEqual((stock.count, stock.biomass_kg, stock.avg_weight_g), (1940, Decimal('242.5'), 125))
        self.assertEqual((stock.deaths, stock.culls, stock.survival), (0, 0, 100))
        self.assertFalse(EscapeRecord.all_objects.exists())
        logged = AuditLog.objects.filter(entity_type='stock operation').latest('created_at')
        self.assertIn('Count correction', logged.entity_label)
        self.assertStockAddsUp()

    def test_more_fish_found_join_the_book_at_the_average(self):
        self.correct(40)
        stock = read.stock_of([self.t1])[self.t1.pk]
        self.assertEqual((stock.count, stock.biomass_kg, stock.avg_weight_g), (2040, Decimal('255'), 125))
        self.assertEqual(stock.deaths, 0)
        self.assertStockAddsUp()

    def test_what_the_service_refuses(self):
        self.assertEqual(self.refused(self.correct, -60, reason='  '),
                         {'reason': ['Say why the count differs from the book: how and when the fish were counted.']})
        self.assertEqual(self.refused(self.correct, 0), {'count': ['Give the number of fish: at least 1.']})
        self.assertIn('count', self.refused(self.correct, -5000))
        self.assertFalse(StockOperation.objects.filter(kind='adjustment').exists())

    def test_only_who_may_record_stock_may_correct_a_count(self):
        reader = type(self.user).objects.create_user('ola', 'ola@example.com', 'x')
        with self.assertRaises(PermissionDenied):
            services.record_count_correction(reader, unit=self.t1, batch=self.batch, day=self.day(1), count_delta=-5,
                                             reason='Recount')
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.url(), headers={'X-Modal': '1'}).status_code, 403)
        self.assertEqual(self.client.post(self.url(), self.data(), headers={'X-Modal': '1'}).status_code, 403)
        self.assertFalse(StockOperation.objects.filter(kind='adjustment').exists())

    def test_fish_found_above_the_max_biomass_are_asked_about_as_an_arrival_is(self):
        full = self.stock(self.t2, count=39000, weight='125', days_ago=10)       # 4,875 kg of T-02's 5,000
        errors = self.refused(services.record_count_correction, self.user, unit=self.t2, batch=full,
                              day=self.day(1), count_delta=2000, reason='Counter at transfer')
        self.assertIn('over_capacity_ack', errors)
        operation = services.record_count_correction(self.user, unit=self.t2, batch=full, day=self.day(1),
                                                     count_delta=2000, reason='Counter at transfer', ack=True)
        self.assertTrue(operation.over_capacity_ack)

    def test_a_void_puts_the_count_back(self):
        operation = self.correct(-60)
        services.void(self.user, operation, 'Recounted')
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].count, 2000)
        self.assertStockAddsUp()

    def test_the_drawer_offers_it_and_the_dialog_records_both_directions(self):
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(drawer, self.url())
        self.assertContains(drawer, 'Count correction')
        form = self.client.get(self.url(), headers={'X-Modal': '1'})
        self.assertEqual(form.status_code, 200)
        self.assertEqual(set(form.context['form'].fields) >= {'batch', 'date', 'direction', 'count', 'reason',
                                                              'over_capacity_ack'}, True)
        self.assertEqual(self.client.post(self.url(), self.data(), headers={'X-Modal': '1'}).status_code, 204)
        self.assertEqual(self.client.post(self.url(), self.data(direction='more', count='25'),
                                          headers={'X-Modal': '1'}).status_code, 204)
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].count, 2000 - 60 + 25)
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, f'Count corrected: 25 more fish of {self.batch.code} in T-01.')
        refused = self.client.post(self.url(), self.data(reason=''), headers={'X-Modal': '1'})
        self.assertEqual(refused.status_code, 422)
        self.assertEqual(set(refused.context['form'].errors), {'reason'})

    def test_the_new_look_draws_the_same_dialog_and_saves_through_it(self):
        page = self.client.get(self.url(), {'ui': 'next'})
        props = props_of(page.content.decode(), 'record-form')
        names = {field['name'] for tab in props['form']['tabs'] for fieldset in tab['fieldsets']
                 for field in fieldset['fields']}
        self.assertTrue({'date', 'direction', 'count', 'reason'} <= names, names)     # one batch: hidden, not asked
        saved = self.client.post(f'{self.url()}?ui=next', self.data(direction='more', count='10'))
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].count, 2010)

    def test_check_stock_takes_a_count_correction_without_an_escape_record(self):
        self.correct(-60)
        self.correct(15, days_ago=1)
        self.assertEqual(integrity.problems(), [])
