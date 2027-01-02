"""The mortality round (the suggestions, C1): the day's dead of a site, a production department or a system on one page
(farm/stock/mortality_round.py), posted through the page and checked against the stored rows. What one dialog asks or refuses
stands on its own row with what was typed kept, a round sent twice is recorded once, what somebody else recorded meanwhile is
said, and the sums after it are those of the same records made one by one."""
import random
import threading
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.crud import DRAFT
from core.models import AuditLog, EntryKey
from core.testing import LookPages, one_moment

from ..health.withdrawal import WithdrawalChanged
from ..models import (
    HandlingAcknowledgement, MortalityLimit, ProductionDepartment, Site, StockMovement, StockOperation, System, Tank,
    WithdrawalAcknowledgement,
)
from ..stock import integrity, read, services
from ..stock.dates import site_today
from .helpers import no_rise_judged, role, stock_fish
from .test_stock import STOCK_KEEPER, make_unit
from .test_stock_at_once import AtOnceCase
from .test_withdrawal_combined import CombinedTestCase

TYPED = ('count', 'cause', 'notes')


class Walked:
    """A round opened in the page and sent as the browser sends it: every field of the page, and what was typed."""

    def url(self, **query):
        where = {'site': self.bergen.pk, **query}
        return reverse('farm:mortality_round') + '?' + '&'.join(f'{key}={value}' for key, value in where.items() if value)

    def opened(self, client=None, **query):
        page = (client or self.client).get(self.url(**query))
        self.assertEqual(page.status_code, 200)
        return page

    @staticmethod
    def row(page, unit, batch=None):
        [found] = [row for row in page.context['rows'] if row.unit.pk == unit.pk and batch in (None, row.batch)]
        return found

    @staticmethod
    def sent(page, rows=(), **header):
        """What the page sends: its fields as drawn, with `rows` ([(unit, batch or None, {name: typed})]) and the header's."""
        drawn = page.context['header']
        data = {name: drawn[name].value() for name in ('token', 'opened_on', 'date')}
        data = {name: value.isoformat() if hasattr(value, 'isoformat') else str(value) for name, value in data.items()}
        for row in page.context['rows']:
            data.update({row.add_prefix(name): str(row[name].value() or '') for name in (*TYPED, 'shown_mark')})
        for unit, batch, typed in rows:
            row = Walked.row(page, unit, batch)
            data.update({row.add_prefix(name): value for name, value in typed.items()})
        return {**data, **header}

    def post(self, data, client=None, **query):
        return (client or self.client).post(self.url(**query), data)

    def dead(self):
        """[(unit, batch, fish, cause, notes, day)] of every live mortality."""
        return sorted((line.unit.code, line.batch.code, -line.count_delta, line.reason, line.operation.notes, line.operation.date)
                      for line in StockMovement.objects.filter(kind='mortality', operation__is_deleted=False)
                      .select_related('unit', 'batch', 'operation'))

    def assertRefused(self, answer):
        self.assertEqual((answer.status_code, self.dead()), (422, self.before), getattr(answer, 'url', ''))
        return answer

    def errors(self, answer):
        """{unit: {field: messages}} of the rows that say something."""
        return {row.unit.code: {name: list(said) for name, said in row.errors.items()}
                for row in answer.context['rows'] if row.errors}


class RoundCase(Walked, AtOnceCase):
    """Hall A: 1000 fish of 100 g in T-01 since ten days, 500 of another batch in T-02; T-03 empty. Kari keeps the stock too."""

    def setUp(self):
        super().setUp()
        no_rise_judged()
        self.second = self.stock(self.t2, count=500, weight='80', days_ago=8)
        self.before = []


class PageTests(RoundCase):
    def test_a_row_for_each_batch_in_a_unit_with_fish_of_the_places_chosen(self):
        beside = self.stock(self.t2, count=50, weight='80', days_ago=3)
        other = ProductionDepartment.objects.create(site=self.bergen, name='Hall B', code='HB')
        system = System.objects.create(site=self.bergen, name='RAS 1', code='R1')
        far = make_unit('T-09', other, system=system)
        self.stock(far, count=10)
        self.stock(make_unit('S-01', self.sea), count=10)
        listed = lambda **query: [(row.unit.code, row.batch) for row in self.opened(**query).context['rows']]
        hall = [('T-01', self.batch), ('T-02', self.second), ('T-02', beside)]
        self.assertEqual(listed()[:3], hall)
        self.assertEqual([code for code, _batch in listed()], ['T-01', 'T-02', 'T-02', 'T-09'])
        self.assertEqual(listed(production_department=self.hall.pk), hall)
        self.assertEqual([code for code, _batch in listed(system=system.pk)], ['T-09'])
        self.assertEqual(listed(site=''), [])

    def test_what_is_recorded_of_the_day_stands_in_the_row(self):
        self.mortality(self.batch, 3, days_ago=0, cause='oxygen')
        self.mortality(self.batch, 9, days_ago=1)
        services.void(self.user, self.mortality(self.second, 4, days_ago=0, unit=self.t2), 'the wrong unit')
        page = self.opened()
        [said] = self.row(page, self.t1).recorded
        self.assertRegex(said, r'^3 fish · Low oxygen · ali \d')
        self.assertContains(page, f'Recorded already on {services.shown_date(self.today)}: {said}')
        self.assertEqual(self.row(page, self.t2).recorded, [])

    def test_no_row_says_why(self):
        self.assertContains(self.client.get(reverse('farm:mortality_round')), 'Choose a site to list its units with fish.')
        self.assertContains(self.opened(site=self.tromso.pk), 'There are no fish to record on in these units.')

    def test_production_units_leads_to_it_with_the_site(self):
        units = reverse('farm:production_units')
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(units, {'ui': look}), f'href="{reverse("farm:mortality_round")}"')   # two sites
            self.assertContains(self.client.get(units, {'site': self.bergen.pk, 'ui': look}),
                                f'href="{reverse("farm:mortality_round")}?site={self.bergen.pk}"')

    def test_who_may_not_record_has_no_button_and_no_page(self):
        reader = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        reader.groups.add(role('Reader', 'view_stockoperation', 'view_tank'))
        data = self.sent(self.opened(), [(self.t1, None, {'count': '2'})])
        self.client.force_login(reader)
        self.assertNotContains(self.client.get(reverse('farm:production_units')), reverse('farm:mortality_round'))
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.post(data).status_code, 403)
        self.assertEqual(self.dead(), [])


class RecordTests(RoundCase):
    def test_each_row_with_a_number_is_the_mortality_of_its_unit(self):
        beside = self.stock(self.t2, count=50, weight='80', days_ago=3)
        answer = self.post(self.sent(self.opened(), [
            (self.t1, None, {'count': '3', 'cause': 'oxygen'}),
            (self.t2, beside, {'count': '2', 'cause': 'other', 'notes': 'Jumped out'})]))
        self.assertRedirects(answer, f'{reverse("farm:production_units")}?site={self.bergen.pk}', fetch_redirect_response=False)
        self.assertEqual(self.dead(), [('T-01', self.batch.code, 3, 'oxygen', '', self.today),
                                       ('T-02', beside.code, 2, 'other', 'Jumped out', self.today)])
        [said] = self.said(answer)
        self.assertTrue(said.startswith('Mortality recorded: 5 fish in 2 units. T-01 now: 997 fish, mean weight 100 g ('), said)
        self.assertIn('T-02 now: 548 fish', said)
        logged = AuditLog.objects.filter(entity_type='stock operation', action='create').order_by('-created_at')[:2]
        self.assertEqual([(entry.user, entry.severity == 'critical') for entry in logged], [(self.user, False)] * 2)
        self.assertStockAddsUp()

    def test_an_empty_row_is_not_recorded_and_0_is_the_days_round_of_its_unit(self):
        """What 0 and an empty row are kept as: farm/tests/test_unit_rounds.py."""
        answer = self.post(self.sent(self.opened(), [(self.t1, None, {'count': '1'}), (self.t2, None, {'count': '0'})]))
        self.assertEqual(self.dead(), [('T-01', self.batch.code, 1, 'unknown', '', self.today)])
        self.assertIn('Looked, none dead: T-02.', self.said(answer)[0])

    def test_a_round_without_a_number_records_nothing_and_says_so(self):
        answer = self.assertRefused(self.post(self.sent(self.opened())))
        self.assertEqual(answer.context['header'].non_field_errors(), [
            'Enter the number of dead fish on at least one row, or 0 where you looked and found none.'])

    def test_a_cause_or_a_remark_without_a_number_is_not_lost(self):
        for typed in ({'notes': 'Gasping'}, {'cause': 'oxygen'}, {'count': '0', 'notes': 'Gasping'}):
            with self.subTest(typed=typed):
                answer = self.assertRefused(self.post(self.sent(self.opened(), [
                    (self.t1, None, {'count': '1'}), (self.t2, None, typed)])))
                self.assertEqual(self.errors(answer), {'T-02': {'count': [
                    'Enter the number of dead fish: a cause, a remark, a weight or a health event is kept with dead fish only.']}})

    def test_ten_rows_two_of_them_wrong(self):
        """Nothing is saved, both are said at once, each on its own row, and everything typed on the ten is still there."""
        units = [make_unit(f'U-{number:02d}', self.hall) for number in range(10)]
        for unit in units:
            self.stock(unit, count=200, weight='50')
        typed = [(unit, None, {'count': str(number + 1), 'cause': 'stress', 'notes': f'Remark {number}'})
                 for number, unit in enumerate(units)]
        wrong = [*typed]
        wrong[3] = (units[3], None, {'count': '201', 'cause': 'stress', 'notes': 'Remark 3'})
        wrong[7] = (units[7], None, {'count': '8', 'cause': 'other', 'notes': ''})
        page = self.opened()
        answer = self.assertRefused(self.post(self.sent(page, wrong)))
        said = self.errors(answer)
        self.assertEqual(list(said), ['U-03', 'U-07'])
        self.assertIn('200 fish', said['U-03']['count'][0])
        self.assertEqual(said['U-07'], {'notes': ['Say what it was: the reason is “other”.']})
        for unit, _batch, fields in wrong:
            row = self.row(answer, unit)
            self.assertEqual({name: row[name].value() for name in fields}, fields)
        self.assertEqual(self.post(self.sent(answer, typed)).status_code, 302)
        self.assertEqual([(unit, fish) for unit, _batch, fish, *_rest in self.dead()],
                         [(f'U-{number:02d}', number + 1) for number in range(10)])

    def test_the_day_is_the_sites_own_and_wrong_ones_are_said_once_above_the_rows(self):
        rows = [(self.t1, None, {'count': '1'}), (self.t2, None, {'count': '1'})]
        for day, said in ((self.day(-1), 'The date cannot be in the future.'), (self.day(400), 'Operations can be dated at most')):
            answer = self.assertRefused(self.post(self.sent(self.opened(), rows, date=day.isoformat())))
            self.assertIn(said, answer.context['header'].errors['date'][0])
            self.assertEqual(self.errors(answer), {})
        type(self.bergen).objects.filter(pk=self.bergen.pk).update(timezone='Pacific/Kiritimati')
        here = site_today(type(self.bergen).objects.get(pk=self.bergen.pk))
        page = self.opened()
        self.assertEqual(page.context['header']['date'].value(), here)
        self.post(self.sent(page, rows))
        self.assertEqual({day for *_rest, day in self.dead()}, {here})

    def test_a_changed_day_draws_the_rows_again_with_what_is_recorded_on_it_and_what_was_typed(self):
        self.mortality(self.batch, 7, days_ago=1)
        page = self.opened()
        data = self.sent(page, [(self.t1, None, {'count': '2', 'cause': 'oxygen', 'notes': 'Netted'})],
                         date=services.shown_date(self.day(1)))
        answer = self.post({**data, DRAFT: 'date'})
        self.assertEqual((answer.status_code, len(self.dead())), (200, 1))
        row = self.row(answer, self.t1)
        self.assertEqual([row[name].value() for name in TYPED], ['2', 'oxygen', 'Netted'])
        self.assertTrue(row.recorded[0].startswith('7 fish · Disease · ali '))
        self.assertEqual(str(answer.context['header']['token'].value()), data['token'])
        self.assertContains(answer, 'data-refresh="_draft"')
        self.assertEqual(self.post(self.sent(answer)).status_code, 302)             # nothing is asked: it was shown
        self.assertEqual(self.dead()[0][2:], (2, 'oxygen', 'Netted', self.day(1)))

    def test_too_many_rows_ask_for_a_department(self):
        with mock.patch.object(services, 'ROUND_ROWS', 1):
            page = self.opened()
            self.assertEqual((page.context['rows'], page.context['scope'].non_field_errors()),
                             ([], ['More than 1 rows: choose a production department or a system.']))


class QuestionTests(RoundCase):
    def test_a_question_stands_on_its_row_and_its_tick_answers_it_alone(self):
        rows = [(self.t1, None, {'count': '300'}), (self.t2, None, {'count': '2'})]
        page = self.opened()
        answer = self.assertRefused(self.post(self.sent(page, rows)))
        said = self.errors(answer)
        self.assertEqual(list(said), ['T-01'])
        self.assertIn('300 fish is 30 % of the 1,000 fish', said['T-01']['unusual_ack'][0])
        box = self.row(answer, self.t1)['unusual_ack']
        self.assertContains(answer, 'The figures are right', count=1, status_code=422)
        ticked = {box.html_name: box.field.widget.fingerprint}
        other = {**self.sent(answer), self.row(answer, self.t2).add_prefix('unusual_ack'): box.field.widget.fingerprint}
        self.assertRefused(self.post(other))                                        # the tick of another row answers nothing
        changed = {**self.sent(answer, [(self.t1, None, {'count': '400'})]), **ticked}
        self.assertIn('400 fish is 40 %', self.errors(self.assertRefused(self.post(changed)))['T-01']['unusual_ack'][0])
        self.assertEqual(self.post({**self.sent(answer), **ticked}).status_code, 302)
        self.assertEqual([each[2] for each in self.dead()], [300, 2])
        second, first = AuditLog.objects.filter(entity_type='stock operation', action='create').order_by('-created_at')[:2]
        self.assertEqual((first.severity == 'critical', second.severity == 'critical'), (True, False))
        self.assertIn('300 fish is 30 %', first.changes['Unusual figures confirmed'][1])
        self.assertNotIn('Unusual figures confirmed', second.changes)

    def test_a_page_left_open_since_yesterday_asks_as_the_dialog_does(self):
        day = self.day(1).isoformat()
        answer = self.assertRefused(self.post(self.sent(self.opened(), [(self.t1, None, {'count': '2'})], date=day, opened_on=day)))
        self.assertIn('is still dated that day; today is', self.errors(answer)['T-01']['unusual_ack'][0])
        again = self.sent(answer, date=self.today.isoformat())                       # the day put right: nothing is asked
        self.assertEqual(self.post(again).status_code, 302)
        self.assertEqual(self.dead()[0][-1], self.today)

    def test_what_somebody_else_recorded_meanwhile_is_said_on_the_row(self):
        page = self.opened()
        services.record_mortality(self.other, unit=self.t1, batch=self.batch, day=self.today, count=5, cause='oxygen')
        self.before = self.dead()
        rows = [(self.t1, None, {'count': '2'}), (self.t2, None, {'count': '1'})]
        answer = self.assertRefused(self.post(self.sent(page, rows)))
        said = self.errors(answer)
        self.assertEqual(list(said), ['T-01'])
        [asked] = said['T-01']['unusual_ack']
        self.assertRegex(asked, r'is no longer what this page showed you\. Recorded now: 5 fish · Low oxygen · kari \d')
        self.assertTrue(self.row(answer, self.t1).recorded[0].startswith('5 fish · Low oxygen · kari '))       # the row shows it now
        box = self.row(answer, self.t1)['unusual_ack']
        self.assertEqual(self.post({**self.sent(answer), box.html_name: box.field.widget.fingerprint}).status_code, 302)
        self.assertEqual([each[2] for each in self.dead()], [2, 5, 1])
        self.assertEqual(AuditLog.objects.filter(severity='critical', entity_type='stock operation').count(), 1)

    def test_what_was_shown_and_voided_meanwhile_is_said_too(self):
        """The 5 that stood in the row were left out of the count: they are not recorded any more."""
        shown = services.record_mortality(self.other, unit=self.t1, batch=self.batch, day=self.today, count=5, cause='oxygen')
        page = self.opened()
        services.void(self.other, shown, 'the wrong unit')
        answer = self.assertRefused(self.post(self.sent(page, [(self.t1, None, {'count': '2'})])))
        self.assertIn('Recorded now: nothing.', self.errors(answer)['T-01']['unusual_ack'][0])

    def test_the_same_fish_are_asked_about_once(self):
        page = self.opened()
        services.record_mortality(self.other, unit=self.t1, batch=self.batch, day=self.today, count=5, cause='unknown')
        self.before = self.dead()
        answer = self.assertRefused(self.post(self.sent(page, [(self.t1, None, {'count': '5'})])))
        [asked] = self.errors(answer)['T-01']['unusual_ack']
        self.assertIn('The same is recorded already: Mortality of', asked)
        answer = self.assertRefused(self.post(self.sent(self.opened(), [(self.t1, None, {'count': '5'})])))      # shown, and typed again
        self.assertEqual(len(self.errors(answer)['T-01']['unusual_ack']), 1)

    def test_a_row_whose_fish_left_meanwhile_keeps_what_was_typed(self):
        page = self.opened()
        data = self.sent(page, [(self.t1, None, {'count': '2'}), (self.t2, None, {'count': '4', 'notes': 'Netted'})])
        services.record_transfer(self.other, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 500)],
                                 reason='density')
        answer = self.assertRefused(self.post(data))
        row = self.row(answer, self.t2, self.second)
        self.assertEqual((row.share, row['count'].value(), row['notes'].value()), (None, '4', 'Netted'))
        self.assertEqual(list(self.errors(answer)), ['T-02'])
        self.assertContains(answer, 'not in the unit any more', status_code=422)
        self.assertIsNotNone(self.row(answer, self.t3, self.second).share)                  # where they are now

    def test_a_row_whose_unit_is_gone_is_said_above_the_others(self):
        page = self.opened()
        data = self.sent(page, [(self.t1, None, {'count': '2'}), (self.t2, None, {'count': '4'})])
        services.record_transfer(self.other, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 500)],
                                 reason='density')
        Tank.objects.get(pk=self.t2.pk).soft_delete(self.other)
        answer = self.assertRefused(self.post(data))
        [said] = answer.context['header'].non_field_errors()
        self.assertIn('on a row that is no longer here (4)', said)
        self.assertEqual(self.row(answer, self.t1)['count'].value(), '2')
        self.assertEqual(self.post(self.sent(answer)).status_code, 302)                      # the rest, pressed again
        self.assertEqual([each[2] for each in self.dead()], [2])


class SentTwiceTests(RoundCase):
    """With two rows more that recorded nothing: one left as it was drawn, one with 0."""

    def setUp(self):
        super().setUp()
        self.none_dead = make_unit('T-05', self.hall)
        self.stock(make_unit('T-04', self.hall), count=50)
        self.stock(self.none_dead, count=50)

    def test_a_round_sent_again_after_its_answer_was_lost_is_recorded_once(self):
        data = self.sent(self.opened(), [(self.t1, None, {'count': '3'}), (self.t2, None, {'count': '2'}),
                                         (self.none_dead, None, {'count': '0'})])
        self.assertEqual(self.post(data).status_code, 302)
        recorded = self.dead()
        answer = self.post(data)
        self.assertEqual((answer.status_code, self.dead()), (302, recorded))
        self.assertIn('Already recorded; nothing more was saved.', self.said(answer)[-1])
        self.assertEqual(EntryKey.objects.filter(entity_type='farm.stockoperation', sent__isnull=False).count(), 2)

    def test_a_change_before_sending_again_is_told_it_was_not_saved(self):
        data = self.sent(self.opened(), [(self.t1, None, {'count': '3'}), (self.t2, None, {'count': '2'})])
        self.post(data)
        recorded = self.dead()
        name = next(key for key in data if key.startswith('dead-') and key.endswith('-count') and data[key] == '3')
        for typed in ('30', ''):                                                    # another number; taken out again
            answer = self.post({**data, name: typed})
            self.assertEqual(self.dead(), recorded)
            self.assertRegex(self.said(answer)[-1], r'already recorded with Row 1, Dead fish: 3(; Row 1, Cause: Unknown)?; '
                                                    r'your change was NOT saved')


class WithdrawalTests(Walked, CombinedTestCase):
    """The guard of the medicine withdrawals asks on the row it is about: B moved in beside 500 held fish of A in T-03 and is held
    with them. That all 500 died the day before B came frees B."""

    def setUp(self):
        super().setUp()
        no_rise_judged()

    def test_the_withdrawal_question_stands_on_its_row(self):
        self.transfer(self.a, self.t1, [(self.t3, 500)], days_ago=4)
        change = self.change_of(self.transfer, self.b, self.t2, [(self.t3, 3000)], days_ago=3)
        self.transfer(self.b, self.t2, [(self.t3, 3000)], days_ago=3, withdrawal_ack=change.fingerprint)
        self.assertEqual([held.until for held in self.held(self.t3)], [self.until])
        self.before = self.dead()
        acknowledged = HandlingAcknowledgement.objects.count()
        day = self.day(4).isoformat()
        page = self.post({**self.sent(self.opened(), date=day), DRAFT: 'date'})
        answer = self.assertRefused(self.post(self.sent(page, [(self.t3, self.a, {'count': '500'}), (self.t1, self.a, {'count': '1'})])))
        row = self.row(answer, self.t3, self.a)
        self.assertEqual(list(self.errors(answer)), ['T-03'])
        self.assertIsNotNone(row.withdrawal_change)
        name = row.add_prefix('withdrawal_ack')
        self.assertContains(answer, f'name="{name}" value="{row.withdrawal_change.fingerprint}"', count=1, status_code=422)
        self.assertEqual(self.post({**self.sent(answer), name: row.withdrawal_change.fingerprint}).status_code, 302)
        self.assertEqual(sorted(each[2] for each in self.dead()), [1, 500])
        self.assertEqual(self.held(self.t3), [])
        self.assertGreaterEqual(HandlingAcknowledgement.objects.count(), acknowledged)


class OneByOneTests(Walked, CombinedTestCase):
    """Random units with one to three batches, some bathed with a medicine, some deaths recorded already: the round leaves what the
    same records made one by one leave, and asks what they ask."""

    def setUp(self):
        super().setUp()
        self.withdrawn = self.medicine(name='Alpha Max', days=7)

    def farm(self, draw):
        """[(unit, batch, count, cause, notes)] of the round of `self.days` days back."""
        rows, self.days = [], draw.randint(0, 3)
        for number in range(8):
            unit = make_unit(f'R-{number:02d}', self.hall)
            batches = [self.stock(unit, count=draw.randint(20, 900), weight=str(draw.randint(40, 90)), days_ago=days_ago)
                       for days_ago in [12, *(draw.randint(self.days, 12) for _batch in range(draw.choice([0, 0, 1, 2])))]]
            if draw.random() < .6:
                self.treat(self.withdrawn, draw.randint(4, 12), 4, units=[unit], method='bath')
            if self.days:                                   # fish that came after the day, held with those that were there
                self.going_on(self.stock, unit, count=30, days_ago=draw.randint(0, self.days - 1))
            for batch in batches:
                if draw.random() < .3:
                    self.mortality(batch, draw.randint(2, 4), days_ago=self.days, unit=unit)
            emptied = draw.choice([*batches, *batches, None])         # at most one of them dies out: its withdrawal ends for the others
            for batch in batches:
                cause = draw.choice(['unknown', 'disease', 'oxygen', 'other'])
                count = read.share_on(unit.pk, batch.pk, self.day(self.days)).count if batch == emptied else draw.choice([1, 1, 2, 5])
                if draw.random() < .8 or batch == emptied:
                    rows.append((unit, batch, count, cause, 'Seen' if cause == 'other' else ''))
        return rows

    def one_by_one(self, rows):
        asked = 0
        for unit, batch, count, cause, notes in rows:
            def record(**ack):
                return services.record_mortality(self.user, unit=unit, batch=batch, day=self.day(self.days), count=count,
                                                 cause=cause, notes=notes, **ack)
            try:
                record()
            except WithdrawalChanged as error:
                asked += 1
                record(withdrawal_ack=error.change.fingerprint)
        return asked

    def together(self, rows):
        """The round, its questions ticked as they come; how many rows were asked."""
        acks = {}
        while True:
            try:
                services.record_mortality_round(self.user, day=self.day(self.days), rows=[
                    services.DeadRow(*row, withdrawal_ack=acks.get(index)) for index, row in enumerate(rows)])
                return len(acks)
            except services.RowsRefused as refused:
                self.assertTrue(all(isinstance(error, WithdrawalChanged) for error in refused.rows.values()), refused)
                new = {index: error.change.fingerprint for index, error in refused.rows.items()}
                self.assertNotEqual({**acks, **new}, acks)
                acks.update(new)

    def state(self):
        """Every unit's fish, kilos, survival and withdrawals now, the lines of the day, what was acknowledged, the log."""
        stock = {unit.code: [(share.batch.pk, share.count, share.grams, share.deaths, share.survival) for share in held.shares]
                 for unit, held in ((held.unit, held) for held in read.stock_of(list(Tank.objects.all())).values())}
        held = {unit.code: sorted((str(each.batch_id), each.until) for each in self.held(unit)) for unit in Tank.objects.all()}
        lines = sorted((str(line.unit_id), str(line.batch_id), line.count_delta, line.reason, line.operation.notes)
                       for line in StockMovement.objects.filter(kind='mortality', operation__date=self.day(self.days))
                       .select_related('operation'))
        gone = sorted((str(ack.batch_id), ack.warning, ack.until, ack.record_label) for ack in WithdrawalAcknowledgement.objects.all())
        log = sorted((entry.action, entry.severity, entry.entity_label, str(sorted((key, str(value)) for key, value in
                                                                                    entry.changes.items())))
                     for entry in AuditLog.objects.filter(entity_type='stock operation'))
        return {'stock': stock, 'held': held, 'lines': lines, 'acknowledged': gone, 'log': log, 'problems': integrity.problems(),
                'status': sorted(Tank.objects.values_list('code', 'status'))}

    def test_the_sums_after_a_round_are_those_of_the_same_records_one_by_one(self):
        asked = 0
        for seed in range(6):
            with self.subTest(seed=seed), transaction.atomic():
                rows, left = self.farm(random.Random(seed)), []
                for record in (self.together, self.one_by_one):
                    inside = transaction.savepoint_create()
                    questions = record(rows)
                    left.append({**self.state(), 'questions': questions})
                    transaction.savepoint_rollback(inside)
                self.assertEqual(left[0], left[1])
                self.assertEqual((left[0]['problems'], len(left[0]['lines']) >= len(rows)), ([], True))
                asked += left[0]['questions']
                transaction.set_rollback(True)
        self.assertGreater(asked, 3)                # the farms did bring the withdrawals in


class AllOrNothingTests(RoundCase):
    def test_a_round_writes_all_or_nothing(self):
        rows = [services.DeadRow(self.t1, self.batch, 2, 'unknown'), services.DeadRow(self.t2, self.second, 501, 'unknown')]
        with self.assertRaises(services.RowsRefused) as caught:
            services.record_mortality_round(self.user, day=self.today, rows=rows)
        self.assertEqual((list(caught.exception.rows), self.dead()), ([1], []))
        for wrong in ([], [rows[0], rows[0]]):
            with self.assertRaises(ValidationError):
                services.record_mortality_round(self.user, day=self.today, rows=wrong)


class BudgetTests(RoundCase):
    """The page reads once whatever its rows, and a row costs less than half of the same mortality recorded alone."""

    def counted(self, call):
        with CaptureQueriesContext(connection) as queries:
            call()
        return len(queries)

    def test_the_page_reads_the_same_for_two_rows_and_for_twelve(self):
        self.opened()
        few = self.counted(self.opened)
        for number in range(10):
            unit = make_unit(f'B-{number:02d}', self.hall)
            self.mortality(self.stock(unit, count=50), 1, days_ago=0, unit=unit)
        self.assertEqual(len(self.opened().context['rows']), 12)
        self.assertEqual(self.counted(self.opened), few)

    def test_a_row_costs_less_than_half_of_the_record_alone(self):
        units = [make_unit(f'B-{number:02d}', self.hall) for number in range(8)]
        rows = [services.DeadRow(unit, self.stock(unit, count=50), 1, 'unknown', answer=services.unusual.Answer('', self.today))
                for unit in units]

        def alone(row):
            return lambda: services.record_mortality(self.user, unit=row.unit, batch=row.batch, day=self.today, count=1,
                                                     cause='unknown', answer=row.answer)
        alone(rows[0])()
        one = self.counted(alone(rows[1]))
        two = self.counted(lambda: services.record_mortality_round(self.user, day=self.today, rows=rows[2:4]))
        four = self.counted(lambda: services.record_mortality_round(self.user, day=self.today, rows=rows[4:8]))
        # the locks with what they read and the withdrawal guard, more than half of a record's statements, are the round's
        self.assertLessEqual((four - two) / 2, one / 2, (one, two, four))


    def test_the_mortality_limits_are_read_once_for_the_round(self):
        """The independent check's finding 4: with limits on file each row read them, the stock, the estimates and the week again, 19
        statements a row."""
        units = [make_unit(f'B-{number:02d}', self.hall) for number in range(12)]
        rows = [services.DeadRow(unit, self.stock(unit, count=500), 1, 'unknown', answer=services.unusual.Answer('', self.today))
                for unit in units]

        def a_row(of):
            two, four = (self.counted(lambda: services.record_mortality_round(self.user, day=self.today, rows=some)) for some in (of[:2], of[2:]))
            return (four - two) / 2
        without = a_row(rows[:6])
        for target in ('production', 'cleaner_fish'):
            MortalityLimit.objects.create(target=target, from_weight_g=0, day_warning=1, day_critical=2, week_warning=2, week_critical=4,
                                          least_dead=1)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(a_row(rows[6:]), without)
        of_table = {table: sum(f'FROM "{table}"' in query['sql'] for query in queries) for table in ('mortality_limits', 'unit_rounds')}
        self.assertEqual(of_table, {'mortality_limits': 2, 'unit_rounds': 2}, 'once for each of the two rounds')


class TurnsTests(Walked, TransactionTestCase):
    """Two people save rounds of the same units at once, their rows in opposite order: they take turns, in one order of locks,
    and both are recorded."""

    serialized_rollback = True

    def setUp(self):
        self.user = get_user_model().objects.create_user('ali', 'ali@example.com', 'x')
        self.user.groups.add(role('Stock keeper', *STOCK_KEEPER))
        self.bergen = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        self.units = [make_unit(f'T-{number:02d}', self.hall) for number in range(4)]
        self.batches = [stock_fish(self.user, unit, count=100) for unit in self.units]

    def test_two_rounds_at_once_take_turns(self):
        rows = [services.DeadRow(unit, batch, 1, 'unknown') for unit, batch in zip(self.units, self.batches)]
        today, start, results = services.local_today(self.units[0]), threading.Barrier(2), []

        def run(own):
            try:
                start.wait(30)
                services.record_mortality_round(self.user, day=today, rows=own)
                results.append('ok')
            except Exception as error:          # noqa: BLE001 - the outcome is what the test is about
                results.append(f'{type(error).__name__}: {str(error)[:100]}')
            finally:
                connections.close_all()
        threads = [threading.Thread(target=run, args=(own,)) for own in (rows, rows[::-1])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(results, ['ok', 'ok'])
        self.assertEqual(StockOperation.objects.filter(kind='mortality').count(), 8)
        self.assertEqual(set(read.unit_counts([unit.pk for unit in self.units]).values()), {98})


class LooksTests(LookPages, RoundCase):
    def test_the_new_look_says_all_the_classic_page_says(self):
        self.mortality(self.batch, 3, days_ago=0)
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language), one_moment():
                self.assert_page_says_all(self.url(), language=language)
        with one_moment():
            self.assert_page_says_all(reverse('farm:mortality_round'))

    def test_a_refused_round_is_drawn_in_both_looks(self):
        page = self.opened()
        for look in ('classic', 'next'):
            self.client.get(self.url(ui=look))
            answer = self.post(self.sent(page, [(self.t1, None, {'count': '300'})]))
            self.assertContains(answer, '300 fish is 30 %', status_code=422)
            self.assertEqual('data-ui="next"' in answer.content.decode(), look == 'next')
