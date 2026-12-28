"""A filed report is read again by the platform settings it was filed under (ReportSnapshot.rules): the owner's changing one
changes no record of the farm, so no filed month says that it needs a correction, and a record corrected afterwards is named
alone. How long a weighing counts for the month (30 days, D-7) was a constant until it became a setting (XCK-10); the
default temperature of a ration was one before it."""
from datetime import datetime, timezone as utc
from decimal import Decimal
from importlib import import_module

from django.urls import reverse

from core import platform
from core.models import PlatformSettings
from farm.models import Batch
from farm.stock import services as stock_services

from .. import compute, due, services
from ..models import Report
from .helpers import OCTOBER, ReportTestCase, day, make_unit, previewed


class FiledSettingsTests(ReportTestCase):
    """M-01: 1,000 salmon and M-02: 800, both weighed last on 6 October, 25 days before the month's end."""

    def setUp(self):
        super().setUp()
        self.first = self.stock(self.m1, 1000, '500', day(10, 6))
        self.stock(make_unit('M-02', self.bay, regulatory_unit_id='2'), 800, '500', day(10, 6))
        Batch.all_objects.update(year_class=2026)
        draft = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        services.submit(self.user, draft, submitted_at=datetime(2026, 11, 2, 9, tzinfo=utc.utc), channel='api',
                        reference='BIO-1', version=draft.version, content_sha256=previewed(draft))
        self.filed = Report.objects.get(pk=draft.pk)

    def page(self):
        return self.client.get(reverse('reports:report_detail', args=[self.filed.pk]))

    def test_a_setting_changed_after_the_filing_says_nothing_of_the_month(self):
        PlatformSettings.objects.update(report_weighing_days=20)
        # the setting does move the month: a report worked out by it today says something else than what was filed
        self.assertNotEqual(compute.compute(self.filed).content, self.filed.snapshot.content)
        found = services.differences(self.filed)
        self.assertEqual((found['figures'], found['identity'], found['sources'], found['rule_changed']), ([], [], [], False))
        self.assertEqual(due.no_longer_match(), [])
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:report_detail', args=[self.filed.pk]), {'ui': look})
            self.assertContains(page, 'The records still give what was filed.')
            self.assertNotContains(page, 'Check the figures below before filing a correction')
        # and the settings are the farm's again once the comparison is made
        self.assertEqual(platform.report_weighing_days(), 20)

    def test_a_weighing_corrected_afterwards_is_said_and_it_alone(self):
        PlatformSettings.objects.update(report_weighing_days=20)
        stock_services.record_weighing(self.user, unit=self.m1, batch=self.first, day=day(10, 8), avg_weight_g=Decimal('600'))
        self.assertEqual(due.no_longer_match(), [self.filed])
        found = services.differences(self.filed)
        self.assertFalse(found['rule_changed'])
        named = [found['labels'][path] for path, _filed, _now in found['figures']]
        self.assertTrue(named)
        self.assertTrue(all('Unit 1 ' in words for words in named), named)      # M-02's basis moved by the setting alone
        self.assertContains(self.page(), 'The records no longer give what was filed: a correction is needed.')

    def test_a_month_filed_before_settings_were_kept_is_compared_by_the_days_the_code_held(self):
        # as the migration leaves such a report's row (test_migration_settings_in_force.py)
        self.filed.snapshot.rules = import_module('reports.migrations.0018_settings_in_force').HELD
        PlatformSettings.objects.update(report_weighing_days=20)
        found = services.differences(self.filed)
        self.assertEqual((found['figures'], found['rule_changed']), ([], False))
        self.filed.snapshot.rules = {}                       # without it the farm's change would show in the month
        self.assertTrue(services.differences(self.filed)['rule_changed'])

    def test_every_setting_is_kept_with_the_filing(self):
        rules = self.filed.snapshot.rules
        self.assertEqual(rules, platform.in_force())
        self.assertEqual((rules['report_weighing_days'], rules['ration_default_temperature_c']), (30, '10.0'))
