"""The units that wait for their lice count this week, named on Operations › Sea-lice counts (the owner's suggestions, C8;
farm/health/lice_due.py): the page said how many units had been counted, and only the weekly report, made after the week, which had
not. The day is the report's own (lakselusforskriften § 6): both read one rule."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of

from .. import withdrawal_gate
from ..health import lice_due
from ..models import Batch, HandlingPlanItem, SamplingPoint, Site, Species, WaterMeasurement
from ..stock import services as stock_services
from ..stock.dates import shown_date
from .helpers import make_facility, role
from .test_lice_weeks import LiceWeeksTestCase

WEEK = timedelta(days=7)


class WaitingTestCase(LiceWeeksTestCase):
    """T-01, T-02 and T-03 of Bergen, at sea, the last two with fish for 25 days, the first for 10."""

    def setUp(self):
        super().setUp()
        Species.objects.filter(pk=self.batch.species_id).update(official_code='SAL')
        for unit in (self.t2, self.t3):
            self.stock(unit=unit, count=1000, days_ago=25)
        self.monday = self.today - timedelta(days=self.today.weekday())
        self.sunday = self.monday + timedelta(days=6)

    def count_on(self, unit, day):
        return self.counted(unit, (self.today - day).days)

    def waits(self, **params):
        """[(unit, last counted, due, overdue)] as the page has them."""
        return [(row['waits'].unit.code, row['waits'].counted, row['waits'].by, row['waits'].overdue)
                for row in self.page(**params).context['waiting']]

    def water(self, value):
        point = SamplingPoint.objects.create(unit=self.t1, name='3 m', kind='depth', depth_m=Decimal(3))
        with withdrawal_gate.opened('test fixture: a water sample straight in the database'):
            WaterMeasurement.objects.create(point=point, measured_at=timezone.now(), source='manual', temperature_c=Decimal(value))


class WaitingTests(WaitingTestCase):
    def test_a_unit_waits_until_it_is_counted_and_its_day_is_seven_after_the_last_count(self):
        came = self.day(10)
        self.count_on(self.t2, self.monday - timedelta(days=1))             # Sunday: due this Sunday
        self.count_on(self.t3, self.monday - timedelta(days=9))             # a Saturday: due the Saturday before this week
        self.assertEqual(self.waits(), sorted([
            ('T-01', None, came + WEEK, came + WEEK < self.today),          # never counted: from the day the fish came
            ('T-03', self.monday - timedelta(days=9), self.monday - timedelta(days=2), True),
            ('T-02', self.monday - timedelta(days=1), self.sunday, False)], key=lambda row: (row[2], row[0])))
        for unit in (self.t1, self.t3):
            self.count_on(unit, self.today)
        self.assertEqual([row[0] for row in self.waits()], ['T-02'])

    def test_both_looks_name_them_with_the_way_to_record_the_count(self):
        self.count_on(self.t2, self.monday - timedelta(days=1))
        for unit in (self.t1, self.t3):
            self.count_on(unit, self.today)
        classic, new = self.page(ui='classic'), self.page(ui='next')
        self.assertContains(classic, 'Waiting for this week’s count')
        section = props_of(new.content.decode(), 'list-page')['sections'][1]                 # below the weekly averages
        [row] = section['rows']
        self.assertEqual((section['title'], row['cells']['unit']['text'], row['cells']['last']['text'], row['cells']['by']['text']),
                         ('Waiting for this week’s count', 'T-02', shown_date(self.monday - timedelta(days=1)),
                          shown_date(self.sunday)))
        record = f'{reverse("farm:lice_record")}?next='
        self.assertIn(f'unit={self.t2.pk}', row['actions'][0]['href'])
        self.assertTrue(row['actions'][0]['href'].startswith(record))
        self.assertContains(classic, f'unit={self.t2.pk}" data-modal')
        reader = get_user_model().objects.create_user('reader', password='x')
        reader.groups.add(role('Reads the counts', 'view_licecount', 'view_tank'))
        self.client.force_login(reader)
        [row] = props_of(self.page(ui='next').content.decode(), 'list-page')['sections'][1]['rows']
        self.assertEqual(row['actions'], [])
        self.assertNotContains(self.page(ui='classic'), 'Record count')

    def test_below_4_degrees_it_is_14_days_and_what_the_days_rest_on_is_said(self):
        for unit in (self.t1, self.t2, self.t3):
            self.count_on(unit, self.monday - timedelta(days=3))
        self.assertEqual([row[2] for row in self.waits()], [self.monday + timedelta(days=4)] * 3)
        self.assertContains(self.page(), 'no sea temperature at 3 m depth is recorded this week, and only below 4 °C is it every 14.')
        self.water('3.5')
        self.assertEqual(self.waits(), [])
        self.assertContains(self.page(), 'no unit waits for a count this week. Counted at least every 14 days (lakselusforskriften § 6), '
                                         'at this week’s 3.5 °C at 3 m depth.')

    def test_a_sites_filter_and_a_units_show_their_site_and_a_site_on_land_has_none(self):
        self.stock(unit=self.north_cage, count=500, days_ago=30)
        self.count_on(self.north_cage, self.day(20))
        every = [row[0] for row in self.waits()]
        self.assertEqual(sorted(every), ['M-01', 'T-01', 'T-02', 'T-03'])
        self.assertEqual([row[0] for row in self.waits(site=str(self.tromso.pk))], ['M-01'])
        self.assertEqual([row[0] for row in self.waits(unit=str(self.north_cage.pk))], ['M-01'])
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.LAND_BASED)
        self.assertEqual([row[0] for row in self.waits()], ['M-01'])

    def test_a_species_without_its_official_code_is_said_and_not_passed_over(self):
        Species.objects.filter(pk=self.batch.species_id).update(official_code='')
        self.assertEqual(self.waits(), [])
        said = ('whether T-01, T-02, T-03 wait for a count is not known, as the species of their fish has no official code')
        for look in ('classic', 'next'):
            self.assertContains(self.page(ui=look), said)

    def test_fish_taken_over_and_not_counted_since_are_named_as_not_known(self):
        owner = get_user_model().objects.create_user('owner', password='x')
        owner.groups.add(role('Platform owner', 'change_platformsettings'))
        stock_services.record_opening_balance(
            owner, species=self.batch.species, input_stage='smolt', origin='own_hatchery', stocked_on=self.day(300),
            day=self.today, year_class=self.day(300).year, document='Count sheet', lines=[(self.north_cage, 300, Decimal(400))])
        page = self.page(site='', unit='')
        [row] = [row['waits'] for row in page.context['waiting'] if row['waits'].unit == self.north_cage]
        self.assertEqual((row.by, row.counted, row.overdue), (None, None, False))       # a week from today is in the next one
        self.assertContains(page, 'whether one fell due in this week is not known here: check it.')

    def test_a_site_whose_every_fish_is_planned_for_slaughter_owes_none_and_says_so(self):
        facility = make_facility()
        for unit, fish in ((self.t1, 2000), (self.t2, 1000), (self.t3, 1000)):
            self.count_on(unit, self.monday - timedelta(days=1))
            HandlingPlanItem.objects.create(kind='harvest', date=self.sunday + timedelta(days=3), unit=unit, planned_count=fish,
                                            batch=Batch.objects.get(movements__unit=unit), facility=facility, created_by=self.user)
        self.assertEqual(self.waits(), [])
        self.assertContains(self.page(), 'Every fish of the site is planned for slaughter within 14 days of the day the count fell '
                                         'due: no count is needed (lakselusforskriften § 6).')


class OneRuleTests(WaitingTestCase):
    def test_the_page_and_the_weekly_report_name_the_same_units_and_days(self):
        from core import sealing
        from reports.compute import lice as report
        from reports.periods import WEEK as GRAIN, Period
        self.count_on(self.t2, self.monday - timedelta(days=1))
        self.count_on(self.t3, self.today)
        empty = SimpleNamespace(all=lambda: [])
        stub = SimpleNamespace(treatment_answers=empty, resistance_suspicions=empty, sensitivity_tests=empty)
        site = Site.objects.get(pk=self.bergen.pk)
        with sealing.system('test: the report as the system computes it'):
            found = report.compute(site, Period(GRAIN, self.monday), stub)
        [week] = lice_due.this_week([site])
        self.assertEqual([problem for problem in found.problems if 'was due a count' in problem], [
            f'{row.unit.code} held salmonids and was due a count by {shown_date(row.by)}: count it, or the site’s average is not of '
            'every cage.' for row in sorted(week.rows, key=lambda row: row.unit.code)])
        self.assertEqual([row.unit for row in week.rows], [self.t1, self.t2])
