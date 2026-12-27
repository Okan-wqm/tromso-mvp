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

    def test_survival_is_of_the_fish_there_were_whichever_way_the_recounts_went(self):
        """Audit STK-9: a recount up counted as fish that came in and one down did not, so +80 and -80 moved "Survival
        here" (90.0 % to 90.7); and the batch's was of the fish stocked alone, so it could read below zero."""
        def survival():
            stock = read.stock_of([self.t1])[self.t1.pk]
            return stock.survival, stock.shares[0].survival, stock.shares[0].batch_survival
        self.mortality(self.batch, 200, days_ago=5)
        self.assertEqual(survival(), (90, 90, 90))
        self.correct(80)
        self.correct(-80)
        self.assertEqual(survival(), (90, 90, 90))
        self.correct(-1000)                                          # there were 1,000 fish: 200 of them died
        self.assertEqual(survival(), (80, 80, 80))

    def test_a_batchs_survival_is_never_below_zero(self):
        self.mortality(self.batch, 1900, days_ago=5)
        self.correct(140, large_count_ack=True)                      # 240 there: 2,140 came in
        self.mortality(self.batch, 160, days_ago=1)
        share = read.stock_of([self.t1])[self.t1.pk].shares[0]
        self.assertEqual((share.count, round(share.batch_survival, 2), round(share.survival, 2)),
                         (80, Decimal('3.74'), Decimal('3.74')))     # 1 - 2,060 / 2,140; the batch's read -3.0 %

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


class CountCorrectionGuardsTests(StockTestCase):
    """The guards around a count correction (REVIEW-1 of core-fixes-5, L2): every refusal, the questions it is asked as an
    arrival, what is skipped by decision (the coordinator's call of 2026-12-12), and the write path's one rule of a count
    adjustment's records."""

    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=2000, weight='125', days_ago=10)

    def correct(self, delta, unit=None, days_ago=2, **fields):
        return services.record_count_correction(self.user, unit=unit or self.t1, batch=self.batch,
                                                day=self.day(days_ago), count_delta=delta,
                                                reason='Counted at vaccination', **fields)

    def test_more_than_a_tenth_of_the_book_found_is_asked_again_and_logged_critical(self):
        errors = self.refused(self.correct, 201)                  # 2,000 in the book: above 200 is asked
        [message] = errors['large_count_ack']
        self.assertIn('201 more fish of', message)
        self.assertIn('more than 10 % of the 2,000 fish', message)
        self.assertFalse(StockOperation.objects.filter(kind='adjustment').exists())
        operation = self.correct(201, large_count_ack=True)
        logged = AuditLog.objects.filter(entity_type='stock operation').latest('created_at')
        self.assertEqual((logged.entity_id, logged.severity), (str(operation.pk), AuditLog.Severity.CRITICAL))
        self.assertIn('Count correction above a tenth of the book acknowledged', logged.changes)

    def test_a_tenth_of_the_book_or_fewer_fish_found_are_not_asked_again(self):
        operation = self.correct(200)
        self.assertEqual(AuditLog.objects.filter(entity_type='stock operation').latest('created_at').severity,
                         AuditLog.Severity.NORMAL)
        self.correct(-1500)                                        # fewer fish: bounded by the book itself
        self.assertTrue(operation.pk)

    def test_the_dialog_asks_with_its_box(self):
        url = reverse('farm:stock_count', args=[self.t1.pk])
        data = {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(),
                'direction': 'more', 'count': '300', 'reason': 'Counter at the sea transfer'}
        refused = self.client.post(url, data, headers={'X-Modal': '1'})
        self.assertEqual(refused.status_code, 422)
        self.assertIn('large_count_ack', refused.context['form'].errors)
        self.assertContains(refused, 'name="large_count_ack"', status_code=422)
        saved = self.client.post(url, {**data, 'token': str(uuid.uuid4()), 'large_count_ack': 'on'},
                                 headers={'X-Modal': '1'})
        self.assertEqual(saved.status_code, 204)
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].count, 2300)

    def test_fish_found_of_a_batch_the_unit_does_not_hold_are_refused(self):
        errors = self.refused(self.correct, 10, unit=self.t2)
        self.assertEqual(errors, {'count': [f'No fish of {self.batch.code} are in T-02 on {services.shown_date(self.day(2))}: '
                                            f'a recount corrects the fish that are there.']})

    def test_the_units_status_and_a_closed_site_do_not_stop_fish_found_by_decision(self):
        from ..models import Site, Tank
        Tank.objects.filter(pk=self.t1.pk).update(status=Tank.Status.MAINTENANCE)
        Site.objects.filter(pk=self.bergen.pk).update(status=Site.Status.CLOSED)
        self.t1.refresh_from_db()
        operation = self.correct(10)
        self.assertEqual(operation.movements.get().count_delta, 10)

    def test_a_void_of_fish_found_takes_them_out_again(self):
        operation = self.correct(40)
        services.void(self.user, operation, 'Counted twice')
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].count, 2000)
        self.assertStockAddsUp()

    def test_fish_found_beside_a_lot_of_another_size_are_asked_the_size_question(self):
        self.salmon.max_weight_ratio = Decimal(3)                 # 900 g beside 125 g: 7.2 times as heavy
        self.salmon.save()
        self.stock(count=100, weight='900', days_ago=5, size_mix_ack=True)
        errors = self.refused(self.correct, 10)
        self.assertIn('size_mix_ack', errors)
        self.assertTrue(self.correct(10, size_mix_ack=True).size_mix_ack)

    def test_the_write_path_takes_a_count_adjustment_only_as_an_escape_or_a_count_correction(self):
        from ..models.stock import AdjustmentReason, MovementKind, OperationKind
        for reasons in ([AdjustmentReason.OTHER], [AdjustmentReason.UNACCOUNTED_LOSS],
                        [AdjustmentReason.COUNT_CORRECTION, AdjustmentReason.ESCAPE]):
            with self.subTest(reasons=reasons), self.assertRaises(ValueError):
                services._commit(self.user, OperationKind.ADJUSTMENT, self.day(2), [
                    services.Entry(self.t1, self.batch, MovementKind.ADJUSTMENT, -5, reason=reason)
                    for reason in reasons])
        self.assertFalse(StockOperation.objects.filter(kind='adjustment').exists())
