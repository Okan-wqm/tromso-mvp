"""Where a report is filed is said as the authority takes it today (LAW-23): Fiskeridirektoratet's monthly biomass goes by its
API alone since its form closed in June 2026, its escape form is on its own site, and Mattilsynet's forms are in Altinn beside
its API (read on fiskeridir.no and mattilsynet.no on 2026-12-28). The filing cannot be recorded through a form that is closed."""
from datetime import datetime, timezone as utc
from importlib import import_module

from django.apps import apps
from django.core.exceptions import ValidationError
from django.urls import reverse

from core.widgets import EMPTY_CHOICE
from farm.stock import services as stock_services

from .. import services
from ..kinds import KINDS
from ..models import Channel, OpenQuestion, Report, ReportKind
from ..periods import MONTH, Period
from .helpers import OCTOBER, ReportTestCase, day, previewed

MAY = Period(MONTH, day(5, 1))
API_ONLY = 'Fiskeridirektoratet’s API only'
CLOSED = 'cannot be filed by hand: Fiskeridirektoratet takes it through its API only since its form closed in June 2026'


class HowItIsFiledTests(ReportTestCase):
    def record(self, report, channel, at=datetime(2026, 11, 2, 9, tzinfo=utc.utc), reference='R-1'):
        report.refresh_from_db()
        return services.submit(self.user, report, submitted_at=at, channel=channel, reference=reference,
                               version=report.version, content_sha256=previewed(report))

    def escape(self):
        """A notice of 20 fish that escaped from the sea site on 20.10.2026."""
        batch = self.stock(self.m1, 3000, '200', day(9, 25))
        found = stock_services.record_escape(self.user, unit=self.m1, batch=batch, day=day(10, 20), count=20, cause='A hole')
        return self.report('escape', site=self.sea, occurred_on=day(10, 20), escape=found.escape_record)

    def page(self, report, name='report_detail', **query):
        return self.client.get(reverse(f'reports:{name}', args=[report.pk]), query)

    def test_the_biomass_reports_pages_say_api_only_and_what_to_do(self):
        report = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        for look in ('classic', 'next'):
            for name in ('report_detail', 'report_print'):
                self.assertContains(self.page(report, name, ui=look), API_ONLY, msg_prefix=f'{look} {name}')
        self.assertContains(self.page(report), 'record its receipt here')

    def test_a_biomass_report_is_not_recorded_as_filed_through_a_form(self):
        report = self.report(Report.Kind.BIOMASS, OCTOBER, site=self.sea)
        for channel in (Channel.ALTINN, Channel.FORM):
            with self.assertRaises(ValidationError) as refused:
                self.record(report, channel)
            self.assertIn(CLOSED, ' '.join(refused.exception.message_dict['channel']))
        self.assertEqual(self.record(report, Channel.API).channel, 'api')

    def test_one_filed_while_the_form_was_open_is_recorded_as_it_was(self):
        report = self.report(Report.Kind.BIOMASS, MAY, site=self.sea)
        self.assertEqual(self.record(report, Channel.ALTINN, at=datetime(2026, 6, 5, 9, tzinfo=utc.utc)).channel, 'altinn')

    def test_the_dialog_starts_on_the_way_the_authority_takes_it(self):
        for kind, period, way in (('biomass', OCTOBER, 'api'), ('smolt', OCTOBER, 'altinn'), ('escape', None, 'form'),
                                  ('site_emptied', None, None)):
            report = self.escape() if kind == 'escape' else self.report(
                kind, period, site=self.sea if kind == 'biomass' else self.hatchery,
                **({} if period else {'occurred_on': day(10, 20)}))
            field = self.page(report).context['submit_form']['channel']
            self.assertEqual(field.initial, way, kind)
            self.assertEqual(field.field.choices[0], EMPTY_CHOICE, kind)           # never one nobody chose

    def test_an_escape_is_filed_on_the_authoritys_own_site(self):
        report = self.escape()
        shown = self.page(report)
        self.assertContains(shown, 'FD-1019')
        self.assertNotContains(shown, 'Altinn: ')
        self.assertContains(shown, 'The authority’s own web form')
        with self.assertRaises(ValidationError) as refused:                        # a form gives a receipt
            self.record(report, Channel.FORM, reference='')
        self.assertIn('reference', refused.exception.message_dict)

    def test_only_mattilsynets_reports_name_altinn_as_open(self):
        for kind, info in KINDS.items():
            if info.authority != 'Mattilsynet':
                self.assertNotIn('Altinn:', str(info.channel), kind)
                self.assertNotEqual(info.way, Channel.ALTINN, kind)
            else:
                self.assertIn('Altinn: “', str(info.channel), kind)
        self.assertEqual([kind for kind, info in KINDS.items() if info.no_form_from], [ReportKind.BIOMASS])

    def test_the_register_asks_only_what_is_not_answered(self):
        """Q7 asked for the biomass and the escape too: their ways are known now. One somebody worded otherwise is theirs."""
        change = import_module('reports.migrations.0017_form_on_the_authoritys_site')
        asked = OpenQuestion.objects.get(code='Q7')
        self.assertEqual((asked.affects, asked.question), change.AFTER)
        for wording, after in ((change.BEFORE, change.AFTER), (('Mine', 'Where is it?'), ('Mine', 'Where is it?'))):
            OpenQuestion.objects.filter(code='Q7').update(affects=wording[0], question=wording[1])
            change.word(change.BEFORE, change.AFTER)(apps, None)
            asked.refresh_from_db()
            self.assertEqual((asked.affects, asked.question), after)
