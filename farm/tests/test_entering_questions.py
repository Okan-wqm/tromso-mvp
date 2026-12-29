"""7-G10 (behaviour catalogue, chapter 7, found by the walk: run 48743662175, the cull's void saved without the tick,
302 where 422 was expected): fish that enter a unit are asked the same questions however they enter, whether a new
operation brings them (a stocking, a transfer, a grading) or a void brings them back (the void of a mortality, a cull, a
harvest, a delivery, an escape, a transfer or a grading out of the unit). Before, a void asked only when it newly put a
unit over its max biomass, so a unit already over took any number of fish back with no box ticked and nothing in the log.
One function says which fish a change brings into which units (farm.stock.services.entering); the questions of step 5
are asked of those, at the change's own moment.

The guard: every kind of stock operation, and every reason of a count adjustment, is classified here, recorded and
voided against a unit already over its capacity, so a new kind or reason (a new way in) fails this test until it is
classified and asked as the others are. A count adjustment is an escape (fish out) or a count correction (REVIEW-06-08
M3), which brings fish in when it finds more than the book (up) and whose void brings them back when it found fewer
(down); the other reasons are written by no service, and the write path refuses them.

The farm: T-01 (5,000 kg) holds 50,000 salmon of 110 g, 5,500 kg, stocked with the box ticked 10 days ago; T-02 holds
1,000 salmon of 110 g. The species has no size limit here: only the capacity is asked."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import AuditLog

from ..models import StockOperation
from ..models.stock import AdjustmentReason, OperationKind
from ..stock import services
from .helpers import make_facility
from .test_stock import StockTestCase

D = Decimal
DAY = 5
CAPACITY = 'More fish than the unit, its system or its site may hold, accepted'


def stocked(test, ack):
    return test.stock(test.t1, count=10, weight='110', days_ago=DAY, ack=ack).movements.get().operation


def transfer_in(test, ack):
    return services.record_transfer(test.user, source=test.t2, batch=test.other, day=test.day(DAY),
                                    legs=[(test.t1, 10)], reason='split', ack=ack)


def graded_in(test, ack):
    return services.record_grading(test.user, source=test.t2, batch=test.other, day=test.day(DAY),
                                   outputs=[(test.t1, 10, D(110), 'Large')], remainder_avg_weight_g=D(110), ack=ack)


def stocked_elsewhere(test):
    return test.stock(test.t2, count=10, weight='110', days_ago=DAY).movements.get().operation


def transfer_out(test, ack=False):
    return services.record_transfer(test.user, source=test.t1, batch=test.batch, day=test.day(DAY),
                                    legs=[(test.t2, 10)], reason='split')


def graded_out(test, ack=False):
    return services.record_grading(test.user, source=test.t1, batch=test.batch, day=test.day(DAY),
                                   outputs=[(test.t2, 10, D(110), 'Small')], remainder_avg_weight_g=D(110))


def died(test, ack=False):
    return services.record_mortality(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count=10,
                                     cause='disease')


def culled(test, ack=False):
    return services.record_cull(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count=10,
                                reason='deformed')


def weighed(test, ack=False):
    return services.record_weighing(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), avg_weight_g=D(110))


def harvested(test, ack=False):
    return services.record_harvest(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count=10,
                                   measured_weight_kg=D('1.1'), facility=test.facility)


def delivered(test, ack=False):
    return services.record_delivery(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count=10,
                                    destination='Nordic Smolt AS')


def escaped(test, ack=False):
    return services.record_escape(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count=10,
                                  cause='A net tore')


def corrected_up(test, ack=False):
    return services.record_count_correction(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY), count_delta=10,
                                            reason='Recounted at the grading', ack=ack)


def corrected_up_ticked(test, ack=False):
    """Fish found, the box ticked (T-01 is over its capacity already): its void takes them out again."""
    return corrected_up(test, ack=True)


def corrected_down(test, ack=False):
    return services.record_count_correction(test.user, unit=test.t1, batch=test.batch, day=test.day(DAY),
                                            count_delta=-10, reason='Recounted at the grading')


# (kind, a count adjustment's reason): [(an operation of the kind in T-01, whether it brings fish INTO T-01 (asked);
#        an operation of the kind whose void brings fish back into T-01, whether that void is asked)]; None: no service
#        writes it, and the write path refuses it.
KINDS = {
    (OperationKind.INPUT, None): [(stocked, True, stocked_elsewhere, False)],     # a void of a stocking takes fish out
    (OperationKind.TRANSFER, None): [(transfer_in, True, transfer_out, True)],
    (OperationKind.GRADING, None): [(graded_in, True, graded_out, True)],
    (OperationKind.MORTALITY, None): [(died, False, died, True)],
    (OperationKind.CULL, None): [(culled, False, culled, True)],
    (OperationKind.WEIGHING, None): [(weighed, False, weighed, False)],          # a weighing moves no fish
    (OperationKind.HARVEST, None): [(harvested, False, harvested, True)],
    (OperationKind.DELIVERY, None): [(delivered, False, delivered, True)],
    (OperationKind.ADJUSTMENT, AdjustmentReason.ESCAPE): [(escaped, False, escaped, True)],
    # a recount that finds more fish brings them in, and its void takes them out; one that finds fewer, the other way
    (OperationKind.ADJUSTMENT, AdjustmentReason.COUNT_CORRECTION): [(corrected_up, True, corrected_up_ticked, False),
                                                                    (corrected_down, False, corrected_down, True)],
    (OperationKind.ADJUSTMENT, AdjustmentReason.UNACCOUNTED_LOSS): None,
    (OperationKind.ADJUSTMENT, AdjustmentReason.OTHER): None,
}
CASES = [(key, case) for key, cases in KINDS.items() for case in cases or ()]


class EnteringQuestionsTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.salmon.max_weight_ratio = None
        self.salmon.save()
        self.facility = make_facility()
        self.batch = self.stock(self.t1, count=50000, weight='110', days_ago=10, ack=True)     # 5,500 kg of 5,000
        self.other = self.stock(self.t2, count=1000, weight='110', days_ago=10)

    def test_every_kind_of_stock_operation_is_classified(self):
        every = {(kind, None) for kind in OperationKind.values if kind != OperationKind.ADJUSTMENT}
        every |= {(OperationKind.ADJUSTMENT, reason) for reason in AdjustmentReason.values}
        self.assertEqual(set(KINDS), every, 'a new kind of stock operation, or a new reason of a count adjustment: say '
                                            'whether it, or its void, brings fish into a unit')

    def test_fish_brought_into_a_unit_over_its_capacity_are_asked_about_however_they_come(self):
        for kind, (record, asked, _void, _void_asked) in CASES:
            with self.subTest(kind=kind, record=record.__name__), transaction.atomic():
                if asked:
                    with self.assertRaises(ValidationError) as caught:
                        record(self, ack=False)
                    self.assertEqual(set(caught.exception.message_dict), {'over_capacity_ack'})
                    self.assertTrue(record(self, ack=True).over_capacity_ack)
                else:
                    self.assertFalse(record(self, ack=False).over_capacity_ack)
                transaction.set_rollback(True)

    def test_a_void_that_brings_fish_back_into_a_unit_over_its_capacity_asks_as_an_arrival_does(self):
        for kind, (_record, _asked, operation_of, asked) in CASES:
            with self.subTest(kind=kind, record=operation_of.__name__), transaction.atomic():
                operation = operation_of(self)
                if asked:
                    with self.assertRaises(ValidationError) as caught:
                        services.void(self.user, operation, 'typo')
                    self.assertEqual(set(caught.exception.message_dict), {'over_capacity_ack'})
                    self.assertIn('T-01 would hold', caught.exception.message_dict['over_capacity_ack'][0])
                    self.assertFalse(StockOperation.all_objects.get(pk=operation.pk).is_deleted)
                    services.void(self.user, operation, 'typo', ack=True)
                    entry = AuditLog.objects.get(entity_id=str(operation.pk), action='void')
                    self.assertEqual(entry.changes[CAPACITY], [None, 'Yes'])
                else:
                    services.void(self.user, operation, 'typo')
                    entry = AuditLog.objects.get(entity_id=str(operation.pk), action='void')
                    self.assertNotIn(CAPACITY, entry.changes)
                self.assertTrue(StockOperation.all_objects.get(pk=operation.pk).is_deleted)
                transaction.set_rollback(True)

    def test_the_gate_is_the_fish_coming_in_never_a_list_of_kinds(self):
        """REVIEW-1 of core-fixes-4, L9: whether step 5 asks is decided by the fish a change brings in (`entering`, by
        each line's count), never by a list of the kinds that may: a kind left off such a list would bring fish in
        unasked. With the list emptied, a recount that finds fish is still asked, and a stocking."""
        from unittest import mock
        from farm.models import stock as stock_models
        with mock.patch.object(stock_models, 'ARRIVING_OPERATIONS', ()), mock.patch.object(services, 'ARRIVING_OPERATIONS', (), create=True):
            for record in (corrected_up, stocked):
                with self.subTest(record=record.__name__), transaction.atomic():
                    with self.assertRaises(ValidationError) as caught:
                        record(self, ack=False)
                    self.assertIn('over_capacity_ack', caught.exception.message_dict)
                    transaction.set_rollback(True)

    def test_the_void_dialog_asks_with_the_box_for_a_unit_already_over(self):
        """The walk's case: the cull's void through its dialog, refused (422) with the box, saved once it is ticked."""
        from django.urls import reverse
        operation = culled(self)
        url = f'{reverse("farm:stock_void", args=[operation.pk])}?unit={self.t1.pk}'
        response = self.client.post(url, {'reason': 'typo'})
        self.assertContains(response, 'name="over_capacity_ack"', status_code=422)
        self.assertFalse(StockOperation.all_objects.get(pk=operation.pk).is_deleted)
        self.client.post(url, {'reason': 'typo', 'over_capacity_ack': 'on'})
        self.assertTrue(StockOperation.all_objects.get(pk=operation.pk).is_deleted)
