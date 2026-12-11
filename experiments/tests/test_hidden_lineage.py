"""A visible batch whose lineage reaches a tank hidden today (REVIEW-6 F6-3). Part of the open batch was moved into X's
third tank and fed there BEFORE X's cell began, so the move and the feeding are visible to everyone; the tank itself is
in the cell today, so it is hidden from whoever may not read X. A protocol is assigned to the whole batch. The person's
projection walked the tank's feedings and asked the ration of the tank's days, whose temperature read the tank among
the units they may see: a KeyError, a 500 on Production plans for everyone outside X. The walk read as a person leaves
out a unit the seal hides, as every other read does, and names nothing of it."""
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse

from farm import withdrawal_gate
from farm.handling import check
from farm.models import FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate
from farm.stock import services as stock_services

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
