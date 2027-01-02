"""A day's feed is measured against the ration the feeding table gives the fish, not only against a share of their weight (farm/
feeding/services.py `_high_rate`, farm/feeding/read.py `day_rations`): 600 kg of fish with a ration of 12 kg were given 59 kg in one
meal (a 5.9 with its point in the wrong place) without a word, since 59 kg is 9.8 % of their weight and the question came above 10 %.

The fish: 10,000 of 50 g (500 kg) in T-01, a table of 1 % a day at every temperature measured: a ration of 5 kg."""
from decimal import Decimal

from django.urls import reverse

from core.models import PlatformSettings

from ..feeding import services
from ..models import FeedingRecord
from ..stock import services as stock_services
from .test_protocols import ProtocolTestCase


class AgainstTheRationTests(ProtocolTestCase):
    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(columns=('8', '14'), sfr=(('1.00', '1.00'), ('1.00', '1.00'))), unit=self.t1, days_ago=20)
        self.water('12', hours=48)

    def asked(self, kilos):
        return self.refused(self.record, kilos=kilos)['high_rate_ack']

    def test_more_than_twice_the_ration_is_asked_about(self):
        [said] = self.asked('49')               # 9.8 % of the 500 kg
        self.assertIn(f'49 kg fed on {stock_services.shown_date(self.day(1))}, this feeding included, is more than 2.0 times the 5 kg a day '
                      'the feeding table gives the fish in T-01 (at 12.0 °C, measured)', said)
        self.assertIn('measure the oxygen and the ammonia', said)
        self.assertEqual(FeedingRecord.objects.count(), 0)
        self.assertTrue(self.record(kilos='49', ack=True).high_rate_ack)

    def test_up_to_it_is_not_and_the_days_meals_count_together(self):
        self.assertFalse(self.record(kilos='10').high_rate_ack)
        [said] = self.asked('0.1')
        self.assertIn('10.1 kg fed on', said)

    def test_the_multiple_is_the_farms(self):
        PlatformSettings.objects.update(ration_ack_factor=Decimal('1.5'))
        self.assertIn('is more than 1.5 times the 5 kg', self.asked('7.6')[0])
        PlatformSettings.objects.update(ration_ack_factor=12)
        self.assertFalse(self.record(kilos='49').high_rate_ack)

    def test_above_a_tenth_of_the_weight_both_are_said(self):
        table, weight = self.asked('60')
        self.assertIn('times the 5 kg', table)
        self.assertIn('is 12.0 % of the 500.0 kg estimated in T-01', weight)

    def test_without_a_ration_that_day_the_share_of_the_weight_stands_alone(self):
        self.water('20', hours=30)              # outside the table: no ration
        self.assertFalse(self.record(kilos='49').high_rate_ack)
        [said] = self.asked('2')
        self.assertIn('is 10.2 % of the', said)
        self.stock(self.t2, count=1000, weight='50', days_ago=20)          # no table
        self.assertFalse(self.record(kilos='4.9', unit=self.t2).high_rate_ack)

    def test_the_dialog_asks_keeps_what_was_typed_and_goes_on_with_the_tick(self):
        answer = self.client.post(self.url(), self.data(amount_kg='49'), headers={'X-Modal': '1'})
        self.assertContains(answer, 'the feeding table gives the fish in T-01', status_code=422)
        self.assertEqual(answer.context['form']['amount_kg'].value(), '49')
        self.assertEqual(self.client.post(self.url(), self.data(amount_kg='49', high_rate_ack='on'), headers={'X-Modal': '1'}).status_code,
                         204)
        self.assertTrue(FeedingRecord.objects.get().high_rate_ack)

    def test_a_round_asks_on_the_row_and_reads_the_rations_once(self):
        self.stock(self.t2, count=1000, weight='50', days_ago=20)
        rows = [services.FedRow(self.t1, 'production', self.feed, Decimal(49)), services.FedRow(self.t2, 'production', self.feed, Decimal(2))]
        with self.assertRaises(Exception) as caught:
            services.record_feeding_round(self.user, day=self.day(1), rows=rows)
        self.assertIn('the feeding table gives the fish in T-01', str(caught.exception))
        self.assertEqual(FeedingRecord.objects.count(), 0)          # together or not at all

    def test_the_multiple_is_on_the_platform_page(self):
        self.user.is_superuser = self.user.is_staff = True
        self.user.save()
        page = self.client.get(reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk]))
        self.assertContains(page, 'name="ration_ack_factor"')
