"""The feeding round (the suggestions, C2): what was fed in the units of a site, a production department or a system on one page
(farm/feeding/feeding_round.py), posted through the page and checked against the stored rows. Nothing is filled in as given; what
one dialog asks, warns of or refuses stands on its own row with what was typed kept; a round sent twice is recorded once; what
somebody else recorded meanwhile is said; and the estimates, the withdrawals and the store's book after it are those of the same
feedings recorded one by one."""
import random
import re
import threading
from datetime import UTC, date, datetime, time
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.crud import DRAFT
from core.models import AuditLog, EntryKey, PlatformSettings
from core.testing import FrozenClock, LookPages, one_moment
from inventory import read as store_read, services as store_services
from inventory.models import StorageLocation

from ..feeding import read, services, views
from ..handling import check
from ..health.withdrawal import WithdrawalChanged
from ..models import (
    Feed, FeedingRecord, FeedSuitability, HandlingPlanItem, ProductionDepartment, Site, Supplier, System, Tank,
    WithdrawalAcknowledgement,
)
from ..models.feed import FeedStatus
from ..models.feeding import FeedTarget
from ..stock import integrity, services as stock_services
from ..stock.dates import shown_date, site_today
from ..stock.services import RowsRefused
from ..stock.unusual import Answer
from .helpers import may_record, one_sum_of_the_fish, point_of, role, stock_fish
from .test_cleaner_fish import CleanerFishTestCase
from .test_fast_first_day import FirstDayCase
from .test_feeding import FEEDING_KEEPER
from .test_protocols import PROTOCOL_KEEPER, ProtocolTestCase
from .test_stock import STOCK_KEEPER, make_unit
from .test_withdrawal_combined import CombinedTestCase
from .test_withdrawal_guard import GuardTestCase

D = Decimal
PRODUCTION, CLEANER = FeedTarget.PRODUCTION, FeedTarget.CLEANER_FISH
TYPED = ('amount_kg', 'feed', 'notes')
ROUND = 'farm:feeding_round'


class Walked:
    """A round opened in the page and sent as the browser sends it: every field of the page, and what was typed."""

    def url(self, **query):
        where = {'site': self.bergen.pk, **query}
        return reverse(ROUND) + '?' + '&'.join(f'{key}={value}' for key, value in where.items() if value)

    def opened(self, client=None, **query):
        page = (client or self.client).get(self.url(**query))
        self.assertEqual(page.status_code, 200)
        return page

    @staticmethod
    def row(page, unit, target=PRODUCTION):
        [found] = [row for row in page.context['rows'] if (row.unit.pk, row.target) == (unit.pk, target)]
        return found

    @staticmethod
    def sent(page, rows=(), **header):
        """What the page sends: its fields as drawn, with `rows` ([(unit, {name: typed}) or (unit, target, {…})]) and the
        header's."""
        drawn, text = page.context['header'], lambda value: '' if value is None else (
            value.isoformat() if isinstance(value, date) else str(value))
        data = {name: text(drawn[name].value()) for name in ('token', 'opened_on', 'date', 'time', 'meals')}
        for row in page.context['rows']:
            data.update({row.add_prefix(name): text(row[name].value()) for name in (*TYPED, 'shown_mark')})
            data[row['feed'].html_initial_name] = text(row['feed'].initial)
        for unit, *target, typed in rows:
            row = Walked.row(page, unit, *target)
            data.update({row.add_prefix(name): str(getattr(value, 'pk', value)) for name, value in typed.items()})
        return {**data, **header}

    def post(self, data, client=None, **query):
        return (client or self.client).post(self.url(**query), data)

    def fed(self, day=None):
        """[(unit, target, kilos, feed, remark)] of every live feeding of `day` (default: today)."""
        return sorted((record.unit.code, record.target, record.amount_kg, record.feed.code, record.notes)
                      for record in FeedingRecord.objects.filter(date=day or self.today).select_related('unit', 'feed'))

    def assertRefused(self, answer, recorded=()):
        self.assertEqual((answer.status_code, self.fed()), (422, list(recorded)), getattr(answer, 'url', ''))
        return answer

    def errors(self, answer):
        """{unit: {field: messages}} of the rows that say something."""
        return {row.unit.code: {name: list(said) for name, said in row.errors.items()}
                for row in answer.context['rows'] if row.errors}

    def said(self, answer):
        return [str(message) for message in get_messages(answer.wsgi_request)]


class RoundCase(Walked, CleanerFishTestCase):
    """Hall A: 10,000 salmon of 50 g in T-01 (500 kg), 2,000 of 100 g in T-02 (200 kg); T-03 is empty. The cage C-01 at the Fjord:
    2,000 salmon of 125 g with 10,000 lumpfish of 50 g beside them. Kari feeds too."""

    def setUp(self):
        super().setUp()
        self.t3 = make_unit('T-03', self.hall)
        self.second = self.stock(self.t2, count=2000, weight='100', days_ago=8)
        self.other = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
        self.other.groups.add(role('Feeding keeper 2', *FEEDING_KEEPER, *STOCK_KEEPER))

    def ration(self, unit=None):
        """Salmon that eat 1 % a day of GR-4 in 4 meals, in water of 13 °C."""
        if not hasattr(self, 'protocol'):
            self.user.groups.add(role('Protocol keeper', *PROTOCOL_KEEPER))
            self.protocol = ProtocolTestCase.make_protocol(self, bands=((0, None, None),), sfr=(('1.00', '1.00'),))
        ProtocolTestCase.assign(self, self.protocol, unit=unit or self.t1)
        ProtocolTestCase.water(self, '13', unit=unit or self.t1, hours=0)


class PageTests(RoundCase):
    def test_a_row_for_each_units_fish_of_the_places_chosen_and_one_for_the_cleaner_fish_beside_them(self):
        other = ProductionDepartment.objects.create(site=self.bergen, name='Hall B', code='HB')
        system = System.objects.create(site=self.bergen, name='RAS 1', code='R1')
        self.stock(make_unit('T-09', other, system=system), count=10)
        self.stock(self.t2, count=50, weight='80', days_ago=3)                                  # two batches, one row
        listed = lambda **query: [(row.unit.code, row.target) for row in self.opened(**query).context['rows']]
        hall = [('T-01', PRODUCTION), ('T-02', PRODUCTION)]
        self.assertEqual(listed(), [*hall, ('T-09', PRODUCTION)])
        self.assertEqual(listed(production_department=self.hall.pk), hall)
        self.assertEqual(listed(system=system.pk), [('T-09', PRODUCTION)])
        self.assertEqual(listed(site=self.fjord.pk), [('C-01', PRODUCTION), ('C-01', CLEANER)])
        self.assertEqual(listed(site=''), [])

    def test_the_next_meal_is_said_as_record_meal_fills_it_in_and_the_amount_is_empty(self):
        self.ration()
        row = self.row(self.opened(), self.t1)
        meal = views.next_meal(self.t1)
        self.assertEqual((meal['amount_kg'], meal['feed']), (D('1.25'), self.feed))
        self.assertEqual(row.ration, ['Next meal: 1.25 kg GR-4, 4 mm · 5 kg left'])
        self.assertEqual((row['amount_kg'].value(), row['feed'].value(), row['notes'].value()), (None, str(self.feed.pk), None))
        self.assertEqual(self.row(self.opened(), self.t2).ration, ['No protocol is assigned to these fish.'])
        self.assertIsNone(self.row(self.opened(), self.t2)['feed'].value())
        self.record('6', days_ago=0)
        self.assertEqual(self.row(self.opened(), self.t1).ration[0], 'Next meal: ration given')

    def test_without_a_next_meal_the_feed_they_had_last_is_filled_in_and_said_and_is_no_entry(self):
        self.record('3', days_ago=1, unit=self.t2)
        page = self.opened()
        row = self.row(page, self.t2)
        self.assertEqual((row['feed'].value(), row['amount_kg'].value()), (str(self.feed.pk), None))
        self.assertContains(page, '<p class="ui-suggested">As last time</p>', count=1)          # T-01 never had any: its choice is open
        self.assertIsNone(self.row(page, self.t1)['feed'].value())
        self.assertRefused(self.post(self.sent(page)))                                         # the feed alone records nothing
        self.assertEqual(self.post(self.sent(page, [(self.t2, {'amount_kg': '2'})])).status_code, 302)
        self.assertEqual(self.fed(), [('T-02', PRODUCTION, D('2'), 'GR-4', '')])
        Feed.objects.filter(pk=self.feed.pk).update(status=FeedStatus.INACTIVE)
        self.assertIsNone(self.row(self.opened(), self.t2)['feed'].value())                    # a feed no longer in use is not offered

    def test_the_temperature_a_ration_is_read_at_is_said_with_it(self):
        """Also of a ration that is given and of a day that is over: its source, or the warning of a stand-in; and what these
        fish ate elsewhere that day, which is why a ration is given where nothing is recorded."""
        PlatformSettings.objects.update(ration_ack_factor=20)       # 9 kg of 2 kg a day: the ration's own question is tested elsewhere
        self.ration()
        type(self.salmon).objects.filter(pk=self.salmon.pk).update(optimum_temperature_c=D(13))
        ProtocolTestCase.assign(self, self.protocol, unit=self.t2)                              # no water there, and no profile
        ProtocolTestCase.assign(self, self.protocol, unit=self.t3)
        page = self.opened()
        self.assertRegex(' '.join(self.row(page, self.t1).source), rf'^{self.batch.code}: at 13\.0 °C, measured')
        self.assertEqual(self.row(page, self.t1).warnings, [])
        stand_in = rf'^{self.second.code}: no temperature measured: ration at 13\.0 °C, the species optimum — record a temperature$'
        self.record('9', days_ago=0, unit=self.t2)
        yesterday = {**self.sent(page, date=self.day(1).isoformat()), '_draft': 'date'}
        for drawn, said in ((self.opened(), 'Next meal: ration given'), (self.post(yesterday), '2 kg left')):
            row = self.row(drawn, self.t2)
            self.assertEqual((row.ration, row.source), ([said], []))
            self.assertRegex(' '.join(row.warnings), stand_in)
            self.assertContains(drawn, 'no temperature measured')
        stock_services.record_transfer(self.other, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 2000)],
                                       reason='density', handling_ack=check.assess('transport', self.t2, self.today, self.second).fingerprint)
        row = self.row(page := self.opened(), self.t3)
        self.assertEqual((row.ration, row.recorded, row.source), (
            ['Next meal: ration given'], [], [f'{self.second.code}: 9 kg eaten in T-02 before the move']))
        self.assertContains(page, '9 kg eaten in T-02 before the move')

    def test_a_row_says_the_ration_the_board_says(self):
        """Every unit of every site, with a ration and without, fed and not: the figures of the two pages are one reading."""
        self.ration()
        self.ration(self.cage)
        self.record('2', days_ago=0)
        board = {row['unit'].pk: row for row in self.client.get(reverse('farm:meal_board')).context['rows']}
        for site in (self.bergen, self.fjord):
            for row in self.opened(site=site.pk).context['rows']:
                shown, said = board[row.unit.pk]['day'], ' '.join(row.ration)
                whys = [line['why'] for line in board[row.unit.pk]['lines'] if line['cleaner'] == row.cleaner and line['why']]
                with self.subTest(unit=row.unit.code, target=row.target):
                    if row.cleaner:
                        self.assertIn('Cleaner fish', said)
                    elif shown.next_meal_kg is not None:
                        self.assertIn(f'Next meal: {views.amount(shown.next_meal_kg)} kg', said)
                        self.assertIn(f'{views.amount(shown.left_kg)} kg left', said)
                    for why in whys:
                        self.assertIn(why, said)

    def test_what_is_recorded_of_the_day_stands_in_the_row(self):
        self.record('3.5', days_ago=0, meals=2, time=time(0, 0))
        self.record('9', days_ago=1)
        services.void_feeding(self.user, self.record('4', days_ago=0, unit=self.t2), 'the wrong unit')
        page = self.opened()
        [said] = self.row(page, self.t1).recorded
        self.assertRegex(said, r'^3\.5 kg GR-4 · 2 meals · fed 00:00 · ali \d\d:\d\d$')
        self.assertContains(page, f'Recorded already on {shown_date(self.today)}: {said}')
        self.assertEqual(self.row(page, self.t2).recorded, [])

    def test_no_row_says_why(self):
        self.assertContains(self.client.get(reverse(ROUND)), 'Choose a site to list its units with fish.')
        self.assertContains(self.opened(site=self.tromso.pk), 'There are no fish to record on in these units.')

    def test_the_meal_board_leads_to_it_with_its_places(self):
        board, where = reverse('farm:meal_board'), reverse(ROUND)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.client.get(board, {'ui': look}), 'Feeding round')
                self.assertNotContains(self.client.get(board, {'ui': look}), f'{where}?')                          # two sites with fish
                page = self.client.get(board, {'department': self.hall.pk, 'ui': look})
                self.assertEqual(page.context['round_url'],
                                 f'{where}?site={self.bergen.pk}&production_department={self.hall.pk}')
                self.assertEqual(len(self.client.get(page.context['round_url']).context['rows']), 2)

    def test_who_may_not_record_has_no_button_and_no_page(self):
        reader = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        reader.groups.add(role('Reader', 'view_feedingrecord', 'view_tank'))
        data = self.sent(self.opened(), [(self.t1, {'amount_kg': '2', 'feed': self.feed})])
        self.client.force_login(reader)
        self.assertNotContains(self.client.get(reverse('farm:meal_board')), reverse(ROUND))
        self.assertEqual((self.client.get(self.url()).status_code, self.post(data).status_code, self.fed()), (403, 403, []))


class RecordTests(RoundCase):
    def test_each_row_with_an_amount_is_the_feeding_of_its_fish(self):
        answer = self.post(self.sent(self.opened(), [(self.t1, {'amount_kg': '3.25', 'feed': self.feed}),
                                                     (self.t2, {'amount_kg': '2', 'feed': self.feed, 'notes': 'Slow'})],
                                     time='00:00', meals='2'))
        self.assertRedirects(answer, f'{reverse("farm:meal_board")}?site={self.bergen.pk}', fetch_redirect_response=False)
        self.assertEqual(self.fed(), [('T-01', PRODUCTION, D('3.25'), 'GR-4', ''), ('T-02', PRODUCTION, D(2), 'GR-4', 'Slow')])
        self.assertEqual(set(FeedingRecord.objects.values_list('time', 'meals', 'created_by__username')), {(time(0, 0), 2, 'ali')})
        [said] = self.said(answer)
        self.assertTrue(said.startswith('Feeding recorded: 5.25 kg in 2 units. T-01 now: 10,000 fish'), said)
        logged = AuditLog.objects.filter(entity_type='feeding record', action='create')
        self.assertEqual([(entry.user, entry.severity == 'critical') for entry in logged], [(self.user, False)] * 2)

    def test_the_cleaner_fish_beside_the_salmon_are_fed_their_own(self):
        where = {'site': self.fjord.pk}
        answer = self.post(self.sent(self.opened(**where), [(self.cage, {'amount_kg': '2', 'feed': self.feed}),
                                                            (self.cage, CLEANER, {'amount_kg': '4', 'feed': self.block})]), **where)
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(self.fed(), [('C-01', CLEANER, D(4), 'LB', ''), ('C-01', PRODUCTION, D(2), 'GR-4', '')])
        self.assertIn('6 kg in 1 unit.', self.said(answer)[0])

    def test_an_empty_row_and_one_with_0_are_skipped_and_0_says_so(self):
        """T-01 is drawn with the next meal's feed: that alone is no entry."""
        self.ration()
        page = self.opened()
        answer = self.post(self.sent(page, [(self.t2, {'amount_kg': '1', 'feed': self.feed})]))
        self.assertEqual((answer.status_code, [row[0] for row in self.fed()]), (302, ['T-02']))
        answer = self.post(self.sent(self.opened(), [(self.t1, {'amount_kg': '0'}), (self.t2, {'amount_kg': '1', 'feed': self.feed})]))
        self.assertEqual([row[0] for row in self.fed()], ['T-02', 'T-02'])
        self.assertIn('1 row with 0 was skipped: no feed given is not a record.', self.said(answer)[-1])

    def test_a_round_without_an_amount_records_nothing_and_says_so(self):
        for typed in ('', '0'):
            answer = self.assertRefused(self.post(self.sent(self.opened(), [(self.t1, {'amount_kg': typed})])))
            self.assertEqual(answer.context['header'].non_field_errors(), ['Enter the feed given on at least one row.'])

    def test_a_feed_or_a_remark_without_an_amount_is_not_lost(self):
        self.ration()
        for typed in ({'notes': 'Slow'}, {'feed': self.block}, {'amount_kg': '0', 'notes': 'Slow'}):
            with self.subTest(typed=typed):
                answer = self.assertRefused(self.post(self.sent(self.opened(), [
                    (self.t2, {'amount_kg': '1', 'feed': self.feed}), (self.t1, typed)])))
                self.assertEqual(self.errors(answer), {'T-01': {'amount_kg': [
                    'Enter the feed given, or clear the feed and the remark: alone they are not recorded.']}})

    def test_ten_rows_three_of_them_wrong(self):
        """Nothing is saved, all are said at once, each on its own row, and everything typed on the ten is still there."""
        units = [make_unit(f'U-{number:02d}', self.hall) for number in range(10)]
        for unit in units:
            self.stock(unit, count=200, weight='50')                                          # 10 kg
        typed = [(unit, {'amount_kg': f'0.{number + 1}', 'feed': self.feed, 'notes': f'Remark {number}'})
                 for number, unit in enumerate(units)]
        wrong = [*typed]
        wrong[3] = (units[3], {'amount_kg': '5', 'feed': self.feed, 'notes': 'Remark 3'})
        wrong[5] = (units[5], {'amount_kg': '-1', 'feed': self.feed, 'notes': 'Remark 5'})
        wrong[7] = (units[7], {'amount_kg': '0.8', 'feed': '', 'notes': 'Remark 7'})
        answer = self.assertRefused(self.post(self.sent(self.opened(), wrong)))
        self.assertEqual({unit: list(said) for unit, said in self.errors(answer).items()}, {'U-05': ['amount_kg'], 'U-07': ['feed']})
        wrong[5], wrong[7] = typed[5], typed[7]
        answer = self.assertRefused(self.post(self.sent(answer, wrong)))
        said = self.errors(answer)
        self.assertEqual(list(said), ['U-03'])
        self.assertIn('is 50.0 % of the 10.0 kg estimated in U-03', said['U-03']['high_rate_ack'][0])
        for unit, fields in wrong:
            row = self.row(answer, unit)
            self.assertEqual({name: str(row[name].value()) for name in fields}, {**fields, 'feed': str(self.feed.pk)})
        self.assertEqual(self.post(self.sent(answer, typed)).status_code, 302)
        self.assertEqual([(unit, kilos) for unit, _target, kilos, *_rest in self.fed()],
                         [(f'U-{number:02d}', D(f'0.{number + 1}') if number < 9 else D('0.1')) for number in range(10)])

    def test_the_day_and_the_time_are_the_rounds_own_and_wrong_ones_are_said_once_above_the_rows(self):
        rows = [(self.t1, {'amount_kg': '1', 'feed': self.feed}), (self.t2, {'amount_kg': '1', 'feed': self.feed})]
        for name, value, said in (('date', self.day(-1).isoformat(), 'The date cannot be in the future.'),
                                  ('date', self.day(400).isoformat(), 'can be dated at most'),
                                  ('time', '23:59', 'The time cannot be in the future.')):
            answer = self.assertRefused(self.post(self.sent(self.opened(), rows, **{name: value})))
            self.assertIn(said, answer.context['header'].errors[name][0])
            self.assertEqual(self.errors(answer), {})
        Site.objects.filter(pk=self.bergen.pk).update(timezone='Pacific/Kiritimati')
        here = site_today(Site.objects.get(pk=self.bergen.pk))
        page = self.opened()
        self.assertEqual(page.context['header']['date'].value(), here)
        self.assertEqual(self.post(self.sent(page, rows)).status_code, 302)
        self.assertEqual(set(FeedingRecord.objects.values_list('date', flat=True)), {here})

    def test_a_changed_day_draws_the_rows_again_with_what_is_recorded_on_it_and_what_was_typed(self):
        self.ration()
        self.record('7', days_ago=1)
        typed = {'amount_kg': '2.5', 'feed': str(self.block.pk), 'notes': 'Netted'}
        data = self.sent(self.opened(), [(self.t1, typed)], date=shown_date(self.day(1)), time='07:30', meals='3')
        answer = self.post({**data, DRAFT: 'date'})
        self.assertEqual((answer.status_code, self.fed()), (200, []))
        row, header = self.row(answer, self.t1), answer.context['header']
        self.assertEqual({name: row[name].value() for name in TYPED}, typed)
        self.assertEqual((str(header['time'].value()), str(header['meals'].value()), str(header['token'].value())),
                         ('07:30', '3', data['token']))
        self.assertTrue(row.recorded[0].startswith('7 kg GR-4 · ali '))
        self.assertNotIn('Next meal', ' '.join(row.ration))                             # a day that is over has none to come
        self.assertContains(answer, 'data-refresh="_draft"')
        self.assertEqual(self.post(self.sent(answer)).status_code, 302)                 # nothing is asked: it was shown
        self.assertEqual(self.fed(self.day(1))[0][2:], (D('2.5'), 'LB', 'Netted'))

    def test_a_day_before_the_fish_came(self):
        page = self.post({**self.sent(self.opened(), [(self.t2, {'amount_kg': '1', 'feed': self.feed})]),
                          'date': self.day(12).isoformat(), DRAFT: 'date'})
        self.assertEqual(page.status_code, 200)
        answer = self.assertRefused(self.post(self.sent(page)))
        self.assertEqual(self.errors(answer), {'T-02': {'__all__': [f'T-02 holds no fish on {shown_date(self.day(12))}.']}})

    def test_too_many_rows_ask_for_a_department(self):
        with mock.patch('farm.feeding.feeding_round.ROUND_ROWS', 1):
            page = self.opened()
            self.assertEqual((page.context['rows'], page.context['scope'].non_field_errors()),
                             ([], ['More than 1 rows: choose a production department or a system.']))


class QuestionTests(RoundCase):
    def test_a_high_rate_is_asked_on_its_row_and_its_tick_answers_it_alone(self):
        """60 kg is 12 % of T-01's 500 kg; 30 kg is 15 % of T-02's 200 kg."""
        rows = [(self.t1, {'amount_kg': '60', 'feed': self.feed}), (self.t2, {'amount_kg': '2', 'feed': self.feed})]
        answer = self.assertRefused(self.post(self.sent(self.opened(), rows)))
        self.assertEqual({unit: list(said) for unit, said in self.errors(answer).items()}, {'T-01': ['high_rate_ack']})
        self.assertContains(answer, 'Feed above the usual rate', count=1, status_code=422)
        ticked = {self.row(answer, self.t1).add_prefix('high_rate_ack'): 'on'}
        both = self.sent(answer, [(self.t2, {'amount_kg': '30'})])
        self.assertEqual(list(self.errors(self.assertRefused(self.post({**both, **ticked})))), ['T-02'])
        self.assertEqual(self.post({**self.sent(answer), **ticked}).status_code, 302)
        self.assertEqual(list(FeedingRecord.objects.order_by('unit__code').values_list('amount_kg', 'high_rate_ack')),
                         [(D(60), True), (D(2), False)])

    def test_the_question_counts_what_the_day_was_given_before(self):
        """45 kg given this morning and 10 kg now are 11 % of 500 kg, in a round as in the dialog."""
        self.record('45', days_ago=0)
        answer = self.post(self.sent(self.opened(), [(self.t1, {'amount_kg': '10', 'feed': self.feed})]))
        self.assertEqual((answer.status_code, list(self.errors(answer)['T-01'])), (422, ['high_rate_ack']))

    def test_a_page_left_open_since_yesterday_is_asked_about_once_and_each_record_keeps_it(self):
        day = self.day(1).isoformat()
        rows = [(self.t1, {'amount_kg': '2', 'feed': self.feed}), (self.t2, {'amount_kg': '1', 'feed': self.feed})]
        page = self.opened()
        answer = self.assertRefused(self.post(self.sent(page, rows, date=day, opened_on=day)))
        header = answer.context['header']
        self.assertIn('is still dated that day; today is', header.errors['unusual_ack'][0])
        self.assertEqual((self.errors(answer), self.fed(self.day(1))), ({}, []))
        ticked = {**self.sent(answer), 'unusual_ack': header['unusual_ack'].field.widget.fingerprint}
        again = self.sent(answer, date=self.today.isoformat())                          # the day put right: nothing is asked
        with transaction.atomic():
            self.assertEqual((self.post(again).status_code, len(self.fed())), (302, 2))
            transaction.set_rollback(True)
        self.assertEqual((self.post(ticked).status_code, len(self.fed(self.day(1)))), (302, 2))
        for entry in AuditLog.objects.filter(entity_type='feeding record', action='create'):
            self.assertEqual(entry.severity, 'critical')
            self.assertIn('is still dated that day', entry.changes['Unusual figures confirmed'][1])

    def test_what_somebody_else_recorded_meanwhile_is_said_on_the_row(self):
        """Two people feed one hall: the second's page was opened before the first one's feeding was recorded."""
        page = self.opened()
        services.record_feeding(self.other, unit=self.t1, day=self.today, feed=self.feed, amount_kg=D('1.25'), meals=1)
        hers = self.fed()
        rows = [(self.t1, {'amount_kg': '1.25', 'feed': self.feed}), (self.t2, {'amount_kg': '1', 'feed': self.feed})]
        answer = self.assertRefused(self.post(self.sent(page, rows)), hers)
        said = self.errors(answer)
        self.assertEqual(list(said), ['T-01'])
        [asked] = said['T-01']['unusual_ack']
        self.assertRegex(asked, r'^What is recorded as fed in T-01 on \d\d\.\d\d\.\d{4} is no longer what this page showed you\. '
                                r'Recorded now: 1\.25 kg GR-4 · 1 meal · kari \d\d:\d\d\. Enter only feed that is not among them\.$')
        self.assertTrue(self.row(answer, self.t1).recorded[0].startswith('1.25 kg GR-4 · 1 meal · kari '))     # the row shows it now
        box = self.row(answer, self.t1)['unusual_ack']
        ticked = {box.html_name: box.field.widget.fingerprint}
        services.record_feeding(self.other, unit=self.t1, day=self.today, feed=self.feed, amount_kg=D(2))      # and once more
        self.assertIn('; 2 kg GR-4 · kari', self.errors(self.post({**self.sent(answer), **ticked}))['T-01']['unusual_ack'][0])
        answer = self.post({**self.sent(answer), **ticked})
        box = self.row(answer, self.t1)['unusual_ack']
        self.assertEqual(self.post({**self.sent(answer), box.html_name: box.field.widget.fingerprint}).status_code, 302)
        self.assertEqual([each[2] for each in self.fed()], [D('1.25'), D('1.25'), D(2), D(1)])
        entry = AuditLog.objects.get(severity='critical', entity_type='feeding record')
        self.assertIn('Recorded now: 1.25 kg GR-4', entry.changes['Unusual figures confirmed'][1])

    def test_what_was_shown_is_not_asked_about_and_what_was_voided_is(self):
        shown = self.record('2', days_ago=0)
        page = self.opened()
        data = self.sent(page, [(self.t1, {'amount_kg': '2', 'feed': self.feed})])
        with transaction.atomic():
            self.assertEqual(self.post(data).status_code, 302)                      # a second meal of the same size is ordinary work
            transaction.set_rollback(True)
        services.void_feeding(self.other, shown, 'the wrong unit')
        self.assertIn('Recorded now: nothing.', self.errors(self.assertRefused(self.post(data)))['T-01']['unusual_ack'][0])

    def test_a_row_whose_fish_left_meanwhile_keeps_what_was_typed(self):
        data = self.sent(self.opened(), [(self.t1, {'amount_kg': '2', 'feed': self.feed}),
                                         (self.t2, {'amount_kg': '4', 'feed': self.feed, 'notes': 'Before the move'})])
        stock_services.record_transfer(self.other, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 2000)],
                                       reason='density')
        with transaction.atomic():
            self.assertEqual(self.post(data).status_code, 302)                      # fed before they left: as the dialog takes it
            self.assertEqual([row[0] for row in self.fed()], ['T-01', 'T-02'])
            transaction.set_rollback(True)
        name = next(key for key in data if key.endswith('-amount_kg') and data[key] == '4')
        answer = self.assertRefused(self.post({**data, name: '40'}))
        row = self.row(answer, self.t2)
        self.assertEqual((row.stock, row['amount_kg'].value(), row['notes'].value()), (None, '40', 'Before the move'))
        self.assertContains(answer, 'not in the unit any more', status_code=422)
        self.assertEqual(self.row(answer, self.t3).stock.count, 2000)               # where they are now

    def test_a_row_whose_unit_is_gone_is_said_above_the_others(self):
        data = self.sent(self.opened(), [(self.t1, {'amount_kg': '2', 'feed': self.feed}),
                                         (self.t2, {'amount_kg': '4', 'feed': self.feed})])
        stock_services.record_transfer(self.other, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 2000)],
                                       reason='density')
        Tank.objects.get(pk=self.t2.pk).soft_delete(self.other)
        answer = self.assertRefused(self.post(data))
        self.assertIn('on a row that is no longer here (4)', answer.context['header'].non_field_errors()[0])
        self.assertEqual(self.row(answer, self.t1)['amount_kg'].value(), '2')
        self.assertEqual(self.post(self.sent(answer)).status_code, 302)             # the rest, pressed again
        self.assertEqual([each[2] for each in self.fed()], [D(2)])

    def test_a_feed_taken_out_of_use_meanwhile_is_said_on_its_row(self):
        data = self.sent(self.opened(), [(self.t1, {'amount_kg': '2', 'feed': self.feed})])
        Feed.objects.filter(pk=self.feed.pk).update(status='discontinued')
        self.assertEqual(list(self.errors(self.assertRefused(self.post(data)))['T-01']), ['feed'])


class NoticeTests(RoundCase):
    """What the dialog says after a feeding is said after a round, with the units it is of; the same words once."""

    def test_a_feed_that_does_not_suit_the_fish(self):
        FeedSuitability.objects.create(feed=self.feed, species=self.salmon, growth_stage='all')
        row = self.row(self.opened(), self.t1)
        self.assertEqual([str(group[0]) for group in row.fields['feed'].choices[1:]], ['Suitable for these fish', 'Other active feeds'])
        said = 'Lumpfish block (LB) is not listed as suitable for Atlantic salmon (SAL) at 50.0 g (Reference data › Feeds).'
        self.assertNotIn(said, row.warnings)
        typed = [(self.t1, {'amount_kg': '90', 'feed': self.block}), (self.t2, {'amount_kg': '2', 'feed': self.feed})]
        refused = self.assertRefused(self.post(self.sent(self.opened(), typed)))            # drawn again: said beside the amount
        self.assertEqual((self.row(refused, self.t1).warnings, self.row(refused, self.t2).warnings), ([said], []))
        self.assertContains(refused, said, count=1, status_code=422)
        answer = self.post(self.sent(refused, [(self.t1, {'amount_kg': '2'})]))
        self.assertEqual(self.said(answer)[:-1], [f'T-01: {said}'])

    def test_medicated_feed_without_its_treatment(self):
        medicine = Feed.objects.create(name='Medisinfor', code='MED-1', feed_type='medicated')
        answer = self.post(self.sent(self.opened(), [(unit, {'amount_kg': '2', 'feed': medicine}) for unit in (self.t1, self.t2)]))
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(self.said(answer)[:-1], ['T-01, T-02: No in-feed treatment covers this day: record it under Health › '
                                                  'Treatments, or the fish’s withdrawal stays unknown.'])


class FastTests(Walked, FrozenClock, FirstDayCase):
    """09:00 on the day the fast before a transport of T-01 starts at 12:00."""
    NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def test_the_first_day_of_a_fast_needs_the_time_of_the_last_meal(self):
        self.stock(self.t2, count=1000, days_ago=5)
        page = self.opened()
        self.assertIn('Feed until 12:00', ' '.join(self.row(page, self.t1).ration))
        rows = [(self.t1, {'amount_kg': '0.76', 'feed': self.feed}), (self.t2, {'amount_kg': '1', 'feed': self.feed})]
        answer = self.assertRefused(self.post(self.sent(page, rows)))
        self.assertEqual(self.errors(answer), {'T-01': {'__all__': ['Record the time of the last meal: feeding must stop at 12:00.']}})
        self.assertEqual(self.post(self.sent(answer, time='08:30')).status_code, 302)
        self.assertEqual({record.time for record in FeedingRecord.objects.filter(date=self.today)}, {time(8, 30)})


class BrokenFastTests(Walked, FrozenClock, FirstDayCase):
    """15:00 on that day: the fast began at 12:00. A feeding is recorded all the same, and how short the fast now is is said."""
    NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)

    def test_a_feeding_inside_a_fast_is_recorded_and_said(self):
        page = self.opened()
        self.assertIn('Fasting before the transport', ' '.join(self.row(page, self.t1).ration))
        answer = self.post(self.sent(page, [(self.t1, {'amount_kg': '1', 'feed': self.feed})], time='14:00'))
        self.assertEqual((answer.status_code, len(self.fed())), (302, 1))
        self.assertRegex(self.said(answer)[0], r'^T-01: .*fast')


class SentTwiceTests(RoundCase):
    """With rows more that recorded nothing: one left as it was drawn, with the next meal's feed, and one with 0."""

    def setUp(self):
        super().setUp()
        self.none_given = make_unit('T-05', self.hall)
        for unit in (self.none_given, make_unit('T-04', self.hall)):
            self.stock(unit, count=50)
            self.ration(unit)
        self.data = self.sent(self.opened(), [(self.t1, {'amount_kg': '3', 'feed': self.feed}), (self.none_given, {'amount_kg': '0'}),
                                              (self.t2, {'amount_kg': '2', 'feed': self.feed})])
        self.assertEqual(self.post(self.data).status_code, 302)
        self.recorded = self.fed()
        self.assertEqual(len(self.recorded), 2)

    def test_a_round_sent_again_after_its_answer_was_lost_is_recorded_once(self):
        answer = self.post(self.data)
        self.assertEqual((answer.status_code, self.fed()), (302, self.recorded))
        self.assertIn('Already recorded; nothing more was saved.', self.said(answer)[-1])
        self.assertEqual(EntryKey.objects.filter(entity_type='farm.feedingrecord', sent__isnull=False).count(), 2)

    def test_a_change_before_sending_again_is_told_it_was_not_saved(self):
        name = next(key for key in self.data if key.endswith('-amount_kg') and self.data[key] == '3')
        answer = self.post({**self.data, name: '30'})
        self.assertEqual(self.fed(), self.recorded)
        self.assertRegex(self.said(answer)[-1], r'already recorded with Row 1, Feed given \(kg\): 3; your change was NOT saved')


class WithdrawalTests(Walked, GuardTestCase):
    """Medicated feed of four days ago puts the harvest of T-01 two days ago inside a withdrawal: asked on its row, as the dialog
    asks it; the plain feed of the row beside it is asked nothing."""

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Feeding keeper', *FEEDING_KEEPER))

    def test_the_withdrawal_question_stands_on_its_row(self):
        self.stock(self.t2, count=500, days_ago=9)
        self.harvest(2)
        medicine, plain, day = self.medicated(), Feed.objects.create(name='Grower', code='GR', feed_type='grower'), self.day(4)
        page = self.post({**self.sent(self.opened(), date=day.isoformat()), DRAFT: 'date'})
        answer = self.post(self.sent(page, [(self.t1, {'amount_kg': '2', 'feed': medicine}),
                                            (self.t2, {'amount_kg': '1', 'feed': plain})]))
        row = self.row(answer, self.t1)
        self.assertEqual((answer.status_code, self.fed(day), list(self.errors(answer))), (422, [], ['T-01']))
        self.assertIsNotNone(row.withdrawal_change)
        name = row.add_prefix('withdrawal_ack')
        self.assertContains(answer, f'name="{name}" value="{row.withdrawal_change.fingerprint}"', count=1, status_code=422)
        self.assertEqual(self.post({**self.sent(answer), name: row.withdrawal_change.fingerprint}).status_code, 302)
        self.assertEqual((len(self.fed(day)), WithdrawalAcknowledgement.objects.count()), (2, 1))

    def test_a_feed_made_medicated_after_the_page_was_read_is_asked_about_all_the_same(self):
        """The rows were read with a plain feed: the round's one guard sees what they hold, and each row is asked in its own."""
        self.harvest(2)
        medicine = self.medicated()
        plain = Feed.objects.get(pk=medicine.pk)
        plain.feed_type = 'grower'
        with self.assertRaises(RowsRefused) as caught:
            services.record_feeding_round(self.user, day=self.day(4), rows=[services.FedRow(self.t1, PRODUCTION, plain, D(2))])
        self.assertIsInstance(caught.exception.rows[0], WithdrawalChanged)
        self.assertEqual(self.fed(self.day(4)), [])


class OneByOneTests(Walked, CombinedTestCase):
    """Random units with one or two batches, cleaner fish beside some, a ration, a planned fast, medicated feed, harvests and moves
    of the day, feed recorded already, amounts far above the usual, and a store with lots to draw from: the round leaves what the
    same feedings recorded one by one leave, and asks what they ask."""

    def setUp(self):
        super().setUp()
        may_record(self.user)
        self.user.groups.add(role('Protocol keeper', *PROTOCOL_KEEPER), role('Store keeper', 'add_inventoryoperation'))
        self.user = type(self.user).objects.get(pk=self.user.pk)
        self.feed = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower')
        self.small = Feed.objects.create(name='Grower 2', code='GR-2', feed_type='grower')
        self.cure = Feed.objects.create(name='Medisinfor', code='MED-1', feed_type='medicated')
        self.fjord = Site.objects.create(name='Fjord', code='FJ', type='sea_cage', timezone='UTC', latitude=D('60.1'), longitude=D('5.1'))
        self.cages = ProductionDepartment.objects.create(site=self.fjord, name='Cages', code='CG')
        self.lump = self.salmon.__class__.objects.create(code='LUM', common_name='Lumpfish', scientific_name='Cyclopterus lumpus',
                                                         saltwater=True, cleaner_fish_type='lumpfish')
        self.protocol = ProtocolTestCase.make_protocol(self, bands=((0, None, None),), sfr=(('1.00', '1.00'),))
        mill = Supplier.objects.create(name='Feed mill AS', code='FM', supplies=['feed'])
        store = StorageLocation.objects.create(site=self.fjord, name='Barge', code='BA', kind='warehouse')
        silo = StorageLocation.objects.create(site=self.fjord, name='Silo 1', code='SI', kind='silo')
        store_services.receive(self.user, supplier=mill, day=self.day(14), lines=[
            (self.feed, 'L1', None, store, D(6), None, ''), (self.feed, 'L2', None, silo, D(20), None, ''),
            (self.small, 'L3', None, store, D(3), None, '')])

    def farm(self, draw, feeds):
        """The rows [FedRow's fields] of the round of `self.days` days back, each of one of `feeds`."""
        rows, self.days = [], draw.randint(0, 3)
        units = [make_unit(f'R-{number:02d}', self.cages) for number in range(6)]
        for unit in units:
            batches = [self.stock(unit, count=draw.randint(200, 900), weight=str(draw.randint(40, 90)), days_ago=days_ago)
                       for days_ago in (12, *([draw.randint(self.days, 11)] if draw.random() < .4 else []))]
            if draw.random() < .6:
                ProtocolTestCase.assign(self, self.protocol, unit=unit)
                ProtocolTestCase.water(self, '13', unit=unit, hours=24 * draw.randint(0, 3) + 1)
            cleaner = draw.random() < .4
            if cleaner:
                self.stock(unit, count=draw.randint(50, 300), weight='30', days_ago=11, species=self.lump)
            if draw.random() < .3:                              # some moved on that day: the day's feed was eaten by them too
                self.going_on(stock_services.record_transfer, self.user, source=unit, batch=batches[0], day=self.day(self.days),
                              legs=[(make_unit(f'{unit.code}B', self.cages), 50)], reason='density')
            if draw.random() < .5:                              # after the round's day: medicated feed brings it inside
                self.going_on(stock_services.record_harvest, self.user, unit=unit, batch=batches[0], count=40, facility=self.facility,
                              day=self.day(draw.randint(0, self.days)), measured_weight_kg=D(3))
            for _feeding in range(draw.randint(0, 2)):
                self.record(unit, self.days + draw.randint(0, 2), draw.choice([self.feed, self.small]), D(draw.randint(1, 20)) / 10)
            if draw.random() < .2:
                HandlingPlanItem.objects.create(kind='harvest', date=self.day(self.days - 1), unit=unit, batch=batches[0],
                                                facility=self.facility)
            for target in (PRODUCTION, *([CLEANER] if cleaner else [])):
                if draw.random() < .85:
                    rows.append({'unit': unit, 'target': target, 'feed': draw.choice(feeds),
                                 'amount_kg': D(draw.choice([3, 5, 8, 120])) / 10, 'notes': draw.choice(['', 'Slow'])})
        draw.shuffle(rows)
        return rows

    def record(self, unit, days_ago, feed, kilos):
        self.going_on(services.record_feeding, self.user, unit=unit, day=self.day(days_ago), feed=feed, amount_kg=kilos, ack=True)

    def one_by_one(self, rows):
        asked = []
        for row in rows:
            answers = {}
            while True:
                try:
                    with transaction.atomic():
                        services.record_feeding(self.user, day=self.day(self.days), time=time(0, 0), meals=1, **row, **answers)
                    break
                except WithdrawalChanged as error:
                    answers['withdrawal_ack'] = error.change.fingerprint
                except ValidationError as error:
                    self.assertEqual(list(error.message_dict), ['high_rate_ack'])
                    answers['ack'] = True
                asked.append((row['unit'].code, row['target'], sorted(answers)))
        return sorted(asked)

    def together(self, rows):
        """The round, its questions ticked as they come: those each row was asked."""
        answers, asked = [{} for _row in rows], []
        while True:
            try:
                services.record_feeding_round(self.user, day=self.day(self.days), time=time(0, 0), meals=1, rows=[
                    services.FedRow(**row, **given) for row, given in zip(rows, answers)])
                return sorted(asked)
            except RowsRefused as refused:
                for index, error in refused.rows.items():
                    if isinstance(error, WithdrawalChanged):
                        answers[index]['withdrawal_ack'] = error.change.fingerprint
                    else:
                        self.assertEqual(list(error.message_dict), ['high_rate_ack'])
                        answers[index]['ack'] = True
                    asked.append((rows[index]['unit'].code, rows[index]['target'], sorted(answers[index])))

    def state(self):
        """The records, every unit's estimate and ration now, its withdrawals, the store's book, what was acknowledged, the log."""
        units = list(Tank.objects.all())
        records = sorted((record.unit.code, record.target, record.date, str(record.time), record.feed.code, record.amount_kg, record.meals,
                          record.notes, record.high_rate_ack) for record in FeedingRecord.objects.select_related('unit', 'feed'))
        days = read.project([unit.pk for unit in units], [(unit.pk, self.today) for unit in units], measured_from=True).days
        fish = sorted((str(unit_id), share.batch_id, share.biomass_kg, share.left_kg, share.fed_kg) for (unit_id, _day), day in days.items()
                      if day is not None for share in day.shares)
        held = {unit.code: sorted((str(each.batch_id), str(each.until)) for each in self.held(unit)) for unit in units}
        store = sorted((row.location.code, row.lot.number, row.quantity) for row in store_read.buckets())
        gone = sorted((str(ack.batch_id), ack.warning, str(ack.until), ack.record_label) for ack in WithdrawalAcknowledgement.objects.all())
        log = sorted((entry.action, entry.severity, entry.entity_label, str(sorted((key, str(value)) for key, value in
                                                                                    entry.changes.items())))
                     for entry in AuditLog.objects.filter(entity_type='feeding record'))
        return {'records': records, 'fish': fish, 'held': held, 'store': store, 'acknowledged': gone, 'log': log,
                'problems': integrity.problems()}

    def test_what_a_round_leaves_is_what_the_same_feedings_one_by_one_leave(self):
        """Every other farm is fed no medicine: its rows are written inside the one guard of the round (services.Held)."""
        asked, fed, drew = {True: set(), False: set()}, set(), 0
        for seed in range(4):
            cured = bool(seed % 2)
            with self.subTest(seed=seed), transaction.atomic():
                rows, left = self.farm(random.Random(seed), [self.feed, self.small, *([self.cure] if cured else [])]), []
                before = self.state()['store']
                for record in (self.together, self.one_by_one):
                    inside = transaction.savepoint_create()
                    questions = record(rows)
                    left.append({**self.state(), 'questions': questions})
                    transaction.savepoint_rollback(inside)
                self.assertEqual(left[0], left[1])
                self.assertEqual(left[0]['problems'], [])
                drew += left[0]['store'] != before
                asked[cured] |= {what for *_row, answers in left[0]['questions'] for what in answers}
                fed |= {feed for *_row, feed, _kilos, _meals, _notes, _ack in left[0]['records']}
                transaction.set_rollback(True)
        # the farms did bring in both questions and every feed, and the store's lots were drawn from
        self.assertEqual((asked, fed), ({True: {'ack', 'withdrawal_ack'}, False: {'ack'}}, {'GR-4', 'GR-2', 'MED-1'}))
        self.assertGreater(drew, 2)


class AllOrNothingTests(RoundCase):
    def test_a_round_writes_all_or_nothing(self):
        rows = [services.FedRow(self.t1, PRODUCTION, self.feed, D(2)), services.FedRow(self.t2, PRODUCTION, self.feed, D(150))]
        with self.assertRaises(RowsRefused) as caught:
            services.record_feeding_round(self.user, day=self.today, rows=rows)
        self.assertEqual((list(caught.exception.rows), self.fed(), EntryKey.objects.count()), ([1], [], 0))
        for wrong in ([], [rows[0], rows[0]]):
            with self.assertRaises(ValidationError):
                services.record_feeding_round(self.user, day=self.today, rows=wrong)


class BudgetTests(RoundCase):
    """The page reads once whatever its rows, and a row costs less than half of the same feeding recorded alone."""

    def counted(self, call):
        with CaptureQueriesContext(connection) as queries:
            call()
        return len(queries)

    @one_sum_of_the_fish
    def test_the_page_reads_the_same_for_two_rows_and_for_twelve(self):
        self.ration()
        self.record('1', days_ago=0)
        self.opened()
        few = self.counted(self.opened)
        for number in range(10):
            unit = make_unit(f'B-{number:02d}', self.hall)
            self.stock(unit, count=500)
            self.ration(unit)
            self.record('1', days_ago=0, unit=unit)
        self.assertEqual(len(self.opened().context['rows']), 12)
        self.assertEqual(self.counted(self.opened), few)

    def test_a_row_costs_less_than_half_of_the_record_alone(self):
        units = [make_unit(f'B-{number:02d}', self.hall) for number in range(8)]
        for unit in units:
            self.stock(unit, count=500)
        answer = Answer('', shown=frozenset())
        rows = [services.FedRow(unit, PRODUCTION, self.feed, D(1), answer=answer) for unit in units]

        def alone(row):
            return lambda: services.record_feeding(self.user, unit=row.unit, day=self.today, feed=self.feed, amount_kg=D(1), answer=answer)
        alone(rows[0])()
        one = self.counted(alone(rows[1]))
        two = self.counted(lambda: services.record_feeding_round(self.user, day=self.today, rows=rows[2:4]))
        four = self.counted(lambda: services.record_feeding_round(self.user, day=self.today, rows=rows[4:8]))
        self.assertLessEqual((four - two) / 2, one / 2, (one, two, four))


class TurnsTests(TransactionTestCase):
    """Two people save rounds of the same units at once, their rows in opposite order: they take turns, in one order of locks, and
    the second is asked about what the first recorded meanwhile."""

    serialized_rollback = True

    def setUp(self):
        self.user = get_user_model().objects.create_user('ali', 'ali@example.com', 'x')
        self.user.groups.add(role('Keeper', *STOCK_KEEPER, *FEEDING_KEEPER))
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.hall = ProductionDepartment.objects.create(site=site, name='Hall A', code='HA')
        self.units = [make_unit(f'T-{number:02d}', self.hall) for number in range(4)]
        for unit in self.units:
            stock_fish(self.user, unit, count=100)
        self.feed = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower')

    def at_once(self, **answer):
        rows = [services.FedRow(unit, PRODUCTION, self.feed, D('0.1'), **answer) for unit in self.units]
        today, start, results = stock_services.local_today(self.units[0]), threading.Barrier(2), []

        def run(own):
            try:
                start.wait(30)
                services.record_feeding_round(self.user, day=today, rows=own)
                results.append('ok')
            except RowsRefused as refused:
                results.append(sorted({name for error in refused.rows.values() for name in error.message_dict}))
            except Exception as error:          # noqa: BLE001 - the outcome is what the test is about
                results.append(f'{type(error).__name__}: {str(error)[:100]}')
            finally:
                connections.close_all()
        threads = [threading.Thread(target=run, args=(own,)) for own in (rows, rows[::-1])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        return sorted(results, key=str), FeedingRecord.objects.count()

    def test_two_rounds_at_once_take_turns(self):
        self.assertEqual(self.at_once(), (['ok', 'ok'], 8))

    def test_the_second_of_two_who_saw_nothing_recorded_is_asked(self):
        results, count = self.at_once(answer=Answer('', shown=frozenset()))
        self.assertEqual((results, count), ([['unusual_ack'], 'ok'], 4))


class LooksTests(LookPages, RoundCase):
    def test_the_new_look_says_all_the_classic_page_says(self):
        self.ration()
        self.record('1', days_ago=0)
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language), one_moment():
                self.assert_page_says_all(self.url(), language=language)
        with one_moment():
            self.assert_page_says_all(self.url(site=self.fjord.pk))
            self.assert_page_says_all(reverse(ROUND))

    def test_a_refused_round_is_drawn_in_both_looks(self):
        page = self.opened()
        for look in ('classic', 'next'):
            self.client.get(self.url(ui=look))
            answer = self.post(self.sent(page, [(self.t1, {'amount_kg': '60', 'feed': self.feed})]))
            self.assertContains(answer, 'is 12.0 % of the 500.0 kg estimated in T-01', status_code=422)
            self.assertEqual('data-ui="next"' in answer.content.decode(), look == 'next')


class PlacesFoldTests(RoundCase):
    """Every round (templates/farm/round.html): whoever walks the hall chose the places once, so on a phone they stand behind one
    button that names them (frontend/test/rounds.browser.test.ts holds where it is drawn and what is in sight)."""
    BUTTON = re.compile(r'<details class="ui-filters"( open)?><summary class="ui-btn">([^<]*)<')
    ROUNDS = ('farm:feeding_round', 'farm:mortality_round', 'farm:water_round')

    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x'))

    def buttons(self, view, look, **query):
        address = '&'.join(f'{key}={value}' for key, value in {'ui': look, **query}.items())
        page = self.client.get(f'{reverse(view)}?{address}').content.decode()
        self.assertIn('<select name="site"', page)
        return self.BUTTON.findall(page)

    def test_the_places_stand_behind_a_button_that_names_them_once_there_are_rows(self):
        hall = self.t1.production_department
        point_of(self.t1)                                       # a row of the water round
        for view in self.ROUNDS:
            for look in ('classic', 'next'):
                with self.subTest(view=view, look=look):
                    more = ' · Parameters' if view == 'farm:water_round' else ''         # chosen there too
                    self.assertEqual(self.buttons(view, look, site=self.bergen.pk), [('', f'{self.bergen.name}{more}')])
                    self.assertEqual(self.buttons(view, look, site=self.bergen.pk, production_department=hall.pk),
                                     [('', f'{self.bergen.name} · {hall.name}{more}')])
                    self.assertEqual(self.buttons(view, look), [], 'nothing is chosen')
                    self.assertEqual(self.buttons(view, look, site=self.fjord.pk, production_department=hall.pk), [], 'an error')

    def test_too_many_rows_leave_the_places_open(self):
        with mock.patch('farm.feeding.feeding_round.ROUND_ROWS', 1):
            self.assertEqual(self.buttons(ROUND, 'next', site=self.bergen.pk), [])
