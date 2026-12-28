"""A correction starts from every answer of the report it corrects (HRP-6): "No feed was given to the cleaner fish" was lost. The
report's and its row lists' columns are walked, so an answer added later cannot be forgotten: it is carried, or named here."""
from core.models import AuditedModel

from .. import services
from ..models import Report
from .helpers import OCTOBER
from .test_cleaner import CleanerFishTestCase
from .test_pages import ReportPagesTestCase

# What a report is of (a correction has the same), what a filing records (a correction has its own), and what every record has.
KEY = {'kind', 'site', 'facility', 'period_start', 'occurred_on', 'health_event', 'escape', 'corrects'}
FILING = {'submitted_at', 'submitted_by', 'channel', 'reference', 'authority_id', 'deadline_on', 'filed_late'}
RECORD = {field.name for field in AuditedModel._meta.get_fields()} | {'id', 'report', 'created_at', 'created_by'}


class WhatACorrectionCarriesTests(CleanerFishTestCase, ReportPagesTestCase):
    def test_every_answer_of_a_report_is_carried_or_said_not_to_be(self):
        columns = {field.name for field in Report._meta.concrete_fields}
        self.assertEqual(columns - KEY - FILING - RECORD, set(services.CARRIED))
        for related in services.ROW_LISTS:
            model = Report._meta.get_field(related).related_model
            names = {field.attname for field in model._meta.concrete_fields if field.name not in RECORD}
            self.assertEqual(names, set(services.ROW_FIELDS[related]), related)

    def test_the_correction_still_says_that_no_feed_was_given(self):
        report = self.report(Report.Kind.CLEANER_FISH, OCTOBER, site=self.sea, no_cleaner_feed=True,
                             contact_name='Kari', contact_email='kari@example.com', contact_phone='1')
        self.assertContains(self.file(report), 'Recorded as filed.')
        self.assertTrue(services.start_correction(self.user, report).no_cleaner_feed)
