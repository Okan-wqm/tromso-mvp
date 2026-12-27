"""Which fish a lice count is of (reports/compute/lice.py `_stays`, `_coverage`; lakselusforskriften § 6): the next count of a
cage is reckoned from the fish that are in it. A cage emptied and restocked starts again (HRP-1), and fish taken over with an
opening balance are due their first count here 7 days after the takeover (HRP-V1), which is every cage of a site that starts
using the platform."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model

from farm.models import Batch
from farm.stock import read, services as stock_services
from farm.tests.helpers import make_species, role
from farm.tests.test_stock import make_unit

from ..models import Report
from ..periods import WEEK, Period
from .helpers import day
from .test_lice import COLD, WARM, LiceTestCase

W41, W42, W43, W44, W45, W46 = (Period(WEEK, date(2026, *monday)) for monday in (
    (10, 5), (10, 12), (10, 19), (10, 26), (11, 2), (11, 9)))
NONE_DUE = 'No count fell due in the week: it is filed with the temperature and without counts.'
NONE_KNOWN = 'By the records here no count fell due in the week: it is filed with the temperature and without counts.'


def due_by(unit, on):
    return f'{unit} held salmonids and was due a count by {on}: count it, or the site’s average is not of every cage.'


def taken_over(unit, on):
    return (f'The fish in {unit} were taken over on {on} (an opening balance) and have not been counted since. Counts taken '
            'before that day are not in the system, so whether one fell due in this week is not known here: check it.')


class StaysTestCase(LiceTestCase):
    def week(self, period, temperature=WARM):
        """(the problems, the warnings) of the report of `period`."""
        report = Report.objects.filter(kind='sea_lice', site=self.sea, period_start=period.start).first() or self.report(
            Report.Kind.SEA_LICE, period, site=self.sea)
        found = self.result(temperature, report)
        return found.problems, found.warnings

    def counted(self, unit, *days):
        for month, number in days:
            self.count(unit, month, number)

    def emptied(self, unit, on, count):
        batch = Batch.objects.filter(movements__unit=unit).distinct().get()
        stock_services.record_harvest(self.user, unit=unit, batch=batch, day=on, count=count,
                                      measured_weight_kg=Decimal(900), facility=self.facility)


class RestockedCageTests(StaysTestCase):
    def test_new_fish_are_due_their_first_count_7_days_after_they_came(self):
        self.counted(self.m2, (10, 5), (10, 12), (10, 19), (10, 26), (11, 2))
        self.counted(self.m1, (10, 5))
        self.emptied(self.m1, day(10, 7), 5000)
        self.stock(self.m1, 4000, '150', day(10, 14))
        self.assertEqual(self.week(W41), ([], []))
        self.assertEqual(self.week(W42), ([], []))                          # no fish on the 12th, the old count's day
        for period in (W43, W44, W45):                                      # every week until they are counted
            with self.subTest(period.key):
                self.assertEqual(self.week(period), ([due_by('M-01', '21.10.2026')], []))
        self.counted(self.m1, (10, 21))
        self.assertEqual(self.week(W43), ([], []))
        self.assertEqual(self.week(W44), ([due_by('M-01', '28.10.2026')], []))

    def test_the_same_after_the_fish_were_moved_out(self):
        third = make_unit('M-03', self.bay, regulatory_unit_id='3')
        self.counted(self.m1, (10, 12))
        self.counted(self.m2, (10, 26))
        batch = Batch.objects.filter(movements__unit=self.m1).distinct().get()
        stock_services.record_transfer(self.user, source=self.m1, batch=batch, day=day(10, 14), legs=[(third, 5000)],
                                       reason='density')
        self.stock(self.m1, 4000, '150', day(10, 20))
        self.assertEqual(self.week(W44)[0], [due_by('M-01', '27.10.2026'), due_by('M-03', '21.10.2026')])

    def test_a_whole_site_restocked_and_never_counted_is_not_a_week_without_a_count_due(self):
        for unit, count in ((self.m1, 5000), (self.m2, 3000)):
            self.counted(unit, (10, 5))
            self.emptied(unit, day(10, 7), count)
            self.stock(unit, 4000, '150', day(10, 14))
        problems, warnings = self.week(W44)
        self.assertEqual(problems, [due_by('M-01', '21.10.2026'), due_by('M-02', '21.10.2026')])
        self.assertNotIn(NONE_DUE, warnings)
        self.assertEqual(self.week(W42), ([], [NONE_DUE]))                 # the new fish came in it

    def test_a_cage_restocked_in_the_week_is_not_blamed_for_the_fish_that_left(self):
        self.counted(self.m1, (10, 2))                                     # due again on the 9th; out on the 12th
        self.counted(self.m2, (10, 20), (10, 27))
        self.emptied(self.m1, day(10, 12), 5000)
        self.stock(self.m1, 4000, '150', day(10, 31))
        self.assertEqual(self.week(W44), ([], []))
        self.counted(self.m2, (11, 3), (11, 10))
        self.assertEqual(self.week(W45), ([due_by('M-01', '07.11.2026')], []))

    def test_two_stocks_in_one_week_each_have_their_own_day(self):
        self.counted(self.m1, (10, 20))                                    # due on the 27th, out uncounted on the 29th
        self.counted(self.m2, (10, 20), (10, 27), (11, 3))
        self.emptied(self.m1, day(10, 29), 5000)
        self.stock(self.m1, 4000, '150', day(10, 31))
        self.assertEqual(self.week(W44)[0], [due_by('M-01', '27.10.2026')])
        self.assertEqual(self.week(W45)[0], [due_by('M-01', '07.11.2026')])     # the new fish's day, not the 27th

    def test_the_gap_between_two_counts_is_of_the_same_fish(self):
        self.counted(self.m1, (10, 5))
        self.counted(self.m2, (10, 20), (10, 27))
        self.emptied(self.m1, day(10, 7), 5000)
        self.stock(self.m1, 4000, '150', day(10, 25))
        self.counted(self.m1, (10, 28))
        self.assertEqual(self.week(W44), ([], []))

    def test_the_gap_is_to_the_first_count_of_the_week(self):
        self.counted(self.m1, (10, 20), (10, 27), (10, 30))                # 7 days, then 3: never more than 7
        self.counted(self.m2, (10, 20), (10, 27))
        self.assertEqual(self.week(W44), ([], []))

    def test_fish_that_replace_others_on_one_day_start_again_and_the_count_of_that_day_is_the_old_ones(self):
        self.counted(self.m1, (10, 15), (10, 22))
        self.counted(self.m2, (10, 22), (10, 29))
        self.emptied(self.m1, day(10, 22), 5000)
        self.stock(self.m1, 4000, '150', day(10, 22))
        self.assertEqual(self.week(W43), ([], []))
        self.assertEqual(self.week(W44), ([due_by('M-01', '29.10.2026')], []))

    def test_a_cage_topped_up_with_other_fish_goes_on_from_its_last_count(self):
        self.counted(self.m1, (10, 20))
        self.counted(self.m2, (10, 27))
        self.stock(self.m1, 100, '150', day(10, 24))
        self.assertEqual(self.week(W44)[0], [due_by('M-01', '27.10.2026')])

    def test_new_fish_below_4_degrees_are_due_after_14_days(self):
        self.counted(self.m1, (10, 5))
        self.counted(self.m2, (10, 20))
        self.emptied(self.m1, day(10, 7), 5000)
        self.stock(self.m1, 4000, '150', day(10, 14))
        self.assertEqual(self.week(W43, COLD)[0], [])
        self.assertEqual(self.week(W44, COLD)[0], [due_by('M-01', '28.10.2026')])


class TakenOverTests(StaysTestCase):
    def setUp(self):
        super().setUp()
        owner = get_user_model().objects.create_user('eier', 'eier@example.com', 'x')
        owner.groups.add(role('Platform owner', 'change_platformsettings'))
        self.m3 = make_unit('M-03', self.bay, regulatory_unit_id='3')
        stock_services.record_opening_balance(
            owner, species=self.salmon, input_stage='smolt', origin='own_hatchery', stocked_on=date(2025, 4, 1),
            day=day(10, 10), year_class=2025, document='Count sheet', lines=[(self.m3, 3000, Decimal(400))])
        for unit in (self.m1, self.m2):
            self.counted(unit, (10, 5), (10, 12), (10, 19), (10, 26), (11, 2))

    def test_they_are_due_their_first_count_here_7_days_after_the_takeover(self):
        self.assertEqual(self.week(W41), ([], [taken_over('M-03', '10.10.2026')]))
        for period in (W42, W43, W44, W45):
            with self.subTest(period.key):
                self.assertEqual(self.week(period), ([due_by('M-03', '17.10.2026')], []))
        self.counted(self.m3, (10, 16))
        self.assertEqual(self.week(W42), ([], []))
        self.assertEqual(self.week(W41), ([], [taken_over('M-03', '10.10.2026')]))        # what was before is still not known
        self.assertEqual(self.week(W43)[0], [due_by('M-03', '23.10.2026')])

    def test_a_site_taken_over_never_says_flatly_that_no_count_fell_due(self):
        for unit, count in ((self.m1, 5000), (self.m2, 3000)):
            self.emptied(unit, day(11, 3), count)
        # the sea site's only fish now came with the takeover of 10 November
        owner = get_user_model().objects.get(username='eier')
        self.emptied(self.m3, day(11, 3), 3000)
        stock_services.record_opening_balance(
            owner, species=self.salmon, input_stage='smolt', origin='own_hatchery', stocked_on=date(2025, 4, 1),
            day=day(11, 10), year_class=2025, document='Count sheet', lines=[(self.m1, 3000, Decimal(400))])
        self.assertEqual(self.week(W46), ([], [taken_over('M-01', '10.11.2026'), NONE_KNOWN]))


class StaysOfAUnitTests(LiceTestCase):
    """farm.stock.read.Presence.stays, by hand."""

    def test_a_break_is_a_day_without_them_or_a_full_change(self):
        a, b = object(), object()
        presence = read.Presence([
            ('u', a, day(10, 1), 100), ('u', a, day(10, 5), -100),                 # 1 to 4 October
            ('u', a, day(10, 8), 50), ('u', b, day(10, 9), 10), ('u', a, day(10, 12), -50),      # b stays when a leaves
            ('u', b, day(10, 15), -10), ('u', a, day(10, 15), 20),                 # b out and a in on one day
            ('u', a, day(10, 20), 5), ('u', a, day(10, 20), -5),
            ('v', a, day(10, 2), 7), ('v', a, day(10, 2), -7)])                    # in and out on one day: no stay
        self.assertEqual(presence.stays('u', [a, b]), [
            (day(10, 1), day(10, 4)), (day(10, 8), day(10, 14)), (day(10, 15), None)])
        self.assertEqual(presence.stays('u', [b]), [(day(10, 9), day(10, 14))])
        self.assertEqual((presence.stays('v', [a]), presence.stays('w', [a]), presence.stays('u', [])), ([], [], []))

    def test_cleaner_fish_that_stay_behind_do_not_carry_the_stay_on(self):
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', local_name='Rognkjeks', freshwater=False,
                            official_code='LUM', cleaner_fish_type='lumpfish')
        stock_services.record_input(self.user, species=lump, input_stage='fry', origin='own_hatchery', day=day(10, 1),
                                    lines=[(self.m1, 2000, Decimal(50))])
        salmon = Batch.objects.filter(movements__unit=self.m1, species=self.salmon).distinct().get()
        self.count(self.m1, 10, 5)
        self.count(self.m2, 10, 20)
        self.count(self.m2, 10, 27)
        stock_services.record_harvest(self.user, unit=self.m1, batch=salmon, day=day(10, 7), count=5000,
                                      measured_weight_kg=Decimal(900), facility=self.facility)
        self.stock(self.m1, 4000, '150', day(10, 20))
        self.assertEqual(self.result().problems, [due_by('M-01', '27.10.2026')])
