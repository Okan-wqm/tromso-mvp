"""What a unit holds now, said after a save's own message (farm.stock.views.state_now; the suggestions, A9), and when its fish
were last fed on the meal board (farm.handling.check.last_fed_said; A4)."""
import uuid
from datetime import datetime, time, timezone as dt_timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.island_props import props_of
from core.testing import StartedClock

from ..models.feeding import FeedTarget
from ..stock.dates import shown_date
from ..stock.views import state_now
from .helpers import point_of, role
from .test_cleaner_fish import CleanerFishTestCase
from .test_health import HEALTH_KEEPER, treatment_data
from .test_stock import make_unit
from .test_water import WATER_KEEPER

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


class UnitNowCase(StartedClock, CleanerFishTestCase):
    """T-01: 10,000 salmon of 50 g, never fed. C-01: 2,000 salmon of 125 g and 10,000 lumpfish of 50 g. T-02, C-02 empty."""
    NOW = datetime(2026, 12, 2, 12, 0, tzinfo=dt_timezone.utc)

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Fish health and water', *HEALTH_KEEPER, *WATER_KEEPER))
        self.stocked, self.came = shown_date(self.day(20)), shown_date(self.day(10))

    def feed_lump(self, days_ago, at):
        return self.record(kilos='0.4', days_ago=days_ago, unit=self.cage, feed=self.block, target=FeedTarget.CLEANER_FISH,
                           time=at)

    def said(self, name, unit, data):
        """What the save of a dialog of `unit` said."""
        response = self.client.post(reverse(name, args=[unit.pk]) if unit else reverse(name),
                                    {'token': str(uuid.uuid4()), 'notes': '', **data})
        self.assertEqual(response.status_code, 302, getattr(response.context and response.context.get('form'), 'errors', ''))
        return [str(each) for each in get_messages(response.wsgi_request)][-1]


class AfterASaveTests(UnitNowCase):
    def test_a_mortality_says_the_fish_left_of_each_kind_with_their_own_last_feeding(self):
        self.record(kilos='2', days_ago=0, unit=self.cage, time=time(8, 30))
        self.feed_lump(3, None)
        said = self.said('farm:stock_mortality', self.cage, {
            'batch': str(self.lump_batch.pk), 'date': self.day(0).isoformat(), 'count': '40', 'cause': 'disease'})
        self.assertEqual(said, (
            f'Mortality recorded: 40 fish of {self.lump_batch.code} in C-01. '
            f'C-01 now: 2,000 fish, mean weight 125 g (as stocked {self.came}), last fed today (08:30); '
            f'9,960 cleaner fish, mean weight 50.0 g (as stocked {self.came}), last fed {shown_date(self.day(3))} '
            f'(no time recorded: counted from the end of the day) in C-01.'))

    def test_fish_that_all_went_to_one_unit_are_said_at_both_ends(self):
        rows = {'reason': 'density', 'rows-TOTAL_FORMS': '2', 'rows-INITIAL_FORMS': '0', 'rows-MIN_NUM_FORMS': '1',
                'rows-MAX_NUM_FORMS': '12', 'rows-0-unit': str(self.t2.pk), 'rows-0-count': '700', 'rows-1-unit': '',
                'rows-1-count': '', 'batch': str(self.batch.pk), 'date': self.day(0).isoformat()}
        weight = f'mean weight 50.0 g (as stocked {self.stocked}), no feeding recorded'
        said = self.said('farm:stock_transfer', self.t1, rows)
        self.assertTrue(said.endswith(f'from T-01 to T-02. T-01 now: 9,300 fish, {weight}. T-02 now: 700 fish, {weight}.'), said)
        # to several: the units are in the message, the state is of the one the dialog was opened on
        third = make_unit('T-03', self.hall)
        said = self.said('farm:stock_transfer', self.t1, {**rows, 'rows-0-count': '100', 'rows-1-unit': str(third.pk),
                                                          'rows-1-count': '200'})
        self.assertTrue(said.endswith(f'from T-01 to T-02, T-03. T-01 now: 9,000 fish, {weight}.'), said)

    def test_a_new_batch_in_one_unit_says_it_too(self):
        def stocked(*rows):
            data = {'token': str(uuid.uuid4()), 'species': str(self.salmon.pk), 'input_stage': 'fry',
                    'input_date': self.day(0).isoformat(), 'count': str(sum(count for _unit, count in rows)),
                    'avg_weight_g': '2.5', 'origin': 'purchased', 'medicine_before': 'none',
                    'supplier': str(self.supplier.pk), 'supplier_batch_ref': 'S-9', 'units-TOTAL_FORMS': str(len(rows)),
                    'units-INITIAL_FORMS': '0', 'units-MIN_NUM_FORMS': '1', 'units-MAX_NUM_FORMS': '20'}
            for index, (unit, count) in enumerate(rows):
                data.update({f'units-{index}-unit': str(unit.pk), f'units-{index}-count': str(count)})
            return self.said('farm:stock_input', None, data)
        self.assertRegex(stocked((self.t2, 5000)), r'5,000 fish into T-02\. T-02 now: 5,000 fish, mean weight 2\.50? g '
                                                   r'\(as stocked [\d.]+\), no feeding recorded\.$')
        third, fourth = make_unit('T-03', self.hall), make_unit('T-04', self.hall)
        self.assertTrue(stocked((third, 10), (fourth, 20)).endswith(' into T-03, T-04.'))

    def test_a_unit_emptied_by_the_save_says_no_fish(self):
        said = self.said('farm:stock_cull', self.t1, {'batch': str(self.batch.pk), 'date': self.day(0).isoformat(),
                                                      'count': '10000', 'reason': 'sick', 'disposal': ''})
        self.assertTrue(said.endswith(' T-01 now: no fish.'), said)

    def test_a_feeding_a_treatment_and_a_water_sample_say_it(self):
        fish = f'10,000 fish, mean weight 50.0 g (as stocked {self.stocked})'
        today = {'method': 'mechanical', 'start_date': self.day(0).isoformat(), 'end_date': self.day(0).isoformat()}
        said = self.said('farm:treatment_record', None, treatment_data([self.t1], **today))
        self.assertTrue(said.startswith('Treatment recorded: '), said)
        self.assertTrue(said.endswith(f' T-01 now: {fish}, no feeding recorded.'), said)
        said = self.said('farm:feeding_record', self.t1, self.data(date=self.day(0).isoformat(), time='11:15'))
        self.assertTrue(said.startswith('Feeding recorded: 12.5 kg of Grower 4 (GR-4)'), said)
        self.assertTrue(said.endswith(f' T-01 now: {fish}, last fed today (11:15).'), said)
        said = self.said('farm:water_record', None, {
            'point': str(point_of(self.t1).pk), 'measured_at': '2026-12-02T11:30', 'source': 'manual',
            'temperature_c': '9'})
        self.assertTrue(said.startswith('Water sample recorded at '), said)
        self.assertTrue(said.endswith(f' T-01 now: {fish}, last fed today (11:15).'), said)


class WhoIsToldTests(UnitNowCase):
    def person(self, *rights):
        person = get_user_model().objects.create_user('test.person', 'test.person@example.com', 'x')
        person.groups.add(role('A person', *rights))
        return person

    def test_the_last_feeding_is_for_who_may_read_the_feedings(self):
        self.assertEqual(state_now(self.person('view_stockoperation', 'add_stockoperation'), self.t1),
                         f'T-01 now: 10,000 fish, mean weight 50.0 g (as stocked {self.stocked}).')

    def test_who_may_not_read_the_stock_is_told_nothing_of_it(self):
        self.assertEqual(state_now(self.person('view_feedingrecord', 'add_feedingrecord'), self.t1), '')

    def test_it_costs_the_same_however_many_units_the_farm_has(self):
        def cost():
            with CaptureQueriesContext(connection) as log:
                self.assertTrue(state_now(self.user, self.t1))
            return len(log)
        self.user.get_all_permissions()
        few = cost()
        for number in range(3, 9):
            self.record(kilos='2', unit=self.stock_in(number))
        self.assertEqual(cost(), few)

    def stock_in(self, number):
        unit = make_unit(f'T-{number:02d}', self.hall)
        self.stock(unit, count=500)
        return unit


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class MealBoardLastFedTests(UnitNowCase):
    def board(self):
        """{unit code: how the board says when it was last fed}, the same in both looks."""
        page = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})
        classic = {row['unit'].code: row['last_fed'] for row in page.context['rows']}
        for said in classic.values():
            self.assertContains(page, said)
        props = props_of(self.client.get(reverse('farm:meal_board'), {'ui': 'next'}).content.decode(), 'list-page')
        following = {row['cells']['unit']['text']: row['cells']['fed']['sub'][-1] for row in props['table']['rows']
                     if row['cells']['unit']['text']}
        self.assertEqual(following, {code: str(said) for code, said in classic.items()})
        return following

    def test_the_hour_is_said_and_a_feeding_without_one_says_so(self):
        self.assertEqual(self.board(), {'T-01': 'no feeding recorded', 'C-01': 'no feeding recorded'})
        self.record(days_ago=1, time=time(16, 40))
        self.record(kilos='2', days_ago=0, unit=self.cage, time=None)
        self.feed_lump(0, time(9, 0))                       # the lumpfish's: not when the salmon were last fed
        self.assertEqual(self.board(), {'T-01': f'last fed {shown_date(self.day(1))} 16:40 in T-01',
                                        'C-01': 'last fed today (no time recorded)'})
        self.record(days_ago=0, time=time(7, 5))
        self.assertEqual(self.board()['T-01'], 'last fed today (07:05)')
