"""What the Storage overview and the Stock tab say of a store that ran empty, is new or was deleted: the correctness audit
of 2026-12-26 (INV-2, INV-3, INV-V4)."""
from datetime import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from farm import withdrawal_gate
from farm.models import Feed, FeedingRecord, Tank
from farm.tests.helpers import correction_window

from .. import integrity, read, services
from ..models import InventoryItem, InventoryOperation, ReorderLevel, StorageLocation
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

    def company(self):
        """The rows of the company overview's feed block."""
        from config.company import _feed
        from config.company_props import _feed as props
        return props(_feed(self.user))['rows']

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
        counted = services.count(self.user, location=self.silo, day=self.day(1), at=time(9, 0), lines=[])   # empty, as booked
        self.silo.soft_delete(self.user)
        services.void(self.user, counted, 'Not needed')
        self.assertEqual(self.on_hand(self.silo, 'S1'), 0)
        self.assertStoreAddsUp()

    def test_the_overview_says_so_and_the_stock_tab_offers_nothing_there(self):
        self.strand()
        [row] = read.overview().stranded
        self.assertEqual((row.location, row.lot, row.quantity), (self.silo, self.lot('S1'), 40))
        for page in self.looks():
            self.assertContains(page, 'By the book, a deleted location still holds stock.')
            self.assertContains(page, 'SI-1 (Bergen): 40 kg of Grower 4 (GR-4), lot S1')
        for page in self.looks(tab='stock'):
            offered = {row['bucket'].location.code: len(row['actions']) for row in page.context['rows']}
            self.assertEqual(offered, {'SI-1': 0, 'WH-1': 4})
            self.assertContains(page, 'Deleted', count=1)

    def test_nothing_is_said_of_a_deleted_location_that_is_empty(self):
        self.silo.soft_delete(self.user)
        self.assertEqual(read.overview().stranded, [])


class EmptiedByFeedingTests(FedStoreTestCase):
    """A silo feeding emptied and nobody counted since keeps the store's pages reading all the feeding since its last count
    (`Folded.emptied`): the overview says so, and a count at 0 ends it."""

    def setUp(self):
        super().setUp()
        with correction_window(60):
            self.receive(100, days_ago=30, location=self.silo)
            self.receive(900, days_ago=30, number='L2', expiry_in=90)
            for ago in range(28, 8, -1):
                self.feed_fish(10, ago)
            services.count(self.user, location=self.store, day=self.day(10), lines=[(self.lot('L2'), D(810))], at=time(7, 0))
        self.enterContext(correction_window(5))
        self.item = InventoryItem.objects.get(feed=self.feed)

    def test_it_is_said_until_it_is_counted(self):
        self.assertEqual(self.on_hand(self.silo), 0)
        self.assertEqual(read.overview().emptied, [(self.silo, self.item, self.day(19))])
        for page in self.looks():
            self.assertContains(page, f'SI-1 (Bergen): no {self.item} since')
            self.assertContains(page, f'{reverse("inventory:count")}?location={self.silo.pk}')
        services.count(self.user, location=self.silo, day=self.day(1), lines=[(self.lot(), D(0))], at=time(7, 0))
        self.assertEqual(read.overview().emptied, [])

    def test_not_where_another_silo_was_not_counted_either(self):
        """The site is read from its first line whatever is done with the empty one: a farm that counts a silo at a time."""
        other = StorageLocation.objects.create(site=self.bergen, name='Silo 2', code='SI-2', kind='silo')
        with correction_window(60):
            self.receive(50, days_ago=30, number='L3', expiry_in=400, location=other)
        self.assertEqual((self.on_hand(self.silo), read.overview().emptied), (0, []))

    def test_a_deleted_one_is_restored_first(self):
        self.silo.soft_delete(self.user)
        for page in self.looks():
            self.assertContains(page, 'ask the platform admin to restore it, count it at 0')
            self.assertNotContains(page, f'{reverse("inventory:count")}?location={self.silo.pk}')

    def test_one_emptied_since_the_last_count_is_an_ordinary_day(self):
        with correction_window(60):
            services.count(self.user, location=self.silo, day=self.day(25), lines=[(self.lot(), D(70))], at=time(7, 0))
            services.count(self.user, location=self.store, day=self.day(24), lines=[(self.lot('L2'), D(900))], at=time(7, 0))
            services.void(self.user, InventoryOperation.objects.get(kind='count', date=self.day(10)), 'typed twice')
        self.assertEqual((self.on_hand(self.silo), read.overview().emptied), (0, []))


class RanOutTests(FedStoreTestCase):
    """INV-2: 10 kg left warned, 0 kg took the row and the warning away."""

    def rows(self):
        return {(row.site.code, row.item.feed.code if row.item.feed_id else str(row.item)): row.on_hand
                for row in read.overview().site_items}

    def level(self, level, location=None, feed=None):
        item = services.item_for(feed or self.feed, self.user)
        return ReorderLevel.objects.create(location=location or self.store, item=item, level=D(level))

    def test_an_item_with_a_reorder_level_keeps_its_row_and_its_warning_at_nothing(self):
        self.receive('10', days_ago=5)
        self.level('600')
        services.write_off(self.user, location=self.store, lot=self.lot(), day=self.today, quantity=D(10), reason='damaged')
        self.assertEqual(self.rows(), {('BG', 'GR-4'): 0})
        [row] = self.company()
        self.assertEqual((row['onHand'], row['status'], row['note']),
                         ('0.00 kg', 'warning', 'WH-1, below the reorder level of 600 kg'))
        for page in self.looks():
            self.assertContains(page, 'below the reorder level of 600 kg')

    def test_a_level_of_a_feed_never_held_there_has_its_row(self):
        starter = Feed.objects.create(name='Starter 2', code='ST-2', feed_type='starter', pellet_size_mm=D(2))
        self.level('50', location=self.far, feed=starter)
        self.assertEqual(self.rows(), {('TR', 'ST-2'): 0})

    def test_every_low_location_of_a_site_is_named(self):
        self.receive('10', days_ago=5)
        self.level('600')
        self.level('300', location=self.silo)
        [row] = self.company()
        self.assertCountEqual(row['note'].split(' · '), ['WH-1, below the reorder level of 600 kg',
                                                         'SI-1, below the reorder level of 300 kg'])

    def test_a_feed_eaten_up_this_week_keeps_its_row_with_no_day_of_cover(self):
        self.receive('70', days_ago=20)
        self.feed_fish('10', 9)
        self.feed_fish('60', 2)
        [row] = read.overview().site_items
        self.assertEqual((row.on_hand, row.fed_week, row.cover_days), (0, 60, 0))

    def test_what_is_neither_needed_nor_fed_there_any_more_has_no_row(self):
        self.receive('70', days_ago=20)
        self.feed_fish('70', 9)
        self.assertEqual(self.rows(), {})


class DaysOfCoverTests(FedStoreTestCase):
    """INV-V4: the week's kilos were divided by 7 however new the feed: 700 kg of a feed started today at 100 kg a day read
    49 days. They are divided by the days since its first feeding at the site, 1 to 7, and the page says over how many."""

    def cover(self, *days_ago, feed=None):
        for ago in days_ago:
            self.feed_fish('100', ago, feed)
        [row] = [row for row in read.overview().site_items if row.fed_week]
        return row.cover_days, row.fed_days

    def test_a_feed_first_fed_today_is_counted_over_one_day(self):
        self.receive('800')
        self.assertEqual(self.cover(0), (7, 1))
        for page in self.looks():
            self.assertContains(page, 'over 1 day, since it was first fed')
        self.assertEqual(self.company()[0]['note'], 'over 1 day, since it was first fed')

    def test_since_yesterday_over_two_days_a_day_without_feeding_between_counted(self):
        self.receive('900')
        self.assertEqual(self.cover(0, 1), (7, 2))
        self.assertEqual(self.cover(3), (600 / (D(300) / 4), 4))

    def test_the_seventh_day_and_an_older_feed_are_counted_over_the_week_and_nothing_is_added(self):
        self.receive('1300')
        self.assertEqual(self.cover(*range(6)), (7, 6))
        self.assertEqual(self.cover(6), (6, 7))
        self.assertEqual(self.cover(8), (5, 7))
        for page in self.looks():
            self.assertNotContains(page, 'since it was first fed')

    def test_a_feeding_beyond_the_book_is_a_first_feeding_too(self):
        self.receive('100', days_ago=1)
        self.feed_fish('100', 20)               # before any delivery: uncovered, but fed
        self.assertEqual(self.cover(0), (0, 7))


class CountsTabTests(FedStoreTestCase):
    """INV-4: the Counts tab folded the whole store once for every count it lists."""

    def test_a_page_of_counts_folds_the_store_once_and_reads_as_each_count_alone(self):
        self.receive('1000')
        self.receive('300', number='S1', location=self.silo)
        for days_ago, kilos in ((6, 900), (4, 850), (2, 700)):
            self.feed_fish('30', days_ago + 1)
            services.count(self.user, location=self.store, day=self.day(days_ago), at=time(18, 0),
                           lines=[(self.lot(), D(kilos))])
        voided = services.count(self.user, location=self.silo, day=self.day(1), at=time(9, 0), lines=[(self.lot('S1'), D(290))])
        services.void(self.user, voided, 'Typed twice')
        alone = {operation.pk: read.count_variances(operation)
                 for operation in InventoryOperation.all_objects.filter(kind='count')}
        self.assertEqual((alone[voided.pk], len(alone)), ([], 4))
        with mock.patch.object(read, 'folds_since', wraps=read.folds_since) as folded:
            page = self.client.get(reverse('inventory:storage'), {'tab': 'counts'})
        self.assertEqual(folded.call_count, 1)
        self.assertEqual({row['operation'].pk: row['variances'] for row in page.context['counts']},
                         {pk: rows for pk, rows in alone.items() if pk in {row['operation'].pk for row in page.context['counts']}})
        self.assertEqual(sum(bool(row['variances']) for row in page.context['counts']), 3)


class MovementFilterTests(FedStoreTestCase):
    """INV-5: every filter of the Movements tab holds for what it lists, and one a feeding cannot answer is said."""

    def listed(self, **query):
        page = self.client.get(reverse('inventory:storage'), {'tab': 'movements', **query})
        return [row['operation'] for row in page.context['operations']]

    def test_site_location_and_item_are_asked_of_one_line(self):
        other = Feed.objects.create(name='Starter 2', code='ST-2', feed_type='starter', pellet_size_mm=D(2))
        both = services.receive(self.user, supplier=self.mill, day=self.day(3), lines=[
            (self.feed, 'L1', None, self.store, D(100), None, ''), (other, 'O1', None, self.far, D(50), None, '')])
        found = services.count(self.user, location=self.silo, day=self.day(2), at=time(9, 0), lines=[])
        feed, starter = (str(InventoryItem.objects.get(feed=kind).pk) for kind in (self.feed, other))
        store, far, silo = str(self.store.pk), str(self.far.pk), str(self.silo.pk)
        self.assertEqual(self.listed(item=feed, location=store), [both])
        self.assertEqual(self.listed(item=feed, location=far), [])
        self.assertEqual(self.listed(item=starter, site=str(self.bergen.pk)), [])
        self.assertEqual(self.listed(item=starter, site=str(self.tromso.pk)), [both])
        self.receive('5', number='L2', location=self.silo, days_ago=1)   # the silo is offered as a filter once it has a line
        self.assertIn(found, self.listed(location=silo))             # a count that found nothing, by its location
        self.assertNotIn(found, self.listed(location=silo, item=feed))

    def test_feeding_is_listed_for_a_locations_site_and_what_it_cannot_answer_is_said(self):
        self.receive('100')
        self.receive('100', location=self.far)
        self.feed_fish('7', 2)                                       # at Bergen
        kind, store, far = {'kind': 'feeding', 'tab': 'movements'}, str(self.store.pk), str(self.far.pk)
        for page in self.looks(**kind, location=store):
            self.assertEqual([row['kilos'] for row in page.context['feeding_rows']], [7])
            self.assertContains(page, 'this is what was fed at Bergen, the site of WH-1.')
        for page in self.looks(**kind, location=far):
            self.assertEqual(page.context['feeding_rows'], [])       # was Bergen's 7 kg
        for page in self.looks(**kind, location=store, site=str(self.tromso.pk)):
            self.assertEqual((page.context['feeding_rows'], page.context['feeding_notes']), ([], []))
        for page in self.looks(**kind, supplier=str(self.mill.pk)):
            self.assertEqual(page.context['feeding_rows'], [])
            self.assertContains(page, 'A feeding names no supplier, so none is listed.')
        for page in self.looks(**kind, voided='1'):
            self.assertContains(page, 'Voided feedings are not listed here')


class ValueTests(FedStoreTestCase):
    """5-G5: a lot delivered in two currencies was valued whole in the latest one's."""

    def test_a_lot_bought_in_two_currencies_has_a_value_in_each(self):
        self.receive('100', days_ago=9, cost='10', currency='NOK')
        self.receive('100', days_ago=8, cost='1', currency='EUR')
        services.write_off(self.user, location=self.store, lot=self.lot(), day=self.day(2), quantity=D(50), reason='damaged')
        self.receive('40', number='FREE')                                    # delivered without a cost: no value
        self.assertEqual({row.lot.number: row.value for row in read.buckets()},
                         {'L1': {'EUR': D(75), 'NOK': D(750)}, 'FREE': None})
        self.assertEqual(read.overview().values, {self.bergen: {'EUR': D(75), 'NOK': D(750)}})
        for page in self.looks(tab='stock'):
            self.assertContains(page, '75.00 EUR · 750.00 NOK')

    def test_one_currency_reads_as_before(self):
        self.receive('1500', days_ago=9, cost='18.40', currency='NOK')
        self.receive('500', days_ago=8, cost='19.00', currency='NOK')
        self.assertEqual([row.value for row in read.buckets()], [{'NOK': D(37100)}])
