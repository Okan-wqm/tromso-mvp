"""A visible batch whose lineage reaches a tank hidden today (REVIEW-6 F6-3, sealing-hotfix REVIEW-1 H-1). Fish were
moved into X's third tank, or grown there, and fed there BEFORE X's cell began, so the moves and the feedings are
visible to everyone; the tank itself is in the cell today, so it is hidden from whoever may not read X. A protocol is
assigned to the whole batch. The person's projection walked the tank's feedings and asked the ration of the tank's
days, whose temperature read the tank among the units they may see: a KeyError, a 500 on Production plans for everyone
outside X. Leaving the tank's feedings out instead gave fish carried out of it a stale estimate with no growth, said
nowhere. The walk read as a person credits every feeding they may read, in every unit of the lineage, the tank hidden
today included (its row read for its clock and its site only), and names nothing of that tank."""
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from farm import withdrawal_gate
from farm.feeding import read as feeding_read
from farm.handling import check
from farm.models import FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate
from farm.stock import services as stock_services
from farm.stock.dates import local_today
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit

from . import world


class HiddenLineageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.tank = cls.sealed_tanks[2]
        moved_on = cls.today - timedelta(days=world.BEGAN + 2)
        stock_services.record_transfer(
            cls.boss, source=cls.open_tank, batch=cls.open_batch, day=moved_on, legs=[(cls.tank, 100)],
            reason='density', handling_ack=check.assess('transport', cls.open_tank, moved_on, cls.open_batch).fingerprint)
        with withdrawal_gate.opened('test fixture: a feeding written straight in the database'):
            FeedingRecord.objects.create(unit=cls.tank, date=moved_on + timedelta(days=1), feed=cls.feed,
                                         amount_kg=Decimal('0.5'), notes='before the cell')
        protocol = FeedingProtocol.objects.create(name='Grow-out', species=cls.salmon, expected_fcr=Decimal('1.00'),
                                                  status='active')
        band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                           meals_per_day=4)
        for column, sfr in (('4', '1.00'), ('20', '2.00')):
            ProtocolRate.objects.create(band=band, temperature_c=Decimal(column), sfr_pct=Decimal(sfr))
        ProtocolAssignment.objects.create(protocol=protocol, batch=cls.open_batch,
                                          valid_from=cls.today - timedelta(days=30))

    def page(self, user):
        client = Client()
        client.force_login(user)
        return client.get(reverse('farm:productionplan_list'))

    def test_production_plans_read_as_someone_outside_x(self):
        response = self.page(self.researcher)
        self.assertEqual(response.status_code, 200)
        text = world.page_text(response)
        self.assertIn(self.open_tank.code, text)
        self.assertIn(self.open_batch.code, text)
        self.assertNotIn(world.CANARY, text)

    def test_production_plans_read_as_xs_lead(self):
        response = self.page(self.lead)
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.tank.code, world.page_text(response))


def grow_out(cls, batch):
    """A protocol of the farm's for the whole of `batch` (one band, its SFR at 4 and at 20 C), from 40 days ago."""
    protocol = FeedingProtocol.objects.create(name='Grow-out', species=cls.salmon, expected_fcr=Decimal('1.00'),
                                              status='active')
    band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                       meals_per_day=4)
    for column, sfr in (('4', '1.00'), ('20', '2.00')):
        ProtocolRate.objects.create(band=band, temperature_c=Decimal(column), sfr_pct=Decimal(sfr))
    ProtocolAssignment.objects.create(protocol=protocol, batch=batch, valid_from=cls.today - timedelta(days=40))


class EstimateTests(TestCase):
    """H-1: batch E is stocked into X's third tank 17 days ago, fed there on eight days, and moved whole into an open
    tank by a plain transfer two days before X's cell began; the third tank is in the cell today. Whoever reads E in the
    open tank reads the estimate the system reads: every feeding of the third tank is dated before the cell, so open to
    everyone, and the walk credits it. Leaving the tank's feedings out gave E the weight it was stocked at."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.hidden = cls.sealed_tanks[2]
        cls.open = make_unit('T-02', cls.hall)
        cls.batch = stock_fish(cls.boss, cls.hidden, 200, '50', days_ago=world.BEGAN + 12, species=cls.salmon,
                               name='Grown before the cell')
        grow_out(cls, cls.batch)
        with withdrawal_gate.opened('test fixture: feedings written straight in the database'):
            for days_ago in range(world.BEGAN + 11, world.BEGAN + 3, -1):
                FeedingRecord.objects.create(unit=cls.hidden, date=cls.today - timedelta(days=days_ago), feed=cls.feed,
                                             amount_kg=Decimal('0.4'), notes='before the cell')
            FeedingRecord.objects.create(unit=cls.open, date=cls.today - timedelta(days=1), feed=cls.feed,
                                         amount_kg=Decimal('0.4'), notes='open feeding of E')
        moved_on = cls.today - timedelta(days=world.BEGAN + 2)
        stock_services.record_transfer(
            cls.boss, source=cls.hidden, batch=cls.batch, day=moved_on, legs=[(cls.open, 200)], reason='density',
            handling_ack=check.assess('transport', cls.hidden, moved_on, cls.batch).fingerprint)

    def estimate(self, user=None):
        """[(batch, estimate at the day's start, at its end, blind days)] of the open tank today, as `user` reads it
        (None: as the system)."""
        today = local_today(self.open)

        def read():
            day = feeding_read.project([self.open.pk], [(self.open.pk, today)]).days[(self.open.pk, today)]
            return [(share.batch_id, share.start_g, share.end_g, share.blind_days) for share in day.shares]
        if user is None:
            with sealing.system('a test: the estimate as stored'):
                return read()
        with sealing.as_viewer(user):
            return read()

    def page(self, user, route):
        client = Client()
        client.force_login(user)
        response = client.get(reverse(route))
        self.assertEqual(response.status_code, 200)
        return response

    def test_someone_outside_x_reads_the_estimate_the_system_reads(self):
        system = self.estimate()
        self.assertGreater(system[0][2], Decimal(50))               # E grew in the third tank, before the cell
        for user in (self.researcher, self.staff, self.lead):
            with self.subTest(user=user.username):
                self.assertEqual(self.estimate(user), system)

    def test_the_meal_board_gives_someone_outside_x_the_ration_the_lead_reads(self):
        def ration(user):
            row = next(row for row in self.page(user, 'farm:meal_board').context['rows']
                       if row['unit'].pk == self.open.pk)
            return [(line['share'].batch_id, line['share'].end_g, line['share'].ration_kg) for line in row['lines']]
        self.assertEqual(ration(self.researcher), ration(self.lead))

    def test_production_plans_give_someone_outside_x_the_estimate_the_lead_reads(self):
        def estimate(user):
            return [(row['unit'].pk, row['forecast'].now_g)
                    for row in self.page(user, 'farm:productionplan_list').context['objects']
                    if row.get('share') is not None and row['share'].batch.pk == self.batch.pk]
        found = estimate(self.lead)
        self.assertEqual([unit for unit, _grams in found], [self.open.pk])
        self.assertEqual(estimate(self.researcher), found)

    def test_nothing_of_the_hidden_tank_is_named_to_someone_outside_x(self):
        for route in ('farm:meal_board', 'farm:productionplan_list'):
            with self.subTest(route=route):
                text = world.page_text(self.page(self.researcher, route))
                self.assertIn(self.open.code, text)
                self.assertNotIn(world.CANARY, text)

    def test_a_last_feeding_in_the_hidden_tank_names_a_restricted_unit(self):
        """The fish's last meal was in the tank hidden today (the open tank's own feeding voided): the drawer says when,
        and names that tank as a restricted unit to someone outside X (by its code to the lead). The last feeding read
        the tank among the units the person sees: a KeyError, a 500 on Production units and Production plans."""
        from farm.feeding.services import void_feeding
        void_feeding(self.boss, FeedingRecord.objects.get(unit=self.open), 'a test: the open tank fed nothing')

        def drawer(user):
            client = Client()
            client.force_login(user)
            response = client.get(reverse('farm:production_units'), {'unit': str(self.open.pk)})
            self.assertEqual(response.status_code, 200)
            return response
        self.assertEqual(drawer(self.researcher).context['feeding'].last_fed_in.code, 'a restricted unit')
        self.assertEqual(drawer(self.lead).context['feeding'].last_fed_in.code, self.hidden.code)
        self.assertEqual(self.page(self.researcher, 'farm:productionplan_list').status_code, 200)
