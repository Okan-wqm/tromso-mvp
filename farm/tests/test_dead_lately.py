"""The dead of today and of the last 7 days beside each unit of Production units (the suggestions, A3): `read.deaths_lately`
and its words (`said.dead_said`), in both looks. The deaths are those a stay's own figure and the mortality round count, never
a second count: a cull, a sample, an escape and a recount are none. Fish that came inside the 7 days say over how many; a
day without a record is a dash, never 0; a unit whose last fish died does not merely read as empty."""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from core.island_props import props_of
from core.testing import CLOCK

from ..models import ProductionDepartment, Site, StockOperation
from ..stock import mortality_round, read, said, services
from .helpers import no_rise_judged
from .test_cleaner_fish import CleanerFishTestCase
from .test_production_units_next import MANIFEST
from .test_stock import StockTestCase, make_unit

DASH = '–'


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class DeadCase(StockTestCase):
    def setUp(self):
        super().setUp()
        no_rise_judged()

    def dead(self, *units):
        units = units or (self.t1,)
        found = read.deaths_lately(units, read.stock_of(units))
        return found.get(units[0].pk) if len(units) == 1 else found

    def rows(self, **query):
        """{look: {unit: its cell "Dead fish", its lines joined}} of Production units."""
        query = {'site': '', **query}
        new = self.client.get(reverse('farm:production_units'), {**query, 'ui': 'next'}).content.decode()
        cells = {row['cells']['unit']['text']: row['cells']['dead'] for row in props_of(new, 'list-page')['table']['rows']}
        found = {'next': {code: [cell['text'], *cell['sub']] for code, cell in cells.items()}, 'classic': {}}
        old = self.client.get(reverse('farm:production_units'), {**query, 'ui': 'classic'}).content.decode()
        place = [strip_tags(each).strip() for each in old[old.index('<thead>'):old.index('</thead>')].split('</th>')].index('Dead fish')
        for row in old[old.index('<tbody>'):old.index('</tbody>')].split('</tr>')[:-1]:
            cell = row.split('</td>')[place]
            first, *rest = cell[cell.index('<td'):].split('<span class="ui-sub is-words">')
            code = strip_tags(row[row.index('unit-code'):].split('>', 1)[1].split('</a>')[0]).strip()
            found['classic'][code] = [strip_tags(each).strip() for each in (first, *rest)]
        return found

    def assertSaid(self, unit, *lines, **query):
        for look, rows in self.rows(**query).items():
            with self.subTest(look=look):
                self.assertEqual(rows[unit.code], list(lines))


class DeadLatelyTests(DeadCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock()                          # 2,000 fish in T-01 for 10 days

    def test_today_the_week_and_each_day_of_it_in_both_looks(self):
        for days_ago, count in ((8, 50), (6, 2), (4, 5), (3, 8), (1, 15), (0, 12), (0, 8)):
            self.mortality(self.batch, count, days_ago)
        dead = self.dead()
        self.assertEqual(dead.days, (2, None, 5, 8, None, 15, 20))
        self.assertEqual((dead.total, dead.fish, dead.fish_today), (50, 1950, 1920))       # those of 8 days ago were gone before
        self.assertSaid(self.t1, '20 today, 1.04 %', '50 in 7 days, 2.56 %', f'day by day: 2 · {DASH} · 5 · 8 · {DASH} · 15 · 20')
        self.assertSaid(self.t2, DASH)                                                     # empty, and nothing recorded

    def test_they_are_the_deaths_the_round_and_the_stay_count(self):
        for days_ago, count in ((5, 4), (2, 9), (0, 3)):
            self.mortality(self.batch, count, days_ago)
        voided = self.mortality(self.batch, 100, 1)
        services.void(self.user, voided, 'entered twice')
        dead = self.dead()
        on = [read.deaths_on([self.t1.pk], self.day(ago)).get((self.t1.pk, self.batch.pk)) for ago in range(6, -1, -1)]
        self.assertEqual(dead.days, tuple(-sum(line.count_delta for line in lines) if lines else None for lines in on))
        [share] = read.stock_of([self.t1])[self.t1.pk].shares
        self.assertEqual(dead.total, share.deaths)

    def test_a_cull_a_sample_an_escape_and_a_recount_are_no_deaths(self):
        services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(3), count=20, reason='deformed')
        services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=10, reason='sampling')
        services.record_escape(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=40, cause='a hole in the net')
        services.record_count_correction(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count_delta=-30, reason='counted')
        self.assertSaid(self.t1, 'none recorded in 7 days')
        self.mortality(self.batch, 1, 0)
        dead = self.dead()
        # the culled, the sampled and the escaped were there in those days; what the recount took off never was
        self.assertEqual((dead.total, dead.fish, dead.fish_today), (1, 1970, 1900))

    def test_none_recorded_is_never_said_as_none_dead(self):
        self.assertSaid(self.t1, 'none recorded in 7 days')
        self.mortality(self.batch, 6, 2)
        self.assertSaid(self.t1, 'none recorded today', '6 in 7 days, 0.30 %', 'day by day: ' + ' · '.join([DASH] * 4 + ['6'] + [DASH] * 2))

    def test_a_share_too_small_for_two_decimals_is_not_said_as_0(self):
        self.stock(unit=self.t2, count=50000, weight='1')
        batch = read.stock_of([self.t2])[self.t2.pk].shares[0].batch
        self.mortality(batch, 2, 0, unit=self.t2)
        self.assertSaid(self.t2, '2 today, under 0.01 %', '2 in 7 days, under 0.01 %', 'day by day: ' + ' · '.join([DASH] * 6 + ['2']))


class CountBeginsInsideTests(DeadCase):
    def test_fish_stocked_three_days_ago_say_over_how_many_days(self):
        batch = self.stock(days_ago=3)
        self.assertSaid(self.t1, 'none recorded in 4 days')
        self.mortality(batch, 10, 2)
        self.assertSaid(self.t1, 'none recorded today', '10 in 4 days, 0.50 %', f'day by day: {DASH} · 10 · {DASH} · {DASH}')

    def test_the_day_they_come(self):
        batch = self.stock(days_ago=0)
        self.mortality(batch, 4, 0)
        self.assertSaid(self.t1, '4 today, 0.20 %', '4 in 1 day, 0.20 %')

    def test_the_dead_of_the_fish_before_them_are_not_theirs(self):
        """A tank emptied and stocked again on one day: what died there before, that day too, was not of these fish."""
        before = self.stock(count=500)
        self.mortality(before, 30, 5)
        self.mortality(before, 70, 3)
        services.record_transfer(self.user, source=self.t1, batch=before, day=self.day(3), legs=[(self.t2, 400)], reason='density')
        after = self.stock(days_ago=3)
        self.mortality(after, 6, 3)
        dead = self.dead()
        self.assertEqual((dead.days, dead.fish), ((6, None, None, None), 2000))
        [share] = read.stock_of([self.t1])[self.t1.pk].shares
        self.assertEqual(dead.total, share.deaths)

    def test_fish_taken_over_are_counted_from_the_takeover(self):
        """Their stocking was months ago; what died before the takeover is not in the book, so the week is not whole."""
        self.user.user_permissions.add(*_permission(services.OPENING_PERM))
        user = type(self.user).objects.get(pk=self.user.pk)
        services.record_opening_balance(
            user, species=self.salmon, input_stage='smolt', origin='purchased', supplier=self.supplier, stocked_on=self.day(200),
            day=self.day(2), lines=[(self.t1, 1000, Decimal('900'))], year_class=self.day(200).year, document='the count of the seller')
        self.assertSaid(self.t1, 'none recorded in 3 days')

    def test_fish_moved_on_take_their_dead_with_them_no_further_than_their_days_here(self):
        batch = self.stock()
        self.mortality(batch, 30, 4)
        services.record_transfer(self.user, source=self.t1, batch=batch, day=self.day(2), legs=[(self.t2, 1970)], reason='density')
        self.mortality(batch, 5, 1, unit=self.t2)
        self.assertEqual(self.dead(self.t2).days, (None, 5, None))
        # and T-01, empty since, still says what died in it these days, of all the fish it held
        self.assertSaid(self.t1, 'none recorded today', '30 in 7 days, 1.50 %', 'day by day: ' + ' · '.join([DASH] * 2 + ['30'] + [DASH] * 4))


class EmptiedTests(DeadCase):
    def test_a_unit_whose_last_fish_died_does_not_only_read_as_empty(self):
        batch = self.stock(count=300)
        self.mortality(batch, 100, 1)
        self.mortality(batch, 200, 0)
        self.assertSaid(self.t1, '200 today, 100.00 %', '300 in 7 days, 100.00 %', 'day by day: ' + ' · '.join([DASH] * 5 + ['100', '200']))

    def test_a_batch_that_died_out_beside_another_is_counted(self):
        first, second = self.stock(count=300), self.stock(count=700)
        self.mortality(first, 300, 1)
        dead = self.dead()
        self.assertEqual((dead.total, dead.fish, dead.fish_today), (300, 1000, 700))
        self.assertEqual([share.batch for share in read.stock_of([self.t1])[self.t1.pk].shares], [second])


class OwnDayTests(DeadCase):
    def test_each_unit_counts_on_its_own_sites_days(self):
        """At 23:30 UTC the site on Kiritimati is a day ahead: what died on its today is today's there, and not ahead of time."""
        east = Site.objects.create(name='Øst', code='OST', timezone='Pacific/Kiritimati')
        unit = make_unit('O-01', ProductionDepartment.objects.create(site=east, name='Hall', code='OH'))
        moment = datetime.combine(self.today, time(23, 30), tzinfo=timezone.utc)
        with mock.patch(CLOCK, return_value=moment):
            self.today = services.local_today(self.t1)
            there = services.local_today(unit)
            self.assertEqual(there, self.today + timedelta(days=1))
            here, far = self.stock(), self.stock(unit=unit)
            self.mortality(here, 7, 0)
            self.mortality(far, 9, -1, unit=unit)
            self.mortality(far, 2, 5, unit=unit)               # the first of its 7 days
            self.mortality(far, 90, 6, unit=unit)              # the day before them
            found = self.dead(self.t1, unit)
        self.assertEqual(found[self.t1.pk].days, (*[None] * 6, 7))
        self.assertEqual(found[unit.pk].days, (2, *[None] * 5, 9))


class CleanerFishTests(CleanerFishTestCase, DeadCase):
    def test_the_cleaner_fish_beside_the_salmon_are_said_apart(self):
        self.mortality(self.salmon_batch, 10, 0, unit=self.cage)
        self.assertSaid(self.cage, '10 today, 0.50 %', '10 in 7 days, 0.50 %', 'day by day: ' + ' · '.join([DASH] * 6 + ['10']))
        self.mortality(self.lump_batch, 200, 1, unit=self.cage)
        self.mortality(self.lump_batch, 300, 0, unit=self.cage)
        self.assertSaid(self.cage, '10 today, 0.50 %', '10 in 7 days, 0.50 %', 'day by day: ' + ' · '.join([DASH] * 6 + ['10']),
                        'Cleaner fish: 300 today, 3.06 %, 500 in 7 days, 5.00 %')


class CostTests(DeadCase):
    def asked(self, units):
        stock = read.stock_of(units)
        with CaptureQueriesContext(connection) as asked:
            read.deaths_lately(units, stock)
        return len(asked)

    def test_two_statements_however_many_units(self):
        units = [self.t1, *(make_unit(f'T-{number}', self.hall) for number in range(10, 22))]
        for unit in units:
            self.mortality(self.stock(unit=unit, count=100), 3, 1, unit=unit)
        # the dead, and the rounds that found none (farm/stock/looked.py)
        self.assertEqual((self.asked(units[:1]), self.asked(units)), (2, 2))
        self.assertEqual(self.asked([]), 0)


class OneRuleTests(DeadCase):
    def test_what_counts_as_dead_is_written_once(self):
        """The round lists, the save compares and the list sums by `read.DIED`: none of them says the kind itself."""
        import inspect
        for reader in (read.deaths_on, read.deaths_lately, read._dead, mortality_round, said.dead_said):
            self.assertNotIn('MovementKind.MORTALITY', inspect.getsource(reader))
        self.assertFalse(StockOperation.objects.exists())


def _permission(name):
    from django.contrib.auth.models import Permission
    app, codename = name.split('.')
    return Permission.objects.filter(content_type__app_label=app, codename=codename)
