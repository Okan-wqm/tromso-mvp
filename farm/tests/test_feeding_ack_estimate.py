"""8-G2 (the owner, 2026-12-06): the 10 % feeding acknowledgement ("this is a lot") is measured against the ESTIMATED
biomass, the growth model's estimate that grows between weighings (farm/feeding/projection.py), not the book biomass of
the last weighing, which does not grow: a month after a weighing a normal ration of fast growers read above 10 % of the
book, the box was ticked by habit and stopped meaning anything. The estimate is read at the start of the feeding's day,
before that day's feed, each batch's book biomass then at its estimated average.

The farm: the feeding tests' 10,000 salmon of 50 g in T-01 (500 kg in the book), stocked 20 days ago, a protocol
(0–100 g: SFR 1.10 % at 12 °C, 1.30 % at 14 °C, FCR 1.00, nothing uneaten) on T-01 from that day, the water at 13 °C
(1.20 %: a ration of at least 6 kg a day). 5 kg fed every day from 19 days ago to 2 days ago: 18 × 5 kg = 90 kg, all
within the ration, so the fish are estimated at 500 kg + 90 kg ÷ 1.00 = 590 kg (59 g) at the start of yesterday."""
from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import PlatformSettings

from ..feeding import read as feeding_read
from ..stock import services as stock_services
from .test_protocols import ProtocolTestCase


class EstimatedBiomassTests(ProtocolTestCase):
    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.water('13', hours=24 * 21)
        PlatformSettings.objects.update(ration_ack_factor=20)       # the ration's own question: test_feed_against_ration.py
        for days_ago in range(19, 1, -1):
            self.record(kilos='5', days_ago=days_ago)

    def test_the_estimate_is_what_the_ten_percent_is_of(self):
        estimate = feeding_read.project([self.t1.pk], [(self.t1.pk, self.day(1))]).days[(self.t1.pk, self.day(1))]
        self.assertEqual(estimate.production[0].start_g, 59)
        # 60 kg is 12.0 % of the book's 500 kg, and 10.2 % of the 590 kg estimated: asked, against the estimate
        errors = self.refused(self.record, kilos='60')
        self.assertEqual(errors['high_rate_ack'], [
            f'60 kg fed on {stock_services.shown_date(self.day(1))}, this feeding included, is 10.2 % of the 590.0 kg '
            f'estimated in T-01 at the start of that day (as stocked on {stock_services.shown_date(self.day(20))} and the '
            'growth since); more than 10 % a day is unusual. Tick the box below to record it anyway.'])
        # 55 kg is 11.0 % of the book, 9.3 % of the estimate: not asked
        try:
            record = self.record(kilos='55')
        except ValidationError as error:
            self.fail(f'55 kg of 590 kg estimated was asked about: {error}')
        self.assertFalse(record.high_rate_ack)

    def test_the_estimate_and_the_threshold_estimate_are_one_where_every_feeding_is_within_its_ration(self):
        estimate = feeding_read.project([self.t1.pk], [(self.t1.pk, self.day(1))]).days[(self.t1.pk, self.day(1))]
        share = estimate.production[0]
        self.assertEqual((share.capped_start_g, share.capped_end_g), (share.start_g, share.end_g))

    def test_on_a_weighing_day_the_estimate_is_the_weighings(self):
        # weighed yesterday before the day's feeding at 65 g: 650 kg (the book at the start of the day said 500 kg, the
        # estimate 590 kg): 64 kg is 9.8 % of it, 66 kg 10.2 %
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(1), avg_weight_g=Decimal(65))
        try:
            self.assertFalse(self.record(kilos='64').high_rate_ack)
        except ValidationError as error:
            self.fail(f'64 kg of the 650 kg weighed that day was asked about: {error}')
        errors = self.refused(self.record, kilos='2.1', days_ago=1)            # 66.1 kg that day
        self.assertIn('is 10.2 % of the 650.0 kg estimated in T-01', errors['high_rate_ack'][0])
        # the estimate's own anchor, never "the last weighing" of a stocking (the coordinator's call of 2026-12-12)
        self.assertIn(f'(the weighing on {stock_services.shown_date(self.day(1))} and the growth since)',
                      errors['high_rate_ack'][0])

    def test_the_days_total_counts_against_the_estimate_and_the_dialog_asks_with_it(self):
        self.record(kilos='30')                                     # 30 kg of 590 kg
        response = self.client.post(self.url(), self.data(amount_kg='30'), headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 422)                 # 60 kg that day: 10.2 %
        self.assertIn('is 10.2 % of the 590.0 kg estimated in T-01', response.context['form'].errors['high_rate_ack'][0])
        self.assertContains(response, 'name="high_rate_ack"', status_code=422)


class StandInWeekTests(ProtocolTestCase):
    """REVIEW-06-08 M5: at a stand-in temperature (nothing measured, no profile: the platform's default, 10 °C) feed above
    the ration still counts as growth in the estimate the pages show (the owner, 2026-12-01). Were the 10 % read against
    that estimate, feed and threshold would compound: just under 10 % a day, every kilo credited, 1.099⁷ ≈ 1.94× in a
    week. So every threshold reads the estimate whose growth never goes above the day's ration at any temperature
    (ShareDay.capped_*): here the ration is 1 % a day (SFR 1.00 % at 8 and 14 °C), so the threshold's biomass grows
    1.01⁷ ≈ 1.072× in the week, whatever was recorded.

    The feeding tests' 10,000 salmon of 50 g in T-01 (500 kg), no water sample, the protocol on T-01 from their stocking;
    49.5 kg recorded each day of the last week (9.9 % of the book)."""

    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(columns=('8', '14'), sfr=(('1.00', '1.00'), ('1.00', '1.00'))), unit=self.t1,
                    days_ago=20)
        PlatformSettings.objects.update(ration_ack_factor=20)       # the ration's own question: test_feed_against_ration.py

    def test_a_week_fed_just_under_the_limit_does_not_raise_the_limit_with_it(self):
        for days_ago in range(7, 0, -1):
            self.assertFalse(self.record(kilos='49.5', days_ago=days_ago).high_rate_ack, days_ago)
        # 60 kg today is 7.1 % of the pages' estimate and 11.2 % of the threshold's: asked, against the threshold's
        # (asserted first, by its figure: the book's 500 kg or the pages' 846.5 kg would show here, REVIEW-1 of
        # core-fixes-4, L6)
        errors = self.refused(self.record, kilos='60', days_ago=0)
        self.assertIn('is 11.2 % of the 536.1 kg estimated in T-01', errors['high_rate_ack'][0])
        today = feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]
        share = today.production[0]
        # the pages' estimate: every kilo credited at the stand-in, 500 + 7 × 49.5 = 846.5 kg
        self.assertEqual(share.end_g * share.fish / 1000, Decimal('846.5'))
        self.assertEqual(share.end.temperature_said, 'at 10.0 °C, default setting')
        # the threshold's: the ration a day, 1 % of itself, 500 × 1.01⁷ = 536.0677 kg
        self.assertEqual(round(share.capped_start_kg, 4), Decimal('536.0677'))

    def test_the_size_check_reads_the_threshold_estimate_too(self):
        # salmon may not be twice as heavy as the other salmon in a unit: 30 g fish beside the week's fish are 1.79×
        # lighter by the threshold's estimate (53.6 g) and 2.82× by the pages' (84.65 g): not asked
        self.salmon.max_weight_ratio = 2
        self.salmon.save()
        for days_ago in range(7, 0, -1):
            self.record(kilos='49.5', days_ago=days_ago)
        try:
            self.stock(self.t1, count=100, weight='30', days_ago=0)
        except ValidationError as error:
            self.fail(f'asked at the uncapped estimate: {error}')
