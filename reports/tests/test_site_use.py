"""A land site of food fish or broodstock tells Fiskeridirektoratet when it is taken into use and when it is emptied (§ 44a): the
due list reads both from the stock (12a-G8), from the site's reports-from date on, a stay of fish at a time."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from farm.models import Site
from farm.stock import services as stock
from farm.tests.helpers import role

from .. import due
from ..kinds import ReportKind
from ..models import Report
from .helpers import day
from .test_due import TODAY, DueTestCase, filed

USE, EMPTIED = ReportKind.SITE_IN_USE, ReportKind.SITE_EMPTIED


class SiteUseTests(DueTestCase):
    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.hatchery.pk).update(production_form=Site.ProductionForm.MATFISK)
        self.hatchery.refresh_from_db()

    def owed(self):
        return [(row.kind, row.occurred_on, row.overdue) for row in due.due(TODAY).rows if row.kind in (USE, EMPTIED)]

    def leave(self, unit, batch, on, count):
        stock.record_harvest(self.user, unit=unit, batch=batch, day=on, count=count, measured_weight_kg=Decimal(count),
                             facility=self.facility)

    def test_the_first_fish_and_the_last_are_owed_once_a_stay(self):
        batch = self.stock(self.k1, 1000, '900', day(9, 10))
        second = self.stock(self.k1, 1000, '900', day(9, 12))                                   # a second delivery: the same stay
        self.assertEqual(self.owed(), [(USE, day(9, 10), True)])
        other = self.stock(self.k2, 500, '900', day(9, 14))
        self.leave(self.k2, other, day(10, 1), 500)                                      # one unit empty, the site is not
        self.leave(self.k1, batch, day(10, 10), 1000)
        self.leave(self.k1, second, day(10, 10), 1000)
        self.assertEqual(self.owed(), [(EMPTIED, day(10, 10), True), (USE, day(9, 10), True)])
        self.stock(self.k1, 100, '900', TODAY)                                           # in use again, today: not late yet
        self.assertEqual(self.owed(), [(EMPTIED, day(10, 10), True), (USE, day(9, 10), True), (USE, TODAY, False)])

    def test_a_notice_of_the_stay_ends_the_duty_and_the_start_link_gives_the_day(self):
        batch = self.stock(self.k1, 1000, '900', day(9, 10))
        row, = [row for row in due.due(TODAY).rows if row.kind == USE]
        self.assertEqual(row.start_query, {'kind': 'site_in_use', 'site': self.hatchery.pk, 'occurred_on': '2026-09-10'})
        form = self.client.get(reverse('reports:report_create'), row.start_query).context['form']
        self.assertEqual(form.initial['occurred_on'], day(9, 10))
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('reports:report_list'), {'ui': look, 'kind': 'site_in_use'}), '10.09.2026')
        draft = self.report(USE, site=self.hatchery, occurred_on=day(9, 10))
        row, = [row for row in due.due(TODAY).rows if row.kind == USE]
        self.assertEqual(row.report, draft)
        Report.objects.filter(pk=draft.pk).delete()
        filed(USE, self.hatchery, occurred_on=day(9, 11), submitted_by=self.user, created_by=self.user, updated_by=self.user)
        self.assertEqual(self.owed(), [])
        self.leave(self.k1, batch, day(10, 10), 1000)
        self.assertEqual(self.owed(), [(EMPTIED, day(10, 10), True)])

    def test_only_from_the_reports_from_date_and_only_where_the_rule_binds(self):
        batch = self.stock(self.k1, 1000, '900', day(8, 20))                             # before 1 September
        self.stock(self.m1, 1000, '900', day(10, 5))                                     # at sea: the monthly biomass
        self.assertEqual(self.owed(), [])
        self.leave(self.k1, batch, day(10, 10), 1000)
        self.assertEqual(self.owed(), [(EMPTIED, day(10, 10), True)])
        Site.objects.filter(pk=self.hatchery.pk).update(production_form=Site.ProductionForm.SETTEFISK)
        self.assertEqual(self.owed(), [])

    def test_fish_the_farm_already_had_take_no_site_into_use(self):
        owner = get_user_model().objects.create_user('eier', 'eier@example.com', 'x')
        owner.groups.add(role('Platform owner', 'change_platformsettings'))
        stock.record_opening_balance(owner, species=self.salmon, input_stage='smolt', origin='own_hatchery', day=day(10, 1),
                                     stocked_on=date(2025, 4, 1), year_class=2025, document='Count sheet',
                                     lines=[(self.k1, 3000, Decimal(400))])
        self.assertEqual(self.owed(), [])
        line, = [line for line in due.due(TODAY).lines_of(USE) if line.place == self.hatchery]
        self.assertEqual(line.reason, 'no fish came to the empty site without a filed notice since 01.09.2026')
