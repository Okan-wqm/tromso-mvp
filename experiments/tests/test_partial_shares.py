"""A share of a part never shows more of the data part than someone with no share sees (REVIEW-6 §4, F6-7, main's
side). A share of X's water or of its systems shows X's tanks (the systems part), never their fish: the stock is the
data part. The fish stocked into X's third tank BEFORE its cell began were folded with every line of their batch, the
in-cell death included, so the holder of the water or the systems read the tank's count as the system keeps it, while
an outsider reads nothing of it. Production units is the page; `stock_of` is the read the stock pages share.

Such a tank is never "Empty — ready to stock" either (sealing-hotfix REVIEW-1 M-2, the coordinator's call): it says it
is in confidential work and its fish data is not shared, with no count; it stays on the monitoring wall and in the
attention ladder as the team's sealed tank does, without its fish; and the stock services refuse the holder any write
into it. The holder already knows the tank is in the work, so the sentence tells them nothing new."""
import json
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.models import FeedingRecord, StockMovement, StockOperation, Tank
from farm.stock import read as stock_read, services as stock_services
from farm.tests.helpers import may_record, stock_fish
from farm.tests.test_stock import make_unit
from farm.water import read as water_read

from ..models import ExperimentShare
from . import world
from .test_confidential import in_look

# The batch stocked into X's third tank before the cell: its code and name never reach the holders of a part
# without the data.
EARLY = 'BQZ'
# What a tank whose data the person may not read says, and what it never says.
SEALED = 'In confidential work — fish data not shared'
READY = 'Empty — ready to stock'


def says(text, sentence):
    """Whether a page says `sentence`: in its markup, or in the props the new look draws from (JSON, which writes a
    character outside ASCII escaped)."""
    return sentence in text or json.dumps(sentence)[1:-1] in text


def page(test, user, route='farm:production_units', look='', **query):
    client = in_look(Client(), look)
    client.force_login(user)
    response = client.get(reverse(route), query)
    test.assertEqual(response.status_code, 200)
    return response


class PartialShareCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.tank = cls.sealed_tanks[2]
        cls.early = stock_fish(cls.boss, cls.tank, 300, '45', days_ago=world.BEGAN + 2, species=cls.salmon,
                               name=f'{EARLY} early batch')
        stock_services.record_mortality(cls.boss, unit=cls.tank, batch=cls.early, day=cls.today - timedelta(days=1),
                                        count=7, cause='unknown')
        everything = world.area_perms(exclude_apps=('reports',))
        cls.holders = []
        for part in ('water', 'systems'):
            holder = world.person(f'{part}holder', *everything)
            ExperimentShare.objects.create(experiment=cls.experiment, user=holder, part=part, reason='Audit',
                                           valid_until=timezone.now() + timedelta(days=5))
            cls.holders.append(holder)
        # Who reads the fish (sealing-hotfix REVIEW-1 M-4): a holder of Oversee, a grantee of the data and one of the
        # results; the team (the lead) and the platform admin (`boss`, X not private) besides.
        cls.keeper = world.person('keeper', *everything, 'experiments.oversee_experiment')
        cls.readers = [cls.keeper]
        for part in ('data', 'results'):
            grantee = world.person(f'{part}grantee', *everything)
            ExperimentShare.objects.create(experiment=cls.experiment, user=grantee, part=part, reason='Analysis',
                                           valid_until=timezone.now() + timedelta(days=5))
            cls.readers.append(grantee)
        # A holder of the water who may record and void stock (M-2: the services refuse them X's tank).
        cls.recorder = world.person('recorder', *everything)
        may_record(cls.recorder, 'view_stockoperation', 'add_stockoperation', 'delete_stockoperation',
                   'add_feedingrecord')
        ExperimentShare.objects.create(experiment=cls.experiment, user=cls.recorder, part='water', reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))

    def figures(self, user):
        """{unit id: (fish, biomass, deaths, batches)} of the units with fish, as `stock_of` reads them for `user`."""
        with sealing.as_viewer(user):
            stock = stock_read.stock_of(list(Tank.objects.all()))
        return {pk: (item.count, item.biomass_kg, item.deaths, sorted(share.batch.code for share in item.shares))
                for pk, item in stock.items()}


class StockReadTests(PartialShareCase):
    def test_the_holder_of_the_water_or_the_systems_reads_the_stock_an_outsider_reads(self):
        outsider = self.figures(self.staff)
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                with sealing.as_viewer(holder):
                    self.assertTrue(Tank.objects.filter(pk=self.tank.pk).exists())       # they see the tank
                self.assertEqual(self.figures(holder), outsider)

    def test_whoever_reads_the_data_reads_the_fish_as_the_system_keeps_them(self):
        """The team, a holder of Oversee, a grantee of the data or of the results, and the platform admin (X is not
        private) keep the tank's fish through `data_shown` (REVIEW-1 M-4), as the system counts them."""
        with sealing.system('a test: the stock as stored'):
            system = stock_read.stock_of(list(Tank.objects.all()))
        self.assertEqual((system[self.tank.pk].count, system[self.tank.pk].deaths), (293, 7))
        for reader in (self.lead, *self.readers, self.boss):
            with self.subTest(reader=reader.username):
                found = self.figures(reader)
                self.assertIn(self.tank.pk, found)
                self.assertEqual(found[self.tank.pk][0::2], (293, 7))


class ProductionUnitsTests(PartialShareCase):
    def page(self, user, look=''):
        client = in_look(Client(), look)
        client.force_login(user)
        response = client.get(reverse('farm:production_units'))
        self.assertEqual(response.status_code, 200)
        return response

    def stock_shown(self, response):
        """What the page shows of the stock: its stocked units, its biomass, and each row's fish."""
        context = response.context
        return (context['stocked'], context['biomass'],
                {row['unit'].pk: (row['stock'].count, row['stock'].biomass_kg,
                                  sorted(share.batch.code for share in row['stock'].shares))
                 for row in context['rows'] if row['stock'] is not None})

    def test_the_page_shows_a_holder_the_stock_an_outsider_sees(self):
        outsider = self.stock_shown(self.page(self.staff))
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                response = self.page(holder)
                self.assertIn(self.tank.pk, {row['unit'].pk for row in response.context['rows']})
                self.assertEqual(self.stock_shown(response), outsider)

    def test_the_early_batch_is_never_named_to_a_holder(self):
        for holder in self.holders:
            for look in ('', 'next'):
                with self.subTest(holder=holder.username, look=look):
                    text = world.page_text(self.page(holder, look))
                    self.assertIn(self.tank.code, text)
                    self.assertNotIn(EARLY, text)
                    self.assertNotIn(self.early.code, text)

    def test_the_drawer_shows_a_holder_no_fish_and_only_what_an_outsider_reads(self):
        """The tank's drawer, where a unit's fish, deaths and history are detailed: no fish, and of its history only the
        operations an outsider reads too (the stocking before the cell names the batch to everyone; the death in the
        cell is not there)."""
        from farm.models import StockOperation
        with sealing.as_viewer(self.staff):
            open_to_all = set(StockOperation.all_objects.values_list('pk', flat=True))
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                client = Client()
                client.force_login(holder)
                response = client.get(reverse('farm:production_units'), {'unit': str(self.tank.pk)})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['drawer'], self.tank)
                self.assertIsNone(response.context['drawer_stock'])
                self.assertEqual(response.context['batch_rows'], [])
                shown = {item['operation'].pk for item in response.context['history']}
                self.assertTrue(shown)
                self.assertLessEqual(shown, open_to_all)

    def test_whoever_reads_the_data_sees_the_fish_on_the_page(self):
        """REVIEW-1 M-4, on the page: the team, Oversee, the data's and the results' grantees and the platform admin."""
        for reader in (self.lead, *self.readers, self.boss):
            with self.subTest(reader=reader.username):
                rows = {row['unit'].pk: row for row in self.page(reader).context['rows']}
                self.assertEqual((rows[self.tank.pk]['stock'].count, rows[self.tank.pk]['stock'].deaths), (293, 7))


class SealedStateTests(PartialShareCase):
    """REVIEW-1 M-2: a tank whose data the holder may not read says so, never "empty"."""

    def row(self, response):
        return next(row for row in response.context['rows'] if row['unit'].pk == self.tank.pk)

    def test_production_units_says_the_tank_is_in_confidential_work(self):
        for holder in (*self.holders, self.recorder):
            for look in ('', 'next'):
                with self.subTest(holder=holder.username, look=look):
                    response = page(self, holder, look=look)
                    row = self.row(response)
                    self.assertIsNone(row['stock'])
                    self.assertTrue(row.get('sealed'))
                    self.assertFalse(row['takes_fish'])
                    text = world.page_text(response)
                    self.assertTrue(says(text, SEALED))
                    self.assertFalse(says(text, READY))

    def test_the_occupancy_filters_never_count_it_empty(self):
        for holder in self.holders:
            with self.subTest(holder=holder.username):
                empty = {row['unit'].pk for row in page(self, holder, occupancy='empty').context['rows']}
                stocked = {row['unit'].pk for row in page(self, holder, occupancy='stocked').context['rows']}
                self.assertNotIn(self.tank.pk, empty)
                self.assertIn(self.tank.pk, stocked)

    def test_its_drawer_offers_no_stock_dialog(self):
        response = page(self, self.recorder, unit=str(self.tank.pk))
        context = response.context
        self.assertEqual((context['drawer'], context['drawer_stock']), (self.tank, None))
        self.assertEqual(context['actions'], [])
        self.assertEqual((context['stock_url'], context['takes_fish']), ('', False))
        self.assertTrue(says(world.page_text(response), SEALED))

    def test_the_monitoring_wall_keeps_it_without_its_fish(self):
        for holder in self.holders:
            for look in ('', 'next'):
                with self.subTest(holder=holder.username, look=look):
                    response = page(self, holder, 'monitoring:monitor', look=look, full='1')
                    cards = {row['card'].unit.pk: row['card'] for row in response.context['rows']}
                    self.assertIn(self.tank.pk, cards)
                    self.assertIsNone(cards[self.tank.pk].stock)
                    self.assertTrue(getattr(cards[self.tank.pk], 'sealed', False))
                    self.assertTrue(says(world.page_text(response), SEALED))

    def test_the_attention_ladder_keeps_its_water(self):
        from alarms import read as alarms_read
        for holder in self.holders:
            with self.subTest(holder=holder.username), sealing.as_viewer(holder):
                _alarms, rungs = alarms_read.snapshot(timezone.now())
                self.assertIn(self.tank.pk, {unit for unit, _site, _rung, _watered in rungs})


class SealedWriteTests(PartialShareCase):
    """REVIEW-1 M-2: the stock and feeding services refuse a write into a unit whose data the writer may not read, in
    one guard of the service layer, whatever a form offers: a line dated inside the cell or before it, into the tank or
    out of it, and a void of its operation."""

    def written(self):
        with sealing.system('a test: the rows as stored'):
            return (StockMovement.objects.count(), StockOperation.all_objects.filter(is_deleted=True).count(),
                    FeedingRecord.all_objects.count())

    def test_every_write_into_the_tank_is_refused(self):
        before_cell = self.today - timedelta(days=world.BEGAN + 1)
        stocking = self.early.movements.get(count_delta=300).operation
        writes = {
            'mortality in the cell': lambda: stock_services.record_mortality(
                self.recorder, unit=self.tank, batch=self.early, day=self.today - timedelta(days=1), count=1,
                cause='unknown'),
            'mortality before the cell': lambda: stock_services.record_mortality(
                self.recorder, unit=self.tank, batch=self.early, day=before_cell, count=1, cause='unknown'),
            'stocking': lambda: stock_services.record_input(
                self.recorder, species=self.salmon, input_stage='fry', origin='own_hatchery', day=self.today,
                lines=[(self.tank, 10, Decimal('40'))]),
            'transfer out': lambda: stock_services.record_transfer(
                self.recorder, source=self.tank, batch=self.early, day=self.today, legs=[(self.open_tank, 10)],
                reason='density'),
            'void': lambda: stock_services.void(self.recorder, stocking, 'a test'),
            'feeding': lambda: self.feed_it(self.recorder),
        }
        before = self.written()
        for name, write in writes.items():
            with self.subTest(write=name):
                with self.assertRaisesMessage(ValidationError, 'confidential work'):
                    write()
                self.assertEqual(self.written(), before)

    def feed_it(self, user):
        from farm.feeding.services import record_feeding
        return record_feeding(user, unit=self.tank, day=self.today, feed=self.feed, amount_kg=Decimal('0.1'), ack=True)

    def test_a_feeding_entered_again_in_place_of_a_record_of_the_tank_is_refused(self):
        # R4-M1 of REVIEW-4: 1e58c0e2's guard. A feeding of the tank dated before the cell is open to everyone; the holder
        # of the water may not enter it again from another tank (the voided record is written too: it is replaced)
        from farm.feeding import services as feeding
        may_record(self.lead, 'add_feedingrecord', 'delete_feedingrecord')
        before_cell = self.today - timedelta(days=world.BEGAN + 1)
        fed = feeding.record_feeding(self.lead, unit=self.tank, day=before_cell, feed=self.feed,
                                     amount_kg=Decimal('0.1'), ack=True)
        feeding.void_feeding(self.lead, fed, 'Typed on the wrong tank')
        before = self.written()
        with self.assertRaisesMessage(ValidationError, 'confidential work'):
            feeding.record_feeding(self.recorder, unit=self.open_tank, day=self.today, feed=self.feed,
                                   amount_kg=Decimal('0.1'), ack=True, replaces=fed)
        self.assertEqual(self.written(), before)

    def test_whoever_reads_its_data_still_writes(self):
        may_record(self.lead, 'add_stockoperation', 'add_feedingrecord')
        stock_services.record_mortality(self.lead, unit=self.tank, batch=self.early, day=self.today, count=1,
                                        cause='unknown')
        self.feed_it(self.lead)
        with sealing.system('a test: the stock as stored'):
            self.assertEqual(stock_read.stock_of([self.tank])[self.tank.pk].count, 292)


class WaterWithoutTheFishTests(PartialShareCase):
    """The water page of a tank whose water is shared and whose fish are not: it said "No fish in the unit" of a tank with
    fish in it. Nothing is judged for that person (no limit, no missing oxygen), so the page says why."""
    WITHHELD = 'The fish here are in confidential work that is not shared with you: nothing is judged for them.'
    NO_FISH = 'No fish in the unit: nothing to judge the water against.'

    def waters(self, user):
        with world.as_person(user):
            return water_read.unit_water(list(Tank.objects.filter(pk__in=[tank.pk for tank in self.sealed_tanks])))

    def test_a_grantee_of_the_water_is_told_that_the_fish_are_not_shared(self):
        water = self.waters(self.holders[0])
        self.assertEqual(len(water), 3)
        # The third tank's fish were stocked before the trial, in the open: they are theirs to read, so its water is judged.
        self.assertEqual({pk: str(each.why_no_limit) for pk, each in water.items()},
                         {self.sealed_tanks[0].pk: self.WITHHELD, self.sealed_tanks[1].pk: self.WITHHELD, self.tank.pk: ''})
        for look in ('', 'next'):
            with self.subTest(look=look):
                text = page(self, self.holders[0], 'farm:water', look).content.decode()
                self.assertTrue(says(text, self.WITHHELD))
                self.assertFalse(says(text, self.NO_FISH))

    def test_whoever_reads_the_fish_reads_the_judgement(self):
        for user in (self.keeper, self.lead):
            water = self.waters(user)
            self.assertFalse(any(each.fish_withheld for each in water.values()))
            self.assertTrue(water[self.tank.pk].silent_oxygen)
            self.assertFalse(says(page(self, user, 'farm:water').content.decode(), self.WITHHELD))

    def test_an_empty_tank_is_still_empty(self):
        empty = make_unit('T-09', self.hall)
        with world.as_person(self.holders[0]):
            self.assertFalse(water_read.unit_water([empty])[empty.pk].fish_withheld)
