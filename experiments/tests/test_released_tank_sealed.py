"""A tank a confidential trial has left with its fish still in it, for a person outside the trial (EXP-17, EXP-V1): every line
of the fish is dated inside the trial's days, so none is theirs to read. The tank read as empty and ready to stock (the next
fish were put on top), and its status, size and site could be changed under the live fish. Now it says what a tank inside the
trial says to a holder of its water, "In confidential work — fish data not shared", takes no record from them, and opens
with the first line recorded in the open."""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation

from core import sealing
from farm.models import Batch, ProductionDepartment, Site, StockMovement, Tank
from farm.stock import read as stock_read, services as stock

from .. import services
from . import world
from .test_batch_survival_sealed import build_past_cell

WITHHELD = 'fish data not shared'


class ReleasedTankTests(TestCase):
    """X's second tank (377 fish of a batch only X ever held) and its third (95 fish of the open batch) left it yesterday."""

    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        every = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.worker = world.person('worker', *every)
        cls.watch = world.person('watch', *every, 'experiments.oversee_experiment')
        cls.whole, cls.shared = cls.sealed_tanks[1], cls.tank
        with world.as_person(cls.lead):
            services.release_unit(cls.lead, cls.placements[1], cls.today - timedelta(days=1), 'Done', cls.experiment.version)
        cls.fish = cls.counted(cls.whole)
        assert cls.fish == 377, cls.fish

    @staticmethod
    def counted(tank):
        with sealing.system('the test counts the fish as stored'):
            return sum(StockMovement.objects.filter(unit=tank, operation__is_deleted=False)
                       .values_list('count_delta', flat=True))

    def as_(self, user):
        client = Client()
        client.force_login(user)
        return client

    def stock_on_top(self, client):
        return client.post(reverse('farm:stock_input'), {
            'token': str(uuid.uuid4()), 'species': str(self.salmon.pk), 'input_stage': 'fry', 'origin': 'own_hatchery',
            'input_date': self.today.isoformat(), 'count': '10', 'avg_weight_g': '40', 'supplier': '', 'name': '',
            'medicine_before': 'none',
            'units-TOTAL_FORMS': '1', 'units-INITIAL_FORMS': '0', 'units-MIN_NUM_FORMS': '0', 'units-MAX_NUM_FORMS': '50',
            'units-0-unit': str(self.whole.pk), 'units-0-count': '10'})

    def test_the_page_never_says_empty(self):
        client = self.as_(self.worker)
        for look in ('classic', 'next'):
            for query in ({}, {'unit': str(self.whole.pk)}):
                with self.subTest(look=look, **query), translation.override('en'):
                    page = client.get(reverse('farm:production_units'), {**query, 'ui': look})
                    self.assertContains(page, 'XQZ-2')
                    self.assertContains(page, WITHHELD)
                    self.assertNotContains(page, 'Empty — ready to stock')
                    self.assertNotContains(page, self.second_batch.code)

    def test_nothing_is_stocked_on_top(self):
        response = self.stock_on_top(self.as_(self.worker))
        self.assertContains(response, 'confidential work whose fish data is not shared with you', status_code=422)
        self.assertEqual(self.counted(self.whole), self.fish)

    def test_a_dialog_opened_by_its_address_says_why_and_not_that_no_fish_are_there(self):
        client = self.as_(self.worker)
        for name in ('stock_mortality', 'stock_weighing', 'stock_transfer', 'feeding_record'):
            with self.subTest(name=name), translation.override('en'):
                page = client.get(reverse(f'farm:{name}', args=[self.whole.pk]))
                self.assertContains(page, WITHHELD)
                self.assertNotContains(page, 'No fish are in')
                self.assertNotContains(page, 'no fish now')

    def test_who_reads_the_fish_reads_them_and_the_first_open_line_opens_the_tank_to_everyone(self):
        with world.as_person(self.watch):
            self.assertEqual(stock_read.stock_of([self.whole])[self.whole.pk].count, self.fish)
            self.assertFalse(stock_read.withheld([self.whole]))
        with world.as_person(self.worker):
            self.assertEqual((stock_read.stock_of([self.whole]), stock_read.withheld([self.whole])),
                             ({}, frozenset([self.whole.pk])))
        stock.record_weighing(self.boss, unit=self.whole, batch=self.second_batch, day=self.today, avg_weight_g=Decimal(60))
        with world.as_person(self.worker):
            self.assertEqual(stock_read.stock_of([self.whole])[self.whole.pk].count, self.fish)
            self.assertFalse(stock_read.withheld([self.whole]))
        with translation.override('en'):
            dialog = self.as_(self.worker).get(reverse('farm:stock_mortality', args=[self.whole.pk]))
        self.assertContains(dialog, self.second_batch.code)

    def test_fish_of_a_batch_they_read_elsewhere_are_counted_whichever_tanks_are_asked(self):
        """README's "Not closed": 95 fish beside the open tank, none when the tank was asked alone."""
        with world.as_person(self.worker):
            for units in ([self.shared], [self.open_tank, self.shared]):
                with self.subTest(units=[unit.code for unit in units]):
                    self.assertEqual(stock_read.stock_of(units)[self.shared.pk].count, 95)
            self.assertEqual(stock_read.batches_ever_in([self.shared.pk, self.whole.pk]), {self.open_batch.pk})
            self.assertEqual(stock_read.batches_since([self.shared.pk, self.whole.pk], self.today), {self.open_batch.pk})
            self.assertEqual(stock_read.fish_of_batch(self.open_batch.pk)[self.shared.pk], 95)
            self.assertNotIn(self.second_batch.pk, stock_read.batches_in_stock())

    def edited(self, client, tank, **changes):
        url = reverse('farm:tank_edit', args=[tank.pk])
        form = client.get(url).context['form']
        with world.as_person(self.worker):
            data = world.sent(form, **changes)
        return client.post(url, data)

    def test_its_status_size_and_site_stay_while_the_fish_are_in_it(self):
        """EXP-V1: all three were "saved" by a person who saw no fish in it."""
        with sealing.system('the test gives the farm a second site'):
            far = ProductionDepartment.objects.create(site=Site.objects.create(name='Elsewhere', code='EW'), name='Far',
                                                      code='FAR')
        client = self.as_(self.worker)
        for tank in (self.whole, self.shared):
            before = Tank.all_objects.filter(pk=tank.pk).values('status', 'depth', 'production_department_id')
            stored = before.get()
            for changes in ({'status': 'fallow', 'status_reason': 'x'}, {'depth': '9.5', 'water_depth': ''},
                            {'production_department': str(far.pk), 'system': ''}):
                with self.subTest(tank=tank.code, **changes):
                    # the measures are shown and not asked while fish are in it, so what is sent of them is not read
                    self.assertEqual(self.edited(client, tank, **changes).status_code, 302 if 'depth' in changes else 200)
                    self.assertEqual(before.get(), stored)


class TrialEndedByItsDaysTests(TestCase):
    """The same when the trial's own last day was yesterday and nobody pressed anything."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        with mock.patch.object(world, 'DURATION', world.BEGAN - 1):
            world.build_sealed(cls, mixed=False)
        cls.worker = world.person('worker', *world.area_perms(actions=('view', 'add', 'change'), exclude_apps=('reports',)))

    def test_its_tanks_are_not_empty_and_the_one_without_fish_is(self):
        with world.as_person(self.worker):
            tanks = list(Tank.objects.filter(pk__in=[tank.pk for tank in self.sealed_tanks]))
            self.assertEqual(len(tanks), 3)
            self.assertEqual(stock_read.withheld(tanks), {self.sealed_tanks[0].pk, self.sealed_tanks[1].pk})
            self.assertEqual([tank.has_stock() for tank in sorted(tanks, key=lambda each: each.code)], [True, True, False])
            self.assertFalse(Batch.objects.filter(pk=self.sealed_batch.pk).exists())
