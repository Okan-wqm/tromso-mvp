"""What the Storage overview and the Stock tab say of a store that ran empty, is new or was deleted: the correctness audit
of 2026-12-26 (INV-2, INV-3, INV-V4)."""
from pathlib import Path

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from farm import withdrawal_gate
from farm.models import FeedingRecord, Tank

from .. import integrity, read, services
from .helpers import D, StoreTestCase


class FedStoreTestCase(StoreTestCase):
    """A store whose feed is eaten: feeding records of a tank of Bergen, of kilos the day it says."""

    def setUp(self):
        super().setUp()
        self.unit = Tank.objects.create(name='Tank 1', code='T-01', kind='tank', production_department=self.hall,
                                        water_type='freshwater', status='preparing', shape='rectangular',
                                        material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)

    def feed_fish(self, kilos, days_ago, feed=None):
        with withdrawal_gate.opened('a test: the store reads the feeding records, not the fish'):
            return FeedingRecord.objects.create(unit=self.unit, date=self.day(days_ago), feed=feed or self.feed,
                                                amount_kg=D(kilos))

    def void_feeding(self, record):
        with withdrawal_gate.opened('a test: the store reads the feeding records, not the fish'):
            FeedingRecord.objects.filter(pk=record.pk).update(is_deleted=True, void_reason='The wrong feed')

    def looks(self, **query):
        """The Storage page in both looks."""
        for look in ('classic', 'next'):
            with self.subTest(look=look), override_settings(
                    ISLANDS_MANIFEST=str(Path(settings.BASE_DIR) / 'core' / 'testdata' / 'islands-prodrest-manifest.json')):
                yield self.client.get(reverse('inventory:storage'), {**query, 'ui': look})


class DeletedLocationTests(FedStoreTestCase):
    """INV-3: a deleted location that holds stock again by the book stopped every later write of its feed, at every site."""

    def setUp(self):
        super().setUp()
        self.receive('100', number='S1', location=self.silo, expiry_in=20)      # expires first: the feeding draws it
        self.receive('500', number='W1')
        self.feed_fish('60', 5)
        self.last = self.feed_fish('40', 4)

    def strand(self):
        """The silo, emptied by the feeding, deleted; then a feeding voided: 40 kg are in it again by the book."""
        self.silo.soft_delete(self.user)
        self.void_feeding(self.last)
        self.assertEqual(self.on_hand(self.silo, 'S1'), 40)

    def test_stock_come_back_by_itself_stops_no_later_write_of_its_feed(self):
        self.strand()
        lot = self.lot('W1')
        self.receive('5', number='W2', days_ago=0)
        self.receive('5', number='T1', days_ago=0, location=self.far)
        services.issue(self.user, location=self.store, lot=lot, day=self.today, quantity=D(5), reason='samples')
        operation = services.count(self.user, location=self.store, day=self.today,
                                   lines=[(lot, D(490)), (self.lot('W2'), D(5))])
        services.void(self.user, operation, 'The wrong day')
        self.assertEqual(integrity.problems(), ['Location SI-1 is deleted but holds stock.'])       # said, not hidden

    def test_a_delivery_dated_before_the_feedings_is_taken(self):
        self.silo.soft_delete(self.user)
        self.receive('100', number='W0', days_ago=6, expiry_in=10)      # expires sooner: it was what the fish were fed
        self.assertEqual(self.on_hand(self.silo, 'S1'), 100)

    def test_a_void_that_gives_the_deleted_location_its_stock_back_is_refused(self):
        moved = services.transfer(self.user, source=self.store, lot=self.lot('W1'), destination=self.far, day=self.day(2),
                                  quantity=D(500))
        self.store.soft_delete(self.user)
        said = self.refused(services.void, self.user, moved, 'Typed twice')
        self.assertEqual(said, {'__all__': ['WH-1 is deleted and would hold stock again: restore it first.']})
        self.assertStoreAddsUp()

    def test_a_void_that_leaves_the_deleted_location_empty_is_taken(self):
        counted = services.count(self.user, location=self.silo, day=self.day(1), lines=[])       # empty, as the book says
        self.silo.soft_delete(self.user)
        services.void(self.user, counted, 'Not needed')
        self.assertEqual(self.on_hand(self.silo, 'S1'), 0)
        self.assertStoreAddsUp()

    def test_the_overview_says_so_and_the_stock_tab_offers_nothing_there(self):
        self.strand()
        [row] = read.overview().stranded
        self.assertEqual((row.location, row.lot, row.quantity), (self.silo, self.lot('S1'), 40))
        for page in self.looks():
            self.assertContains(page, 'By the book SI-1 (Bergen) holds 40 kg of Grower 4 (GR-4), lot S1, and SI-1 is deleted.')
        for page in self.looks(tab='stock'):
            offered = {row['bucket'].location.code: len(row['actions']) for row in page.context['rows']}
            self.assertEqual(offered, {'SI-1': 0, 'WH-1': 4})
            self.assertContains(page, 'Deleted', count=1)

    def test_nothing_is_said_of_a_deleted_location_that_is_empty(self):
        self.silo.soft_delete(self.user)
        self.assertEqual(read.overview().stranded, [])
