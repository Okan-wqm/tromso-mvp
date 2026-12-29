"""A site's reports of a year on one page (reports/site_year.py): each period with where it stands and the way into it, what is
still to do, the notices and the duties outside this system; a sea site and a land site have different ones; one read for the
page, however many reports there are; and the filed reports compared with their records in one statement."""
from datetime import date, datetime, timedelta, timezone as utc
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from farm.models import HealthEvent, Site
from farm.stock import services as stock
from farm.stock.read import Presence
from farm.tests.helpers import role

from .. import compute, due, services, site_year
from ..kinds import ReportKind
from ..models import DueClosure, Report, ReportSnapshot
from ..periods import MONTH, WEEK, YEAR, Period
from .helpers import OCTOBER, day
from .test_due import TODAY, DueTestCase, filed

LICE, BIOMASS, CLEANER, SMOLT = ReportKind.SEA_LICE, ReportKind.BIOMASS, ReportKind.CLEANER_FISH, ReportKind.SMOLT
URL = 'reports:year'


def week(number, year=2026):
    return Period(WEEK, date.fromisocalendar(year, number, 1))


class SiteYearCase(DueTestCase):
    def of(self, site, year=2026, user=None, today=TODAY):
        return site_year.of(site, year, user or self.user, today)

    def item(self, found, kind, period):
        return next(item for item in found.items if item.kind == kind and item.period == period)

    def states(self, found, kind):
        return {item.period.key: item.state for item in found.items if item.kind == kind and item.period}

    def frozen(self, kind, site, period=None, **fields):
        """A report filed on the records as they are now: its own fingerprint, so that a later change is seen."""
        report = Report.objects.create(kind=kind, site=site, period_start=period.start if period else None, channel='altinn',
                                       reference='AR-1', submitted_at=datetime(2026, 11, 3, 9, 0, tzinfo=utc.utc),
                                       **self.filed_by(), **fields)
        found = compute.compute(report)
        ReportSnapshot.objects.create(
            report=report, format_version=compute.FORMAT_VERSION, content=found.content,
            content_sha256=compute.content_hash(found.content), scope_version=compute.scope_version(kind),
            sources_fingerprint=compute.fingerprint(compute.scope(report)))
        return report


class SeaSiteTests(SiteYearCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(self.m1, 1000, '100', day(10, 5))        # a Monday, week 41

    def test_each_period_says_where_it_stands_and_the_way_into_it(self):
        report = self.frozen(LICE, self.sea, week(41))
        draft = self.report(LICE, week(43), site=self.sea)
        DueClosure.objects.create(kind=LICE, site=self.sea, period_start=week(42).start, reason='Filed by telephone',
                                  closed_by=self.user)
        found = self.of(self.sea)
        self.assertEqual(found.headings, ('Sea lice', 'Cleaner fish', 'Monthly biomass'))
        self.assertEqual(self.states(found, LICE), {
            **{f'2026-W{number:02}': 'nothing' for number in range(1, 41)}, '2026-W41': 'filed', '2026-W42': 'closed',
            '2026-W43': 'overdue', '2026-W44': 'due', **{f'2026-W{number:02}': 'not_due' for number in range(45, 54)}})
        self.assertEqual(self.states(found, BIOMASS)['2026-10'], 'due')
        self.assertEqual(self.states(found, CLEANER)['2026-10'], 'nothing')                  # no cleaner fish were held
        said = {number: self.item(found, LICE, week(number)) for number in (5, 40, 41, 42, 43, 44)}
        self.assertEqual({number: item.note for number, item in said.items()}, {
            5: 'before the reports-from date', 40: 'no fish it is asked for', 41: 'filed 03.11.2026', 42: 'Filed by telephone',
            43: 'by 27.10.2026 · Draft', 44: 'by 03.11.2026'})
        self.assertEqual(said[41].url, reverse('reports:report_detail', args=[report.pk]))
        self.assertEqual(said[43].url, reverse('reports:report_detail', args=[draft.pk]))
        self.assertEqual((said[42].url, said[5].url), ('', ''))
        start = self.client.get(said[44].url).context['form']
        self.assertEqual((str(start.initial['site']), start.initial['kind']), (str(self.sea.pk), LICE))
        self.assertEqual([(item.kind, item.state) for item in found.missing],
                         [(LICE, 'overdue'), (LICE, 'due'), (BIOMASS, 'due')])

    def test_it_says_what_the_reports_page_says_is_owed(self):
        """One rule: the page's periods owed are the due list's."""
        owed = {(row.kind, row.period.key, row.overdue) for row in due.due(TODAY).rows
                if row.place == self.sea and row.period is not None}
        found = {(item.kind, item.period.key, item.state == 'overdue') for item in self.of(self.sea).items
                 if item.period and item.state in ('overdue', 'due', 'draft')}
        self.assertEqual(found, owed)
        self.assertTrue(found)

    def test_a_filed_report_whose_records_changed_is_said_and_its_correction_too(self):
        report = self.frozen(LICE, self.sea, week(41))
        self.frozen(LICE, self.sea, week(42))
        self.assertEqual(self.states(self.of(self.sea), LICE)['2026-W41'], 'filed')
        stock.record_mortality(self.user, unit=self.m1, batch=self.batch, day=day(10, 14), count=5, cause='unknown')
        found = self.of(self.sea)
        self.assertEqual([self.states(found, LICE)[key] for key in ('2026-W41', '2026-W42')], ['filed', 'changed'])
        self.assertIn((LICE, 'changed'), [(item.kind, item.state) for item in found.missing])
        correction = services.start_correction(self.user, Report.objects.get(corrects=None, period_start=week(42).start))
        item = self.item(self.of(self.sea), LICE, week(42))
        self.assertEqual((item.note, item.url), ('filed 03.11.2026; a correction is started',
                                                 reverse('reports:report_detail', args=[correction.pk])))
        self.assertNotEqual(report.pk, correction.pk)

    def test_the_weeks_of_a_year_are_those_numbered_in_it(self):
        """Week 1 of 2026 begins on 29.12.2025, week 53 ends on 03.01.2027: each stands once, under the month of its Thursday."""
        found = self.of(self.sea)
        weeks = [item.period.key for item in found.items if item.kind == LICE]
        self.assertEqual((len(weeks), len(set(weeks)), weeks[0], weeks[-1]), (53, 53, '2026-W01', '2026-W53'))
        self.assertEqual([month.name for month in found.months][::11], ['January 2026', 'December 2026'])
        self.assertEqual([item.period.key for item in found.months[0].cells[0][1]][0], '2026-W01')

    def test_a_site_without_a_reports_from_date_is_not_counted_and_says_so(self):
        Site.objects.filter(pk=self.sea.pk).update(reports_from=None, production_form='')
        self.sea.refresh_from_db()
        found = self.of(self.sea)
        self.assertEqual(set(self.states(found, LICE).values()), {'uncounted', 'not_due'})
        self.assertEqual((found.not_set_up.reports_from, found.not_set_up.production_form), (True, True))
        page = self.client.get(reverse(URL), {'site': self.sea.pk})
        for said in ('Not set up for reports', 'no reports-from date', 'no production form',
                     'Nothing is known to be missing: the site is not set up for its reports.'):
            self.assertContains(page, said)

    def test_a_species_without_its_code_leaves_the_lice_weeks_not_counted(self):
        type(self.salmon).objects.filter(pk=self.salmon.pk).update(official_code='')
        found = self.of(self.sea)
        item = self.item(found, LICE, week(42))
        self.assertEqual((item.state, item.note), ('uncounted', f'no official code for {self.salmon}'))

    def test_an_older_year_is_read_with_the_fish_of_that_year(self):
        """The ledger outside the year is read summed (Presence.of_units): the fish of before it are there in January, and
        those that came after it are not."""
        Site.objects.filter(pk=self.sea.pk).update(reports_from=date(2024, 1, 1))
        self.sea.refresh_from_db()
        self.stock(self.m1, 500, '50', date(2024, 6, 3))
        found = self.of(self.sea, 2025)
        self.assertEqual(set(self.states(found, BIOMASS).values()), {'overdue'})
        self.assertEqual(self.states(self.of(self.sea, 2024), BIOMASS)['2024-05'], 'nothing')
        self.assertEqual(site_year.years_of(self.sea, TODAY), [2026, 2025, 2024])


class LandSiteTests(SiteYearCase):
    def test_a_juvenile_site_reports_smolt_by_the_month_and_nothing_of_the_sea(self):
        self.stock(self.k1, 5000, '2', day(9, 20))
        found = self.of(self.hatchery)
        self.assertEqual(found.headings, ('Smolt',))
        self.assertEqual({item.kind for item in found.items if item.period and item.period.grain == MONTH}, {SMOLT})
        self.assertEqual({key: state for key, state in self.states(found, SMOLT).items() if state != 'nothing'},
                         {'2026-09': 'overdue', '2026-10': 'due', '2026-11': 'not_due', '2026-12': 'not_due'})

    def test_a_food_fish_site_on_land_has_its_year_and_its_notices_and_no_months(self):
        Site.objects.filter(pk=self.hatchery.pk).update(production_form=Site.ProductionForm.MATFISK)
        self.hatchery.refresh_from_db()
        batch = self.stock(self.k1, 1000, '900', day(9, 10))
        found = self.of(self.hatchery)
        self.assertEqual((found.months, found.headings), ([], ()))
        self.assertEqual([(item.kind, item.state, item.name) for item in found.others], [
            (ReportKind.LAND_STOCK, 'not_due', ''), (ReportKind.SITE_IN_USE, 'overdue', '10.09.2026')])
        notice = filed(ReportKind.SITE_IN_USE, self.hatchery, occurred_on=day(9, 10), **self.filed_by())
        stock.record_harvest(self.user, unit=self.k1, batch=batch, day=day(10, 1), count=1000,
                             measured_weight_kg=Decimal(900), facility=self.facility)
        found = self.of(self.hatchery)
        self.assertEqual([(item.kind, item.name) for item in found.others[1:]],
                         [(ReportKind.SITE_EMPTIED, '01.10.2026'), (ReportKind.SITE_IN_USE, '10.09.2026')])
        self.assertEqual(found.others[2].url, reverse('reports:report_detail', args=[notice.pk]))
        # the year after: the stay that began before it is no news of it, and the year before says nothing
        self.assertEqual([item.kind for item in self.of(self.hatchery, 2025).others], [ReportKind.LAND_STOCK])

    def test_a_notice_started_without_its_day_is_not_left_out(self):
        event = HealthEvent.objects.create(site=self.hatchery, date=day(10, 20), kind='observation', findings='Lethargic')
        draft = self.report(ReportKind.WELFARE, health_event=event)
        self.assertIn(reverse('reports:report_detail', args=[draft.pk]), [item.url for item in self.of(self.hatchery).others])


class PageTests(SiteYearCase):
    def setUp(self):
        super().setUp()
        self.stock(self.m1, 1000, '100', day(10, 5))
        self.stock(self.k1, 5000, '2', day(9, 20))

    def test_the_page_in_both_looks_and_three_languages_has_every_period_with_its_state(self):
        report = self.frozen(LICE, self.sea, week(41))
        for look in ('classic', 'next'):
            for language, name in (('en', 'Week 41 of 2026'), ('nb', 'Uke 41 i 2026'), ('tr', '')):
                with self.subTest(look=look, language=language):
                    page = self.client.get(reverse(URL), {'ui': look, 'site': self.sea.pk, 'year': '2026'},
                                           headers={'accept-language': language})
                    self.assertEqual(page.status_code, 200)
                    self.assertContains(page, reverse('reports:report_detail', args=[report.pk]))
                    self.assertContains(page, name)
        page = self.client.get(reverse(URL), {'site': self.sea.pk})
        for said in ('Overdue', 'Filed', 'Not due yet', 'Nothing to report', 'Still to do', 'Planned slaughter',
                     'before the reports-from date'):
            self.assertContains(page, said)

    def test_the_site_and_the_year_are_chosen_and_a_wrong_one_is_the_first(self):
        page = self.client.get(reverse(URL))
        self.assertEqual((page.context['site'], page.context['year']), (self.sea, 2026))              # Fjord before Hatchery
        page = self.client.get(reverse(URL), {'site': 'x', 'year': '1899'})
        self.assertEqual((page.context['site'], page.context['year']), (self.sea, 2026))
        self.assertEqual(self.client.get(reverse(URL), {'site': self.hatchery.pk}).context['site'], self.hatchery)

    def test_a_farm_without_a_site_is_told_so(self):
        with mock.patch.object(Site, 'objects', Site.objects.none()):
            self.assertContains(self.client.get(reverse(URL)), 'No site or facility to report for.')

    def test_the_reports_page_leads_to_it_with_the_site_chosen_there(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:report_list'), {'ui': look, 'site': self.hatchery.pk})
            self.assertContains(page, escape(f'{reverse(URL)}?site={self.hatchery.pk}'))

    def test_a_reader_may_open_and_not_start_and_nobody_else_sees_it(self):
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Reads reports', 'view_report'))
        item = self.item(self.of(self.sea, user=reader), BIOMASS, OCTOBER)
        self.assertEqual((item.state, item.url), ('due', ''))
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse(URL)).status_code, 200)
        self.client.force_login(get_user_model().objects.create_user('other', 'other@example.com', 'x'))
        self.assertEqual(self.client.get(reverse(URL)).status_code, 403)

    def test_one_read_for_the_page_however_many_reports_there_are(self):
        for kind, period in ((LICE, week(41)), (BIOMASS, OCTOBER), (CLEANER, OCTOBER)):
            self.frozen(kind, self.sea, period)
        with CaptureQueriesContext(connection) as few:
            self.of(self.sea)
        for number in (42, 43, 44):
            self.frozen(LICE, self.sea, week(number))
        with self.assertNumQueries(len(few)):
            found = self.of(self.sea)
        self.assertEqual(sum(item.state == 'filed' for item in found.items), 6)


class FingerprintsTests(SiteYearCase):
    """The database's hash of the rows a report reads is the one `fingerprint` takes: no filing made before it is flagged."""
    def test_of_every_kind_it_is_the_same(self):
        self.october()
        self.frozen(LICE, self.sea, week(44))
        event = HealthEvent.objects.create(site=self.sea, date=day(10, 20), kind='observation', findings='Lethargic')
        escaped = stock.record_escape(self.user, unit=self.k1, batch=self.first, day=day(10, 28), count=3, cause='other')
        reports = [self.report(LICE, week(44), site=self.hatchery), self.report(BIOMASS, OCTOBER, site=self.sea),
                   self.report(CLEANER, OCTOBER, site=self.sea), self.report(SMOLT, OCTOBER),
                   self.report(ReportKind.LAND_STOCK, Period(YEAR, date(2026, 1, 1))),
                   self.report(ReportKind.SLAUGHTER_PLANNED, week(44)),
                   self.report(ReportKind.SITE_IN_USE, occurred_on=day(9, 20)),
                   self.report(ReportKind.WELFARE, site=self.sea, health_event=event),
                   self.report(ReportKind.ESCAPE, escape_id=escaped.pk)]
        scopes = [compute.scope(report) for report in reports]
        with CaptureQueriesContext(connection) as log:
            found = compute.fingerprints(scopes)
        self.assertEqual(found, [compute.fingerprint(scope) for scope in scopes])
        self.assertEqual(sum('string_agg' in entry['sql'].lower() for entry in log), 1)
        self.assertEqual(compute.fingerprints([]), [])
        self.assertEqual(compute.fingerprints([[]]), [compute.fingerprint([])])

    def test_a_hash_the_database_writes_otherwise_flags_nothing(self):
        """What changed is said on the rows themselves (due.no_longer_match), never on the database's hash alone."""
        batch = self.stock(self.m1, 1000, '100', day(10, 5))
        report = self.frozen(LICE, self.sea, week(41))
        with mock.patch.object(compute, 'fingerprints', side_effect=lambda scopes: ['otherwise'] * len(scopes)):
            self.assertEqual(due.no_longer_match(TODAY), [])
            stock.record_mortality(self.user, unit=self.m1, batch=batch, day=day(10, 7), count=5, cause='unknown')
            self.assertEqual(due.no_longer_match(TODAY), [report])


class PresenceBetweenTests(SiteYearCase):
    def test_the_days_asked_about_have_the_answers_of_the_whole_ledger(self):
        self.october()
        units = [unit.pk for unit in (self.k1, self.k2, self.k3, self.m1)]
        whole = Presence.of_units(units)
        first, last = day(10, 8), day(10, 20)
        part = Presence.of_units(units, first, last)
        self.assertEqual(set(part.timelines), set(whole.timelines))
        for (unit, batch) in whole.timelines:
            for offset in range((last - first).days + 1):
                on = first + timedelta(days=offset)
                self.assertEqual((part.count_at_end(unit, batch, on), part.during(unit, batch, on), part.present(unit, batch, on)),
                                 (whole.count_at_end(unit, batch, on), whole.during(unit, batch, on),
                                  whole.present(unit, batch, on)), (unit, batch, on))


class StatesTests(SimpleTestCase):
    def test_every_state_has_its_words_and_a_chip(self):
        self.assertEqual(set(site_year.STATES), {'not_due', 'nothing', 'uncounted', 'due', 'draft', 'overdue', 'filed', 'changed',
                                                 'closed'})
