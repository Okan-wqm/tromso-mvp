"""On a filed report that no longer matches its records: which of them were made, corrected or voided since, when and by whom
(reports/changed.py), read from the records and the activity log."""
import re
from datetime import date, datetime, timezone as utc
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from farm.models import HandlingPlanItem, SamplingPoint
from farm.stock import services as stock_services
from farm.tests.helpers import may_record, role
from farm.water import services as water_services

from .. import changed, compute, due, services
from ..models import Report, ReportSnapshot
from ..periods import WEEK, Period
from .helpers import OCTOBER, WEEK_47, ReportTestCase, day, previewed

HEADING = 'What changed in its records since it was filed'


class ChangedRecordsTests(ReportTestCase):
    """October's biomass of the sea site, filed: 1,000 salmon in M-01, 40 dead on the 8th."""

    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_stockoperation', 'view_tank', 'view_handlingplanitem')      # and so may read these records
        self.batch = self.stock(self.m1, 1000, '500', day(10, 6))
        self.batch.year_class = 2025
        self.batch.save()
        self.dead = stock_services.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 8), count=40,
                                                    cause='disease')
        self.report_filed = self.file(self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea), 'api')

    def file(self, draft, channel='altinn'):
        services.submit(self.user, draft, submitted_at=datetime(2026, 11, 11, 11, tzinfo=utc.utc), channel=channel,
                        reference='REF-1', version=draft.version, content_sha256=previewed(draft),
                        acknowledged=compute.compute(draft).questions)
        return Report.objects.get(pk=draft.pk)

    def page(self, report=None, **query):
        return self.client.get(reverse('reports:report_detail', args=[(report or self.report_filed).pk]), query)

    def lines(self, report=None):
        return self.page(report).context['changes'].lines

    def test_a_report_that_matches_lists_nothing(self):
        page = self.page()
        self.assertContains(page, 'The records still give what was filed.')
        self.assertNotContains(page, HEADING)

    def test_a_change_that_moves_no_figure_is_named_where_the_list_sends_the_reader(self):
        """The lice week reads the site's whole stock and gives no fish: a death entered later puts it on the Reports page's list
        (due.no_longer_match), and its own page says which record that was beside "still give what was filed"."""
        report = self.report(Report.Kind.SEA_LICE, Period(WEEK, date(2026, 10, 5)), site=self.sea, channel='altinn', reference='AR-2',
                             submitted_at=datetime(2026, 11, 10, 11, tzinfo=utc.utc), submitted_by=self.user)
        found = compute.compute(report).content
        ReportSnapshot.objects.create(
            report=report, format_version=compute.FORMAT_VERSION, content=found, content_sha256=compute.content_hash(found),
            scope_version=compute.scope_version(report.kind), sources_fingerprint=compute.fingerprint(compute.scope(report)))
        self.assertNotContains(self.page(report), HEADING)
        stock_services.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 9), count=5, cause='disease')
        self.assertIn(report, due.no_longer_match())
        page = self.page(report)
        self.assertContains(page, 'The records still give what was filed.')
        self.assertEqual([line.how for line in page.context['changes'].lines], ['Created'])
        self.assertContains(page, HEADING)

    def test_what_was_made_and_voided_since_is_said_with_when_and_by_whom_and_a_way_there(self):
        other = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        may_record(other, 'add_stockoperation', 'delete_stockoperation')
        made = stock_services.record_mortality(other, unit=self.m1, batch=self.batch, day=day(10, 9), count=5, cause='disease')
        stock_services.void(self.user, self.dead, 'Counted twice')
        voided, new = self.lines()
        self.assertEqual((voided.how, voided.who, new.how, new.who), ('Voided', 'kari', 'Created', 'ola'))
        self.assertIn('M-01', new.what)
        self.assertEqual([line.when > self.report_filed.snapshot.created_at for line in (voided, new)], [True, True])
        for look in ('classic', 'next'):
            page = self.page(ui=look)
            self.assertContains(page, HEADING)
            self.assertContains(page, str(made.pk))                   # the way to its entries
        self.assertContains(self.client.get(new.url), 'ola')
        self.assertNotContains(self.client.get(reverse('reports:report_print', args=[self.report_filed.pk])), HEADING)

    def test_a_water_sample_corrected_since_is_one_correction(self):
        """The lice week gives the sea's temperature. A sample names the one it is entered in place of by its id alone (no foreign
        key points at a hypertable): the page of every filed report that reads water was a server error."""
        may_record(self.user, 'view_watermeasurement')
        three = SamplingPoint.objects.create(unit=self.m1, name='3 m', kind='depth', depth_m=Decimal('3.0'))
        sample = lambda warm, **more: water_services.record(
            self.user, point=three, measured_at=datetime(2026, 10, 7, 8, tzinfo=utc.utc),
            source='manual', values={'temperature_c': Decimal(warm)}, **more)
        first = sample('11.0')
        report = self.report(Report.Kind.SEA_LICE, Period(WEEK, date(2026, 10, 5)), site=self.sea, channel='altinn', reference='AR-3',
                             submitted_at=datetime(2026, 11, 10, 11, tzinfo=utc.utc), submitted_by=self.user)
        found = compute.compute(report).content
        ReportSnapshot.objects.create(
            report=report, format_version=compute.FORMAT_VERSION, content=found, content_sha256=compute.content_hash(found),
            scope_version=compute.scope_version(report.kind), sources_fingerprint=compute.fingerprint(compute.scope(report)))
        self.assertNotContains(self.page(report), HEADING)
        sample('10.0', replaces=first.pk, void_reason='Misread')
        line, = self.lines(report)
        self.assertEqual((line.how, bool(line.in_place_of)), ('Corrected', True))

    def test_a_record_entered_again_is_one_correction(self):
        stock_services.void(self.user, self.dead, 'Counted twice')
        self.dead.refresh_from_db()
        again = stock_services.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 8), count=4,
                                                cause='disease', replaces=self.dead)
        self.assertEqual(again.replaces, self.dead)
        line, = self.lines()
        self.assertEqual(line.how, 'Corrected')
        self.assertIn('M-01', line.in_place_of)
        self.assertContains(self.page(), 'in place of ')

    def test_a_record_made_and_voided_since_is_in_neither_and_is_not_listed(self):
        gone = stock_services.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 9), count=5,
                                               cause='disease')
        stock_services.void(self.user, gone, 'Wrong unit')
        self.assertFalse(changed.since_filed(self.report_filed, self.user))

    def test_a_unit_moved_to_another_site_since_is_named(self):
        self.m1.production_department = self.hall
        self.m1.regulatory_unit_id = ''
        self.m1.version += 1
        self.m1.updated_by = self.user
        self.m1.save()
        line = next(line for line in self.lines() if 'M-01' in line.what)
        self.assertEqual((line.how, line.who), ('Changed', 'kari'))            # no entry of the log: the record's own word

    def test_a_harvest_plan_moved_to_another_week_since_is_named(self):
        plan = HandlingPlanItem.objects.create(kind='harvest', unit=self.m1, batch=self.batch, facility=self.facility,
                                               date=day(11, 17), planned_count=100, planned_kg=Decimal(50))
        report = self.report(Report.Kind.SLAUGHTER_PLANNED, WEEK_47, facility=self.facility)
        report = self.frozen(report)
        plan.date, plan.updated_by = day(11, 25), self.user
        plan.save()
        self.assertIn('M-01', ' '.join(line.what for line in self.lines(report)))

    def frozen(self, report):
        """`report` with its content frozen as it is computed now, whatever keeps it from being ready."""
        content = compute.compute(report).content
        ReportSnapshot.objects.create(report=report, format_version=compute.FORMAT_VERSION, content=content,
                                      content_sha256=compute.content_hash(content),
                                      sources_fingerprint=compute.fingerprint(compute.scope(report)),
                                      scope_version=compute.scope_version(report.kind))
        Report.objects.filter(pk=report.pk).update(submitted_at=datetime(2026, 11, 11, 11, tzinfo=utc.utc),
                                                   submitted_by=self.user, channel='altinn', reference='REF-2')
        return Report.objects.get(pk=report.pk)

    def test_who_may_not_read_the_records_is_told_their_number_alone(self):
        stock_services.void(self.user, self.dead, 'Counted twice')
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Report reader', 'view_report'))
        self.client.force_login(reader)
        page = self.page()
        self.assertEqual((page.context['changes'].lines, page.context['changes'].unseen), ((), 1))
        self.assertContains(page, '1 record you may not see')
        said = re.search(f'{HEADING}.*', page.content.decode(), re.S).group()
        self.assertNotIn('Voided', said)
        self.assertNotIn(str(self.dead.pk), said)

    def test_the_log_is_linked_for_who_may_open_it_alone(self):
        stock_services.void(self.user, self.dead, 'Counted twice')
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Stock and reports reader', 'view_report', 'view_stockoperation'))
        self.client.force_login(reader)
        line, = self.lines()
        self.assertEqual((line.how, line.who, line.url), ('Voided', 'kari', ''))

    def test_as_many_statements_however_many_changed(self):
        def asked():
            with CaptureQueriesContext(connection) as found:
                changed.since_filed(self.report_filed, self.user)
            return len(found)
        stock_services.void(self.user, self.dead, 'Counted twice')
        asked()                                                   # the person's rights are read once
        one = asked()
        for count in (1, 2, 3, 4):
            stock_services.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 9), count=count,
                                            cause='disease')
        self.assertEqual(len(self.lines()), 5)
        self.assertEqual(asked(), one)
