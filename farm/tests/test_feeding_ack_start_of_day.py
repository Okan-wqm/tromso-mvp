"""The 10 % feeding acknowledgement is read against the fish at the start of the feeding's day (REVIEW-1 of core-fixes-4,
M1): the fish the day's feed is split among, each batch's count then at the estimate a threshold reads after the day's
measured points (a weighing that day still restarts it). Its message says "estimated in T-01 at the start of that day",
and the figure is that. Before, the count was the one left after the day's stock operations: a harvest later in the day
made a normal meal "12 %" (a box ticked for nothing is how the box stopped meaning anything), and fish moved in later
the same day hid a kilo-for-gram typo.

The farm: the feeding tests' 10,000 salmon of 50 g in T-01, stocked 20 days ago, nothing fed since."""
from decimal import Decimal

from django.core.exceptions import ValidationError

from ..feeding import read as feeding_read
from ..handling import check
from ..stock import services as stock_services
from .helpers import make_facility
from .test_protocols import ProtocolTestCase

D = Decimal


class StartOfDayTests(ProtocolTestCase):
    def threshold(self, unit):
        """The biomass (kg) today's 10 % is read against."""
        book = feeding_read.book_on(unit, self.today).production
        return feeding_read.threshold_biomass_kg(unit, self.today, book)

    def test_fish_harvested_later_that_day_are_counted_at_the_start(self):
        """10,000 salmon of 500 g in T-02 at the start of the day (5,000 kg); 9,000 harvested in the afternoon; 60 kg fed
        that morning is 1.2 % of the day's fish, never 12 % of the 1,000 left."""
        batch = self.stock(self.t2, count=10000, weight='500', days_ago=10)
        stock_services.record_harvest(
            self.user, unit=self.t2, batch=batch, day=self.today, count=9000, measured_weight_kg=D(4500),
            facility=make_facility(), handling_ack=check.assess('harvest', self.t2, self.today, batch).fingerprint)
        self.assertEqual(self.threshold(self.t2), 5000)
        try:
            record = self.record(kilos='60', days_ago=0, unit=self.t2)
        except ValidationError as error:
            self.fail(f'60 kg of 5,000 kg at the start of the day was asked about: {error}')
        self.assertFalse(record.high_rate_ack)

    def test_fish_moved_in_later_that_day_do_not_hide_a_typo(self):
        """T-02 holds 1,000 of T-01's batch at the start of the day (50 kg); 9,000 more come in from T-01 later that day.
        40 kg typed for 0.4 kg is 80 % of the day's fish: asked, never 8 % of the 10,000 there at the end of it."""
        stock_services.record_transfer(
            self.user, source=self.t1, batch=self.batch, day=self.day(1), legs=[(self.t2, 1000)], reason='split',
            handling_ack=check.assess('transport', self.t1, self.day(1), self.batch).fingerprint)
        stock_services.record_transfer(
            self.user, source=self.t1, batch=self.batch, day=self.today, legs=[(self.t2, 9000)], reason='split',
            handling_ack=check.assess('transport', self.t1, self.today, self.batch).fingerprint)
        self.assertEqual(self.threshold(self.t2), 50)
        errors = self.refused(self.record, kilos='40', days_ago=0, unit=self.t2)
        self.assertIn('is 80.0 % of the 50.0 kg estimated in T-02 at the start of that day', errors['high_rate_ack'][0])

    def test_a_weighing_entered_after_the_days_first_feeding_is_the_days_estimate(self):
        """REVIEW-1 of core-fixes-4, L6: 30 kg fed in the morning (6 % of the 500 kg book: not asked), then the fish are
        weighed that day at 55 g and entered: the next 30 kg makes 60 kg that day, 10.9 % of the 10,000 fish at the
        weighing's 55 g (a weighing that day restarts the estimate), asked."""
        self.record(kilos='30', days_ago=0)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.today, avg_weight_g=D(55))
        self.assertEqual(self.threshold(self.t1), 550)
        errors = self.refused(self.record, kilos='30', days_ago=0)
        self.assertIn('is 10.9 % of the 550.0 kg estimated in T-01 at the start of that day', errors['high_rate_ack'][0])
