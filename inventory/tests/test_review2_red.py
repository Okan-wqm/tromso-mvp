"""The REVIEW-2 numbers (H2-1, H2-2, H2-3) in 8520aca7's own words (count_side, replaces): each must fail on the
number it pins, not on an unknown keyword."""

from .. import read, services
from ..models import InventoryOperation
from .helpers import D, StoreTestCase


class ReviewTwoRedTests(StoreTestCase):
    def count(self, location, quantity, days_ago=2, **fields):
        return services.count(self.user, location=location, day=self.day(days_ago),
                              lines=[(self.lot(), D(quantity))], **fields)

    def issue(self, quantity, days_ago=2, **fields):
        return services.issue(self.user, location=self.store, lot=self.lot(), day=self.day(days_ago),
                              quantity=D(quantity), reason='samples', **fields)

    def test_h2_1_a_transfer_before_both_counts_of_a_stock_take(self):
        self.receive('500', days_ago=5)
        self.receive('200', days_ago=5, location=self.silo)
        self.count(self.store, '400')                         # 10:00
        self.count(self.silo, '300')                          # 10:30
        services.transfer(self.user, source=self.store, lot=self.lot(), destination=self.silo, day=self.day(2),
                          quantity=D(100), count_side='before')          # it happened at 08:00
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (400, 300))

    def test_h2_1_a_delivery_split_over_two_counted_locations(self):
        self.receive('500', days_ago=5)
        self.count(self.store, '600')
        self.count(self.silo, '100')
        services.receive(self.user, supplier=self.mill, day=self.day(2), count_side='before', lines=[
            (self.feed, 'L1', self.today + __import__('datetime').timedelta(days=60), self.store, D(100), None, ''),
            (self.feed, 'L1', self.today + __import__('datetime').timedelta(days=60), self.silo, D(100), None, '')])
        self.assertEqual((self.on_hand(self.store), self.on_hand(self.silo)), (600, 100))

    def test_h2_1_two_counts_of_one_location(self):
        self.receive('1000', days_ago=5)
        first = self.count(self.store, '900')
        second = self.count(self.store, '900')
        self.issue('100', count_side='before')               # 08:00, before both
        lot = self.lot()
        self.assertEqual((read.count_variances(first), read.count_variances(second)),
                         ([(lot, D(900), D(900), D(0))], [(lot, D(900), D(900), D(0))]))

    def test_h2_2_entered_again_on_another_day(self):
        self.receive('1500', days_ago=5)
        issued = self.issue('100', days_ago=3)               # the wrong day, by mistake
        self.count(self.store, '1500')
        services.void(self.user, issued, 'The wrong day')
        self.issue('100', count_side='after', replaces=issued)
        self.assertEqual(self.on_hand(self.store), 1400)

    def test_h2_3_a_count_entered_again_after_a_forgotten_delivery(self):
        self.receive('1500', days_ago=5)
        counted = self.count(self.store, '1570')             # a morning delivery of 100 included
        services.void(self.user, counted, 'A delivery was forgotten')
        self.receive('100', days_ago=2, count_side='before')
        self.count(self.store, '1570', replaces=counted)
        self.assertEqual(self.on_hand(self.store), 1570)
        self.assertEqual(InventoryOperation.objects.get(replaces=counted).kind, 'count')
