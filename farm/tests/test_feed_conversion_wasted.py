"""A harvest that was destroyed or sent to ensilage in the feed conversion: its fish are lost fish, as the culled are, in the
economic gain (eFCR), and grown fish in the biological one (bFCR). By hand: 10,000 fish of 50 g (500 kg), 100 kg of feed,
weighed at 60 g (600 kg), 2,000 fish of 120 kg harvested, 80 kg of feed, the 8,000 left weighed at 70 g (560 kg). Grown:
560 − 500 + 120 = 180 kg on 180 kg of feed, bFCR 1.00; kept or sold: 180 kg when the harvest went to food, 60 kg when it
was destroyed, eFCR 1.00 or 3.00."""
from decimal import Decimal

from django.urls import reverse

from ..feeding import read
from ..models.harvest import HarvestPurpose
from ..stock import read as stock_read, services as stock_services
from .test_harvest import HarvestTestCase

D = Decimal


class WastedHarvestTests(HarvestTestCase):
    def conversion(self, **harvest):
        self.record(kilos='100', days_ago=15, ack=True)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(12), avg_weight_g=D(60))
        operation = self.harvest(count=2000, kilos='120', days_ago=8, **harvest)
        self.record(kilos='80', days_ago=6, ack=True)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(2), avg_weight_g=D(70))
        return operation, self.figures()

    def figures(self):
        found = read.figures(stock_read.stock_of([self.t1]))[self.t1.pk].conversion
        [bounded] = read.windows_in([self.t1.pk]).values()              # an experiment's endpoint reads this one
        self.assertEqual((found.gain_kg, found.economic_gain_kg), (bounded.gain_kg, bounded.economic_gain_kg))
        return found.feed_kg, found.gain_kg, found.economic_gain_kg, found.biological, found.economic

    def test_a_harvest_for_food_is_a_gain_in_both(self):
        self.assertEqual(self.conversion()[1], (D(180), D(180), D(180), D(1), D(1)))

    def test_a_harvest_destroyed_or_ensiled_is_no_economic_gain_until_it_is_voided(self):
        operation, found = self.conversion(purpose=HarvestPurpose.DESTRUCTION, loss_reason='sick')
        self.assertEqual(found, (D(180), D(180), D(60), D(1), D(3)))
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, '<abbr title="Economic feed conversion ratio: the feed given per kg of fish kept, harvested or '
                                  'moved on; dead, culled and lost fish, fish taken as samples too, and a harvest destroyed or '
                                  'sent to ensilage, are not credited">eFCR</abbr>', html=True)
        stock_services.record_harvest(
            self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=8000, measured_weight_kg=D(560),
            facility=self.facility, purpose=HarvestPurpose.ENSILAGE, loss_reason='sick',
            handling_ack=self.assess(days_ago=1, batch=self.batch).fingerprint or None)
        [window] = read.windows_in([self.t1.pk]).values()                                     # nothing was sold at all
        self.assertEqual((window.gain_kg, window.economic_gain_kg), (D(180), D(-500)))
        self.assertIsNone(read.Conversion([window]).economic)
