"""The monthly biomass report reads the estimate every other figure of the stock reads (REVIEW-1 of core-fixes-5, L8; the
coordinator's call of 2026-12-12): its projected biomass is the growth model's estimate whose growth never goes above the
day's ration at any temperature (projection.ShareDay.capped_factor), the one density, capacity and the capacity question
read, never the pages' estimate, which at a stand-in temperature credits every kilo fed. So the report's month-end
biomass and a unit's density never disagree.

And a filed report whose figures the records now give otherwise because a rule changed, with not one of the records it
read changed, says so (L4): a needless correction to Fiskeridirektoratet is not filed for it. A platform setting is kept
with the filing (test_filed_settings.py), so this is the report filed before they were kept, and a species' optimum.
What was filed never changes (reports 0002: the snapshot is frozen).

M-01 on the sea site: 1,000 salmon of 500 g stocked on 1 September, never weighed since; a feeding table of FCR 1.00 at
0.5 % a day at 4 °C and 2.0 % at 20 °C; no temperature measured, so the ration is read at the platform's default of
10 °C (about 1.06 %, 5.3 kg on 500 kg); 10 kg fed a day from 21 to 25 October. The pages' estimate grows by all 50 kg;
the report's by the ration only."""
from datetime import datetime, timezone as utc
from decimal import Decimal
from unittest import mock

from django.urls import reverse

from core.models import PlatformSettings
from farm import withdrawal_gate
from farm.feeding import read as feeding_read, services as feeding_services
from farm.models import (
    Batch, Feed, FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate, Site,
)
from farm.stock import services as stock_services

from .. import compute, services
from ..compute import biomass
from ..models import Report
from .helpers import OCTOBER, ReportTestCase, day, previewed

D = Decimal


class FedTestCase(ReportTestCase):
    """M-01 as above."""
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.m1, 1000, '500', day(9, 1))
        Batch.all_objects.update(year_class=2026)
        feed = Feed.objects.create(name='Grower', code='GR-1', feed_type='grower')
        protocol = FeedingProtocol.objects.create(name='P', species=self.salmon, expected_fcr=D('1.00'), status='active')
        band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=D(0), max_weight_g=None, feed=feed,
                                           meals_per_day=4, expected_fcr=D('1.00'))
        for column, sfr in (('4', '0.50'), ('20', '2.00')):
            ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(sfr))
        ProtocolAssignment.objects.create(protocol=protocol, batch=self.batch, valid_from=day(9, 1))
        for number in range(21, 26):
            feeding_services.record_feeding(self.user, unit=self.m1, day=day(10, number), feed=feed, amount_kg=D(10))
        self.report_ = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)

    def figure(self):
        result = compute.compute(self.report_)
        self.assertEqual(result.problems, [])
        row, = result.content['units'].values()
        item, = row['stock']
        return item

    def estimates(self):
        """(the pages' estimate, the capped one) of M-01's fish at the month's end, in kg."""
        end = day(10, 31)
        share, = feeding_read.project([self.m1.pk], [(self.m1.pk, end)]).days[(self.m1.pk, end)].shares
        return share.grams / 1000, share.capped_end_g * share.fish / 1000


class CappedEstimateTests(FedTestCase):
    def test_the_projected_biomass_is_the_capped_estimate(self):
        pages, capped = self.estimates()
        self.assertEqual(pages, D(550))
        self.assertLess(capped, D(530))
        item = self.figure()
        self.assertEqual(item['basis']['method'], biomass.PROJECTED)
        self.assertEqual(D(item['biomass_kg']), capped.quantize(D('0.1')))

    def test_a_setting_that_moves_a_figure_filed_before_settings_were_kept_is_said_as_such(self):
        with mock.patch('core.platform.in_force', return_value={'report_weighing_days': 30}):      # reports 0018
            services.submit(self.user, self.report_, submitted_at=datetime(2026, 11, 2, 9, tzinfo=utc.utc),
                            channel='api', reference='BIO-1', version=self.report_.version,
                            content_sha256=previewed(self.report_))
        report = Report.objects.get(pk=self.report_.pk)
        filed = report.snapshot.content
        PlatformSettings.objects.update(ration_default_temperature_c=D('18.0'))   # the stand-in's ration rises
        differences = services.differences(report)
        self.assertTrue(differences['figures'])
        self.assertEqual(differences['sources'], [])
        self.assertTrue(differences['rule_changed'])
        page = self.client.get(reverse('reports:report_detail', args=[report.pk]))
        self.assertContains(page, 'None of the records this report read has changed since it was filed: the figures '
                                  'differ because a setting or a rule they are computed by changed.')
        self.assertNotContains(page, 'a correction is needed')
        # what was filed is as it was filed
        self.assertEqual(Report.objects.get(pk=report.pk).snapshot.content, filed)


class ColdWaterTests(ReportTestCase):
    """REVIEW-1 of core-fixes-4, L4: feed given while the measured water was outside the feeding table counts as growth up
    to the ration of the table's nearest column (8-G1), and the report says so, in its warnings and in the basis it files,
    not only in the docs. M-01: 1,000 salmon of 500 g stocked on 1 September, never weighed since; the water measured at
    2 °C on 20 October against a table from 4 °C; 10 kg fed a day from 21 to 25 October."""

    def test_the_projected_biomass_says_its_days_outside_the_table(self):
        from farm.tests.helpers import may_record, point_of
        from farm.water import services as water_services
        self.stock(self.m1, 1000, '500', day(9, 1))
        Batch.all_objects.update(year_class=2026)
        feed = Feed.objects.create(name='Grower', code='GR-1', feed_type='grower')
        protocol = FeedingProtocol.objects.create(name='P', species=self.salmon, expected_fcr=D('1.00'), status='active')
        band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=D(0), max_weight_g=None, feed=feed,
                                           meals_per_day=4, expected_fcr=D('1.00'))
        for column, sfr in (('4', '0.50'), ('20', '2.00')):
            ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(sfr))
        ProtocolAssignment.objects.create(protocol=protocol, batch=Batch.objects.get(), valid_from=day(9, 1))
        may_record(self.user, 'add_watermeasurement')
        water_services.record(self.user, point=point_of(self.m1), measured_at=datetime(2026, 10, 20, 8, tzinfo=utc.utc),
                              source='manual', values={'temperature_c': D('2')})
        for number in range(21, 26):
            feeding_services.record_feeding(self.user, unit=self.m1, day=day(10, number), feed=feed, amount_kg=D(10))
        result = compute.compute(self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea))
        row, = result.content['units'].values()
        item, = row['stock']
        self.assertEqual((item['basis']['method'], item['basis']['outside_days']), (biomass.PROJECTED, 5))
        self.assertIn('A batch’s projected biomass counts 5 feeding days in water outside the feeding table at the '
                      'table’s nearest temperature.', result.warnings)


class WeighedWithinTheMonthTests(FedTestCase):
    """The scientist's finding 7: fish weighed on 10 October and fed since are filed at that weighing (D-7), and the report says what
    they weigh at the estimate, asks question T6, and holds the site's permits against the estimate."""

    def setUp(self):
        super().setUp()
        stock_services.record_weighing(self.user, unit=self.m1, batch=self.batch, day=day(10, 10), avg_weight_g=D(500))

    def test_the_report_files_the_weighing_and_says_the_estimate_beside_it(self):
        _pages, capped = self.estimates()
        self.assertGreater(capped, D(510))
        result = compute.compute(self.report_)
        [row] = result.content['units'].values()
        self.assertEqual((row['stock'][0]['biomass_kg'], row['stock'][0]['basis']['method']), ('500.0', biomass.BOOK))
        [said] = [str(text) for text in result.warnings if 'since they weigh' in str(text)]
        self.assertIn(f'at that weighing: 500.0 kg. With what they have eaten since they weigh about {capped.quantize(D("0.1"))} kg', said)
        self.assertEqual(result.questions, ['T6'])
        self.assertContains(self.client.get(reverse('reports:report_detail', args=[self.report_.pk])), 'since they weigh about')

    def test_the_permits_are_judged_at_the_estimate(self):
        Site.objects.filter(pk=self.sea.pk).update(max_biomass_kg=505)
        result = compute.compute(Report.objects.get(pk=self.report_.pk))
        self.assertEqual(len([text for text in result.warnings if str(text).startswith('The site held')]), 1)

    def test_fish_not_fed_since_have_one_figure(self):
        with withdrawal_gate.opened('test fixture: feedings taken away straight in the database'):
            FeedingRecord.objects.all().delete()
        result = compute.compute(self.report_)
        self.assertEqual((result.questions, [text for text in result.warnings if 'since they weigh' in str(text)]), ([], []))
