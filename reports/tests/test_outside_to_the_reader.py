"""The monthly biomass report's count of feeding days outside the feeding table follows the person on screen, and stays
the system's in what is computed and filed (core-fixes-5's fix round and the bf41752f check: "the on-screen warning
follows counts_shown; the filed basis stays the system's figure as filed"). M-01 on the sea site, as ColdWaterTests:
1,000 salmon of 500 g stocked on 1 September, the water measured at 2 °C on 20 October against a table from 4 °C, 10 kg
fed a day from 21 to 25 October: five feeding days outside the table. A person with the reports' right but not the
feeding right reads the draft's warning without the number; a person with both reads 5. The content computed is the
system's for both. A DRAFT's print page and exports follow the person too (core-fixes-6a-2 B7, REVIEW-1 of core-fixes-6a
L6: they gave the reader without the feeding right the system's 5): the count is said as "Yes" to them, and the content
hash a draft's page and file carry is of what they show; only a FILED report keeps the system's basis, for everyone."""
from datetime import datetime, timezone as utc
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from farm.feeding import services as feeding_services
from farm.models import Batch, Feed, FeedingProtocol, ProtocolAssignment, ProtocolBand, ProtocolRate
from farm.tests.helpers import may_record, point_of, role
from farm.water import services as water_services

from .. import compute, services
from ..models import Report
from .helpers import OCTOBER, REPORTER, ReportTestCase, day, previewed

D = Decimal
COUNTED = ('A batch’s projected biomass counts 5 feeding days in water outside the feeding table at the table’s nearest '
           'temperature.')
NOT_COUNTED = ('A batch’s projected biomass counts feed given in water outside the feeding table at the table’s nearest '
               'temperature.')


class OutsideOnScreenTests(ReportTestCase):
    def setUp(self):
        super().setUp()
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
        self.report_ = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        self.reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        self.reader.groups.add(role('Report reader', *REPORTER))
        self.feeder = get_user_model().objects.create_user('feeder', 'feeder@example.com', 'x')
        self.feeder.groups.add(role('Report feeder', *REPORTER, 'view_feedingrecord'))

    def page(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('reports:report_detail', args=[self.report_.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def test_the_warning_and_the_figure_follow_the_feeding_right(self):
        without = self.page(self.reader)
        self.assertContains(without, NOT_COUNTED)
        self.assertNotContains(without, COUNTED)
        with_right = self.page(self.feeder)
        self.assertContains(with_right, COUNTED)
        self.assertNotContains(with_right, NOT_COUNTED)

    def printed(self, user):
        self.client.force_login(user)
        return self.client.get(reverse('reports:report_print', args=[self.report_.pk])).content.decode()

    def exported(self, user):
        self.client.force_login(user)
        return self.client.get(reverse('reports:report_export', args=[self.report_.pk, 'csv']))

    def test_a_drafts_print_page_and_export_follow_the_feeding_right(self):
        self.assertNotRegex(self.printed(self.reader), r'Feeding days outside the feeding table</th><td>5</td>')
        self.assertRegex(self.printed(self.reader), r'Feeding days outside the feeding table</th><td>Yes</td>')
        self.assertRegex(self.printed(self.feeder), r'Feeding days outside the feeding table</th><td>5</td>')
        reader, feeder = self.exported(self.reader), self.exported(self.feeder)
        self.assertIn('.basis.outside_days,True', reader.content.decode())
        self.assertIn('.basis.outside_days,5', feeder.content.decode())
        # each file's hash is of what it holds: a reader cannot recover the count from the hash of the system's content
        self.assertNotEqual(reader['X-Content-SHA256'], feeder['X-Content-SHA256'])

    def test_a_filed_report_keeps_the_systems_basis_for_everyone(self):
        services.submit(self.user, self.report_, submitted_at=datetime(2026, 11, 2, 9, tzinfo=utc.utc),
                        channel='altinn', reference='BIO-1', version=self.report_.version,
                        content_sha256=previewed(self.report_))
        self.assertRegex(self.printed(self.reader), r'Feeding days outside the feeding table</th><td>5</td>')
        self.assertEqual(self.exported(self.reader)['X-Content-SHA256'], self.exported(self.feeder)['X-Content-SHA256'])

    def test_what_is_computed_stays_the_systems(self):
        result = compute.compute(self.report_)
        row, = result.content['units'].values()
        item, = row['stock']
        self.assertEqual(item['basis']['outside_days'], 5)
        self.assertIn(COUNTED, result.warnings)
