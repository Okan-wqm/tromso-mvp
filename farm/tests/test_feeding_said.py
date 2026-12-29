"""What the feeding pages say, held to what the ration and the conversion are worked out from: the two columns an SFR lies
between (FED-8), why there is no FCR yet (FED-9), an SFR as it was entered (FED-12), the days an estimate is incomplete for
(8-G7), a row that ended and is opened again (FED-7), and the farm's own limits (Platform settings)."""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils.html import strip_tags

from core import platform
from core.island_props import props_of
from core.models import PlatformSettings
from core.testing import platform_settings_data

from ..feeding import read
from ..feeding.projection import blind_said
from ..feeding.ration import Cell
from ..feeding.read import UNWEIGHED, WEIGHED_ONCE
from ..handling import check
from ..models import ProtocolAssignment, TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint
from ..stock import read as stock_read, services as stock_services
from ..stock.dates import shown_date
from .helpers import role
from .test_feeding import FeedingTestCase
from .test_protocols import ProtocolTestCase, band, policy, protocol, temperature

D = Decimal
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


def said_by(response):
    return re.sub(r'\s+', ' ', strip_tags(response.content.decode()))


class TheTwoColumnsTests(SimpleTestCase):
    """By hand: bands of 0-60 g (1.85 % at 12 °C, 2.10 % at 14 °C; its middle 30 g) and 60-120 g (1.40, 1.65; 90 g), smooth.
    At 50 g, a third of the way: 1.70 % at 12 °C and 1.95 % at 14 °C; at 13 °C 1.825 %."""

    def basis(self, between, at='13'):
        from ..feeding.ration import Table
        table = Table(protocol(between=between), (band(0, 60, table=((12, '1.85'), (14, '2.10')), pk=0),
                                                  band(60, 120, table=((12, '1.40'), (14, '1.65')), pk=1)))
        return policy(tables={'P': table}, temp=temperature(at)).basis('T1', 'B1', date(2026, 10, 5), D(50))

    def test_the_columns_said_are_those_the_value_lies_between(self):
        for between, low, high, value in (('smooth', '1.70', '1.95', '1.825'), ('step', '1.85', '2.10', '1.975')):
            with self.subTest(between=between):
                basis = self.basis(between)
                self.assertEqual((basis.sfr.value, basis.sfr_columns),
                                 (D(value), (Cell(D(12), D(low)), Cell(D(14), D(high)))))
                self.assertEqual((D(low) + D(high)) / 2, D(value))

    def test_a_value_of_one_column_has_no_two(self):
        self.assertIsNone(self.basis('smooth', at='12').sfr_columns)


class TheDaysOfAnIncompleteEstimateTests(SimpleTestCase):
    def test_its_days_are_said_where_their_count_is(self):
        days = [date(2026, 12, day) for day in (5, 1, 2, 3, 4)]
        self.assertEqual(blind_said(2, on=days[:2]),
                         'Estimate incomplete: 2 feeding days without an expected FCR (01.12.2026, 05.12.2026)')
        self.assertEqual(blind_said(5, on=days), 'Estimate incomplete: 5 feeding days without an expected FCR '
                                                 '(01.12.2026, 02.12.2026, 03.12.2026 and 2 more)')
        self.assertEqual(blind_said(5, False, days), 'Estimate incomplete: feeding days without an expected FCR')
        self.assertEqual(blind_said(0), '')


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class ThePagesTests(ProtocolTestCase):
    def smooth(self):
        found = self.make_protocol(bands=((0, 60, None), (60, 120, None)), sfr=(('1.85', '2.10'), ('1.40', '1.65')),
                                   between='smooth')
        self.assign(found, unit=self.t1)
        self.water('13', unit=self.t1)

    def test_the_board_says_the_two_columns_in_both_looks(self):
        self.smooth()
        page = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'}).content.decode()
        self.assertIn('title="1.70 % at 12.0 °C, 1.95 % at 14.0 °C"', page)
        board = props_of(self.client.get(reverse('farm:meal_board'), {'ui': 'next'}).content.decode(), 'list-page')
        self.assertIn("'1.70 % at 12.0 °C, 1.95 % at 14.0 °C'", str(board['table']['rows']))

    def test_an_sfr_of_three_decimals_is_shown_as_entered(self):
        table = self.make_protocol(bands=((0, None, None),), sfr=(('2.105', '1.60'),))
        self.assign(table, unit=self.t1)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('farm:feedingprotocol_edit', args=[table.pk]), {'ui': look}).content.decode()
                self.assertNotIn('2.11 %', page)
                self.assertIn('1.60 %', page)
        entered = said_by(self.client.get(reverse('farm:feedingprotocol_edit', args=[table.pk]), {'ui': 'classic'}))
        self.assertIn('2.105 %', entered[:entered.index('Values used')])

    def test_an_estimate_names_its_blind_days(self):
        table = self.make_protocol()
        self.assign(table, unit=self.t1, days_ago=10)
        for days_ago in (15, 14):                                    # fed before a table was in force
            self.record(kilos='5', days_ago=days_ago)
        said = (f'Estimate incomplete: 2 feeding days without an expected FCR ({shown_date(self.day(15))}, '
                f'{shown_date(self.day(14))})')
        self.assertIn(said, said_by(self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})))
        self.assertIn(said, said_by(self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})))
        self.assertIn(said, self.client.get(reverse('farm:meal_board'), {'ui': 'next'}).content.decode())


class WhyNoConversionTests(FeedingTestCase):
    def test_fish_weighed_once_since_they_were_moved_in_wait_for_the_next_weighing(self):
        stock_services.record_transfer(
            self.user, source=self.t1, batch=self.batch, day=self.day(10), legs=[(self.t2, 10000)], reason='split', ack=True,
            size_mix_ack=True, handling_ack=check.assess('transport', self.t1, self.day(10), self.batch).fingerprint or None)
        self.record(kilos='10', days_ago=8, unit=self.t2)
        why = lambda: read.figures(stock_read.stock_of([self.t2]))[self.t2.pk].conversion.why_no_biological
        self.assertEqual(why(), UNWEIGHED)
        stock_services.record_weighing(self.user, unit=self.t2, batch=self.batch, day=self.day(6), avg_weight_g=D(52))
        self.assertEqual(why(), WEIGHED_ONCE)
        drawer = said_by(self.client.get(reverse('farm:production_units'), {'unit': self.t2.pk, 'ui': 'classic'}))
        self.assertIn(f'{self.batch.code}: weighed once since it came in, the FCR starts at the next weighing', drawer)
        self.assertNotIn('not weighed since it came in', drawer)
        self.record(kilos='10', days_ago=5, unit=self.t2)
        stock_services.record_weighing(self.user, unit=self.t2, batch=self.batch, day=self.day(1), avg_weight_g=D(53))
        self.assertEqual(why(), '')


class ARowOpenedAgainTests(ProtocolTestCase):
    """FED-7: the days a row gains by a later last day are asked what a new row's are."""

    def reopen(self, name, row, until=''):
        answer = self.client.post(reverse(f'farm:{name}_edit', args=[row.pk]),
                                  {'version': row.version, 'valid_until': until, 'notes': ''})
        row.refresh_from_db()
        return answer

    def profile(self, name, status='active'):
        found = TemperatureProfile.objects.create(name=name, species=self.salmon, status=status)
        TemperatureProfilePoint.objects.create(profile=found, weight_g=D(0), temperature_c=D(12))
        return found

    def test_a_row_that_ended_before_the_window_stays_ended(self):
        window = platform.correction_window_days()
        table, profile = self.make_protocol(), self.profile('Hall')
        rows = {'protocolassignment': self.assign(table, unit=self.t2, days_ago=60, until=self.day(window + 2)),
                'temperatureprofileassignment': TemperatureProfileAssignment.objects.create(
                    profile=profile, unit=self.t2, valid_from=self.day(60), valid_until=self.day(window + 2))}
        self.user.groups.add(role('Profile keeper', 'view_temperatureprofileassignment', 'change_temperatureprofileassignment'))
        for name, row in rows.items():
            for until in ('', self.today.isoformat()):
                with self.subTest(row=name, until=until):
                    answer = self.reopen(name, row, until)
                    self.assertIn(f'A row that ended more than {window} days ago is not opened again',
                                  answer.context['form'].errors['valid_until'][0])
                    self.assertEqual(row.valid_until, self.day(window + 2))

    def test_one_that_ended_on_the_windows_edge_or_yesterday_is_opened_again(self):
        for days_ago in (platform.correction_window_days() + 1, 1):
            with self.subTest(ended=days_ago):
                row = self.assign(self.make_protocol(name=f'Table {days_ago}'), unit=self.t2, days_ago=60, until=self.day(days_ago))
                self.reopen('protocolassignment', row)
                self.assertIsNone(row.valid_until)
                ProtocolAssignment.objects.filter(pk=row.pk).update(is_deleted=True)

    def test_a_retired_tables_row_is_not_opened_again_but_ends_sooner(self):
        table = self.make_protocol()
        row = self.assign(table, unit=self.t2, days_ago=20, until=self.day(3))
        type(table).objects.filter(pk=table.pk).update(status='retired')
        answer = self.reopen('protocolassignment', row)
        self.assertIn('Only an active protocol can be assigned', str(answer.context['form'].errors))
        self.assertEqual(row.valid_until, self.day(3))


class TheFarmsLimitsTests(ProtocolTestCase):
    def test_the_defaults_are_the_values_in_force_before(self):
        self.assertEqual((platform.feeding_ack_percent(), platform.weigh_days()), (10, (14, 28)))

    def test_the_share_of_the_biomass_that_is_asked_again_is_the_farms(self):
        """500 kg of fish: 60 kg is 12 %."""
        self.assertIn('high_rate_ack', self.refused(self.record, kilos='60', days_ago=1))
        PlatformSettings.objects.update(feeding_ack_percent=12)
        self.assertFalse(self.record(kilos='60', days_ago=1).high_rate_ack)
        PlatformSettings.objects.update(feeding_ack_percent=5)
        self.assertIn('more than 5 % a day is unusual', self.refused(self.record, kilos='26', days_ago=2)['high_rate_ack'][0])

    def test_the_boards_weigh_soon_and_weigh_now_follow_the_farms_days(self):
        """Weighed when stocked, 20 days ago."""
        def chip():
            return re.findall(r'Weigh (?:soon|now)', said_by(self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})))
        self.assertEqual(chip(), ['Weigh soon'])
        PlatformSettings.objects.update(weigh_soon_days=5, weigh_now_days=19)
        self.assertEqual(chip(), ['Weigh now'])
        PlatformSettings.objects.update(weigh_soon_days=20, weigh_now_days=40)
        self.assertEqual(chip(), [])

    def test_the_database_and_the_form_hold_their_bounds_and_their_order(self):
        for values in ({'feeding_ack_percent': 0}, {'feeding_ack_percent': 101}, {'weigh_soon_days': 0},
                       {'weigh_now_days': 366}, {'weigh_soon_days': 28}, {'weigh_now_days': 14}):
            with self.subTest(**values), self.assertRaises(IntegrityError), transaction.atomic():
                PlatformSettings.objects.update(**values)
        self.user.groups.add(role('Owner', 'view_platformsettings', 'change_platformsettings'))
        address = reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk])
        answer = self.client.post(address, platform_settings_data(weigh_soon_days=30))
        self.assertIn('“Weigh soon” comes before “Weigh now”.', str(answer.context['form'].errors))
        self.client.post(address, platform_settings_data(weigh_soon_days=10, weigh_now_days=20, feeding_ack_percent=15))
        self.assertEqual((platform.feeding_ack_percent(), platform.weigh_days()), (15, (10, 20)))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class WhatAProfileAndATableAreReadForTests(ProtocolTestCase):
    """A sentence on a page about what the ration reads stands beside a test that the ration does read it."""

    def said_on(self, sentence, pages, never=''):
        for address in pages:
            for look in ('classic', 'next'):
                with self.subTest(page=address, look=look):
                    page = self.client.get(address, {'ui': look}).content.decode()
                    self.assertIn(sentence, page)
                    if never:
                        self.assertNotIn(never, page)

    def profile(self, celsius):
        found = TemperatureProfile.objects.create(name='Hall', species=self.salmon, status='active')
        TemperatureProfilePoint.objects.create(profile=found, weight_g=D(0), temperature_c=D(celsius))
        return found

    def test_a_profile_is_said_to_be_read_for_today_and_past_days_too(self):
        """6-G6: the pages said the production plans read it for the days ahead, and today's ration changed with it."""
        self.user.groups.add(role('Profile reader', 'view_temperatureprofile', 'view_temperatureprofileassignment'))
        read_for, days_ahead = 'past days and the plans ahead', 'reads it for the days ahead'
        profiles = reverse('farm:temperatureprofile_list')
        self.said_on(read_for, [profiles], never=days_ahead)                               # none yet
        self.profile('12')
        self.said_on(read_for, [profiles, reverse('farm:temperatureprofileassignment_list')], never=days_ahead)

    def test_a_profile_is_read_for_today_and_a_past_day_unless_a_temperature_was_measured(self):
        """By hand: 10,000 fish of 50 g, 500 kg; the table gives 1.10 % at the profile's 12 °C, 5.5 kg, and 1.30 % at a
        measured 14 °C, 6.5 kg."""
        self.assign(self.make_protocol(), unit=self.t1)
        TemperatureProfileAssignment.objects.create(profile=self.profile('12'), unit=self.t1, valid_from=self.day(20))
        def ration(day):
            return read.project([self.t1.pk], [(self.t1.pk, day)]).days[(self.t1.pk, day)].production[0].ration_kg
        self.assertEqual([ration(self.today), ration(self.day(3))], [D('5.5'), D('5.5')])
        self.water('14')
        self.assertEqual([ration(self.today), ration(self.day(3))], [D('6.5'), D('5.5')])

    def test_a_smooth_table_feeds_beside_a_band_of_zero_and_its_page_says_so(self):
        """By hand: 0 % up to 60 g (its middle 30 g), 1.40 % at 12 °C from 60 to 120 g (90 g). A fish of 50 g stands a third
        of the way: 0.4667 % smooth, 0 with a step; at the band's middle 0 either way."""
        from ..feeding.ration import Table
        def sfr(between, grams):
            table = Table(protocol(between=between), (band(0, 60, table=((12, '0'), (14, '0')), pk=0),
                                                      band(60, 120, table=((12, '1.40'), (14, '1.65')), pk=1)))
            return policy(tables={'P': table}, temp=temperature('12')).basis('T1', 'B1', date(2026, 10, 5), D(grams)).sfr.value
        self.assertEqual([round(sfr('smooth', 50), 4), sfr('step', 50), sfr('smooth', 30)], [D('0.4667'), D(0), D(0)])
        table = self.make_protocol(bands=((0, 60, None), (60, 120, None)), sfr=(('0', '0'), ('1.40', '1.65')), between='smooth')
        pages = [reverse(f'farm:feedingprotocol_{page}', args=[table.pk]) for page in ('edit', 'detail')]
        self.said_on('gives nothing only with', pages)
        self.assign(table, unit=self.t1)                                                     # the table is fixed now
        self.said_on('gives nothing only with', pages)
