"""The daily round of the units (farm/stock/looked.py; akvakulturdriftsforskriften §§ 12 and 16): "looked, none dead" is a record with
who and when, a unit with fish in which nobody is known to have looked today is said from the hour the farm sets, and a day without
dead fish says whether somebody looked."""
import threading
from datetime import datetime, time, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse

from config import attention
from config.control import stock as stock_signs
from core.crud import DRAFT
from core.models import AuditLog, PlatformSettings
from core.testing import CLOCK

from ..models import ProductionDepartment, Site, StockOperation, UnitRound
from ..models.site import zone_of
from ..stock import looked, read, said, services
from ..stock.dates import site_today
from .helpers import role, stock_fish
from .test_mortality_round import RoundCase
from .test_stock import make_unit
from .test_stock_typed_wrong import MODAL


class LookedCase(RoundCase):
    """T-01 and T-02 hold fish since days; the daily round is asked about from midnight on."""

    def setUp(self):
        super().setUp()
        PlatformSettings.objects.update(round_by_hour=0, round_named_until_hour=0)

    def kept(self, **where):
        """[(unit, day, who)] of every live "looked, none dead"."""
        return sorted(UnitRound.objects.filter(**where).values_list('unit__code', 'date', 'created_by__username'))

    def signs(self):
        """The Control centre's signs of the rounds: this farm has no mortality limits, which has a sign of its own."""
        return [sign.text for sign in stock_signs(self.admin) if 'mortality limit' not in sign.text]

    def missing(self, **options):
        return [unit.code for site in looked.missing(**options) for unit in site.units]


class RoundTests(LookedCase):
    def test_0_is_kept_as_the_days_round_of_its_unit_with_who_and_when(self):
        """The vet review's finding 6: a round of zeros was refused ("none dead is not a record")."""
        answer = self.post(self.sent(self.opened(), [(self.t1, None, {'count': '0'})]))
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(self.said(answer), ['Looked, none dead: T-01.'])
        self.assertEqual((self.kept(), self.dead(), StockOperation.objects.filter(kind='mortality').count()),
                         ([('T-01', self.today, 'ali')], [], 0))
        logged = AuditLog.objects.get(entity_type='round with none dead')
        self.assertEqual((logged.user, logged.action), (self.user, 'create'))
        row = self.row(self.opened(), self.t1)
        self.assertRegex(row.looked_said, r'^looked, none dead · ali \d\d:\d\d$')
        self.assertContains(self.opened(), row.looked_said)

    def test_the_dead_of_one_unit_and_none_in_another_are_saved_together_or_not_at_all(self):
        rows = [(self.t1, None, {'count': '300'}), (self.t2, None, {'count': '0'})]             # 30 %: asked about
        answer = self.assertRefused(self.post(self.sent(self.opened(), rows)))
        self.assertEqual(self.kept(), [])
        box = self.row(answer, self.t1)['unusual_ack']
        answer = self.post({**self.sent(answer, [(self.t2, None, {'count': '0'})]), box.html_name: box.field.widget.fingerprint})
        self.assertEqual((answer.status_code, self.kept()), (302, [('T-02', self.today, 'ali')]))
        self.assertIn('Mortality recorded: 300 fish in 1 unit. Looked, none dead: T-02.', self.said(answer)[0])

    def test_one_tick_says_it_of_every_row_left_empty(self):
        answer = self.post(self.sent(self.opened(), [(self.t1, None, {'count': '2'})], none_dead='on'))
        self.assertEqual((answer.status_code, self.kept()), (302, [('T-02', self.today, 'ali')]))
        self.assertEqual([each[:3] for each in self.dead()], [('T-01', self.batch.code, 2)])

    def test_the_tick_is_never_drawn_ticked_and_goes_when_the_day_is_changed(self):
        page = self.opened()
        self.assertFalse(page.context['header']['none_dead'].value())
        page = self.post({**self.sent(page, none_dead='on', date=self.day(1).isoformat()), DRAFT: 'date'})
        self.assertEqual(page.context['day'], self.day(1))
        self.assertFalse(page.context['header']['none_dead'].value())

    def test_an_empty_row_says_nothing(self):
        self.post(self.sent(self.opened(), [(self.t1, None, {'count': '2'})]))
        self.assertEqual((self.kept(), self.missing()), ([], ['T-02']))

    def test_none_dead_is_said_of_a_unit_and_not_of_a_batch_beside_dead_fish(self):
        beside = self.stock(self.t2, count=50, weight='80', days_ago=3)
        self.post(self.sent(self.opened(), [(self.t2, beside, {'count': '1'}), (self.t2, self.second, {'count': '0'})], none_dead='on'))
        self.assertEqual(self.kept(), [('T-01', self.today, 'ali')])

    def test_dead_fish_recorded_for_the_day_are_a_look_and_no_none_dead_is_kept_beside_them(self):
        self.mortality(self.batch, 3, days_ago=0)
        answer = self.post(self.sent(self.opened(), [(self.t1, None, {'count': '0'}), (self.t2, None, {'count': '0'})]))
        self.assertEqual(self.kept(), [('T-02', self.today, 'ali')])
        self.assertIn('Dead fish are recorded for that day in T-01', self.said(answer)[0])

    def test_sent_twice_or_by_two_people_it_is_one_record_of_who_looked_first(self):
        data = self.sent(self.opened(), none_dead='on')
        self.post(data)
        self.assertIn('Recorded already: T-01 · looked, none dead · ali', self.said(self.post(data))[-1])
        services_kept = self.kept()
        looked.record_none_dead(self.other, [self.t1, self.t2], self.today)
        self.assertEqual(self.kept(), services_kept)
        self.assertEqual(AuditLog.objects.filter(entity_type='round with none dead').count(), 2)

    def test_a_round_left_open_overnight_is_asked_about(self):
        day = self.day(1).isoformat()
        answer = self.assertRefused(self.post(self.sent(self.opened(), none_dead='on', date=day, opened_on=day)))
        self.assertEqual(self.kept(), [])
        self.assertIn('is still dated that day; today is', self.errors(answer)['T-01']['unusual_ack'][0])
        box = self.row(answer, self.t1)['unusual_ack']
        self.post({**self.sent(answer, none_dead='on'), box.html_name: box.field.widget.fingerprint})
        self.assertEqual([each[:2] for each in self.kept()], [('T-01', self.day(1)), ('T-02', self.day(1))])

    def test_a_unit_stocked_since_the_page_was_opened_is_not_said_to_be_looked_at(self):
        data = self.sent(self.opened(), none_dead='on')
        self.stock(self.t3, count=50, days_ago=0)
        self.post(data)
        self.assertEqual([each[0] for each in self.kept()], ['T-01', 'T-02'])

    def test_a_day_without_fish_or_ahead_is_refused(self):
        for units, day, word in (([self.t3], self.today, 'No fish were in T-03'),
                                 ([self.t1], self.today + timedelta(days=1), '')):
            with self.subTest(day=day), self.assertRaisesRegex(ValidationError, word):
                looked.record_none_dead(self.user, units, day)
        self.assertEqual(self.kept(), [])

    def test_who_may_not_record_cannot(self):
        reader = get_user_model().objects.create_user('ola', 'ola@example.com')
        reader.groups.add(role('Reader', 'view_stockoperation', 'view_tank'))
        with self.assertRaises(PermissionDenied):
            looked.record_none_dead(reader, [self.t1], self.today)


class DialogTests(LookedCase):
    """The unit's own dialog of the dead takes a 0."""

    def sent_dead(self, **fields):
        return self.client.post(reverse('farm:stock_mortality', args=[self.t1.pk]), self.data(
            batch=str(self.batch.pk), date=self.today.isoformat(), **fields), headers=MODAL)

    def test_0_is_the_units_round(self):
        answer = self.sent_dead(count='0', cause='unknown')
        self.assertEqual((answer.status_code, self.kept()), (204, [('T-01', self.today, 'ali')]))
        self.assertEqual(self.said(answer), ['Looked, none dead: T-01.'])
        self.assertEqual(self.sent_dead(count='0', cause='unknown').status_code, 204)
        self.assertEqual(len(self.kept()), 1)

    def test_0_with_a_cause_a_remark_or_a_weight_is_asked_for_its_number(self):
        for typed in ({'cause': 'oxygen'}, {'cause': 'unknown', 'notes': 'Gasping'}, {'cause': 'unknown', 'measured_weight_kg': '2'}):
            with self.subTest(typed=typed):
                answer = self.sent_dead(count='0', **typed)
                self.assertEqual((answer.status_code, self.kept()), (422, []))
                self.assertIn('is kept with dead fish only', answer.context['form'].errors['count'][0])

    def test_less_than_0_is_refused(self):
        self.assertEqual(self.sent_dead(count='-1', cause='unknown').status_code, 422)


class VoidTests(LookedCase):
    def setUp(self):
        super().setUp()
        [self.round] = looked.record_none_dead(self.other, [self.t1], self.today).new
        self.void_url = reverse('farm:unit_round_void', args=[self.round.pk])

    def test_a_wrong_one_is_voided_with_its_reason_and_the_day_is_one_nobody_looked_on(self):
        self.assertEqual(self.missing(), ['T-02'])
        for look in ('classic', 'next'):
            page = self.client.get(self.void_url, {'ui': look})
            for words in ('looked, none dead', 'kari'):
                self.assertContains(page, words)
        self.assertEqual(self.client.post(self.void_url, {'reason': ''}).status_code, 422)
        answer = self.client.post(self.void_url, {'reason': 'the wrong hall'})
        self.assertEqual(answer.status_code, 302)
        row = UnitRound.all_objects.get(pk=self.round.pk)
        self.assertEqual((row.is_deleted, row.void_reason, row.deleted_by), (True, 'the wrong hall', self.user))
        self.assertEqual(self.missing(), ['T-01', 'T-02'])
        looked.record_none_dead(self.user, [self.t1], self.today)                                # and is recorded again
        self.assertEqual(self.kept(), [('T-01', self.today, 'ali')])

    def test_who_may_not_void_has_no_link_and_no_page(self):
        self.assertContains(self.opened(), self.void_url)
        self.user.groups.set([role('Recorder', 'view_stockoperation', 'add_stockoperation', 'view_tank')])
        self.assertNotContains(self.opened(), self.void_url)
        self.assertEqual(self.client.post(self.void_url, {'reason': 'no'}).status_code, 403)
        self.assertEqual(len(self.kept()), 1)


class MissingTests(LookedCase):
    """Every unit with fish and no look today is said, after the hour the farm sets, wherever the day's work is read."""

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')

    def test_each_unit_with_fish_until_somebody_looked(self):
        self.assertEqual(self.missing(), ['T-01', 'T-02'])
        self.mortality(self.batch, 1, days_ago=0)
        self.assertEqual(self.missing(), ['T-02'])
        looked.record_none_dead(self.user, [self.t2], self.today)
        self.assertEqual(self.missing(), [])

    def test_yesterdays_look_is_none_of_today_and_fish_of_today_need_none(self):
        looked.record_none_dead(self.user, [self.t1], self.day(1))
        self.stock(self.t3, count=50, days_ago=0)
        self.assertEqual(self.missing(), ['T-01', 'T-02'])

    def test_a_unit_emptied_today_is_not_asked_of(self):
        services.record_transfer(self.user, source=self.t2, batch=self.second, day=self.today, legs=[(self.t3, 500)], reason='density')
        self.assertEqual(self.missing(), ['T-01'])                                # T-03's fish were seen as they came

    def test_it_is_said_from_the_hour_of_the_sites_day_on(self):
        PlatformSettings.objects.update(round_by_hour=14)
        for clock, units in ((time(13, 59), []), (time(14, 0), ['T-01', 'T-02'])):
            moment = datetime.combine(self.today, clock, tzinfo=zone_of(self.bergen))
            with self.subTest(clock=clock), mock.patch(CLOCK, return_value=moment):
                self.assertEqual((self.missing(), self.missing(early=True)), (units, ['T-01', 'T-02']))

    def test_the_overview_the_round_and_the_control_centre_name_them(self):
        [row] = attention.rounds(self.admin)
        self.assertEqual((row.kind, row.title, row.head), ('round', self.bergen.name, '2 units with no round today'))
        self.assertIn('in T-01, T-02', row.text)
        where = urlsplit(row.url)
        self.assertEqual((where.path, parse_qs(where.query)), (reverse('farm:mortality_round'), {'site': [str(self.bergen.pk)]}))
        self.assertIn(row, attention.asks(self.admin, [], '/'))
        self.assertEqual(self.signs(), ['2 units with no round today'])
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.client.get(reverse('production_home'), {'ui': look}), 'looked for dead fish today in T-01, T-02')
                self.assertContains(self.client.get(self.url(ui=look)), 'No round is recorded today in T-01, T-02')
        looked.record_none_dead(self.user, [self.t1, self.t2], self.today)
        self.assertEqual((attention.rounds(self.admin), self.signs()), ([], []))
        self.assertNotContains(self.opened(), 'data-missing-round')

    def test_who_only_reads_the_stock_is_sent_to_the_units_and_who_may_not_is_told_nothing(self):
        reader, nobody = (get_user_model().objects.create_user(name, f'{name}@example.com') for name in ('ola', 'per'))
        reader.groups.add(role('Reader', 'view_stockoperation', 'view_tank'))
        self.assertEqual(attention.rounds(reader)[0].url, reverse('farm:production_units'))
        self.assertEqual(attention.rounds(nobody), [])

    def test_the_drawer_says_whether_somebody_looked(self):
        drawer = lambda: self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': 'classic'})
        self.assertContains(drawer(), 'Nobody is recorded as having looked for dead fish in this unit today')
        looked.record_none_dead(self.user, [self.t1], self.today)
        self.assertContains(drawer(), 'looked, none dead · ali')
        [share] = read.stock_of([self.t1])[self.t1.pk].shares
        services.record_mortality(self.user, unit=self.t1, batch=share.batch, day=self.today, count=2, cause='unknown')
        self.assertContains(drawer(), '; at another look the same day: 2 dead')

    def test_the_hour_is_on_the_platforms_settings(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk]))
        self.assertContains(page, 'name="round_by_hour"')


class ForgottenTests(LookedCase):
    """The independent check's finding 6: a round nobody recorded was named on its own day only."""

    def setUp(self):
        super().setUp()
        PlatformSettings.objects.update(round_by_hour=12, round_named_until_hour=12)
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.at(8)

    def at(self, hour):
        self.enterContext(mock.patch(CLOCK, return_value=datetime.combine(self.today, time(hour), tzinfo=zone_of(self.bergen))))

    def forgotten(self):
        return [(unit.code, site.day) for site in looked.forgotten() for unit in site.units]

    def test_yesterdays_is_named_until_it_is_recorded_or_the_hour_has_come(self):
        yesterday = self.day(1)
        self.assertEqual((self.missing(), self.forgotten()), ([], [('T-01', yesterday), ('T-02', yesterday)]))
        looked.record_none_dead(self.user, [self.t1], yesterday)
        self.assertEqual(self.forgotten(), [('T-02', yesterday)])
        looked.record_none_dead(self.user, [self.t2], self.today)                 # today's look says nothing of yesterday
        self.assertEqual(self.forgotten(), [('T-02', yesterday)])
        PlatformSettings.objects.update(round_named_until_hour=8)
        self.assertEqual(self.forgotten(), [])
        PlatformSettings.objects.update(round_named_until_hour=24)
        self.at(23)
        self.assertEqual((self.missing(), self.forgotten()), (['T-01'], [('T-02', yesterday)]))
        self.mortality(self.second, 2, days_ago=1, unit=self.t2)
        self.assertEqual(self.forgotten(), [])

    def test_at_noon_the_days_own_round_takes_its_place(self):
        self.at(12)
        self.assertEqual((self.missing(), self.forgotten()), (['T-01', 'T-02'], []))

    def test_fish_that_came_yesterday_were_seen_as_they_came(self):
        self.stock(self.t3, count=50, days_ago=1)
        self.assertEqual([code for code, _day in self.forgotten()], ['T-01', 'T-02'])

    def test_it_is_said_where_todays_is_and_leads_to_yesterdays_round(self):
        [row] = attention.rounds(self.admin)
        said = services.shown_date(self.day(1))
        self.assertEqual((row.title, row.head), (self.bergen.name, '2 units with no round yesterday'))
        self.assertIn(f'having looked for dead fish yesterday, {said}, in T-01, T-02', row.text)
        self.assertEqual(self.signs(), ['2 units with no round yesterday'])
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.client.get(reverse('production_home'), {'ui': look}), f'dead fish yesterday, {said}, in T-01, T-02')
                self.assertContains(self.client.get(self.url(ui=look)), f'No round is recorded for yesterday, {said}, in T-01, T-02')
                drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': look})
                self.assertContains(drawer, 'having looked for dead fish in this unit yesterday')
        page = self.client.get(row.url)
        self.assertEqual(page.context['day'], self.day(1))
        answer = self.client.post(row.url, self.sent(page, [(self.t1, None, {'count': '0'}), (self.t2, None, {'count': '0'})]))
        self.assertEqual((answer.status_code, self.kept()), (302, [('T-01', self.day(1), 'boss'), ('T-02', self.day(1), 'boss')]))
        self.assertEqual(attention.rounds(self.admin), [])

    def test_a_day_in_the_address_that_is_none_is_today(self):
        for text in ('2026-13-45', 'soon', self.day(-1).isoformat()):
            self.assertEqual(self.opened(date=text).context['day'], self.today)


class DaysTests(LookedCase):
    """The days of the dead beside a unit: 0 where somebody looked and found none, a dash where nothing is known."""

    def found(self):
        units = [self.t1]
        return said.dead_said(read.deaths_lately(units, read.stock_of(units))[self.t1.pk])

    def test_0_is_a_day_somebody_looked_on(self):
        for back in (0, 2):
            looked.record_none_dead(self.user, [self.t1], self.day(back))
        words = ' '.join(map(str, self.found()))
        self.assertIn('looked today, none dead', words)
        self.assertIn('none dead, looked on 2 of 7 days', words)
        self.mortality(self.batch, 4, days_ago=3)
        _today, (_week, days) = self.found()
        self.assertTrue(days.endswith('· 4 · 0 · – · 0'), days)


class AtTheSameTimeTests(TransactionTestCase):
    """Two rounds of the same two units sent at once, the dead of the one where the other found none: both are saved, neither waits
    for the other for ever, and no unit has "none dead" beside its dead."""

    serialized_rollback = True

    def setUp(self):
        self.users = [get_user_model().objects.create_superuser(name, f'{name}@example.com', 'x') for name in ('ali', 'kari')]
        PlatformSettings.objects.update(round_by_hour=0)
        self.site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall A', code='HA')
        self.units = [make_unit(code, hall) for code in ('T-01', 'T-02')]
        self.batches = [stock_fish(self.users[0], unit) for unit in self.units]

    def test_neither_waits_for_the_other(self):
        today, start, failed = site_today(self.site), threading.Barrier(2), []

        def run(at):
            try:
                start.wait(10)
                looked.record_round(self.users[at], day=today, rows=[services.DeadRow(self.units[at], self.batches[at], 2, 'unknown', '')],
                                    none_dead=[self.units[1 - at]])
            except Exception as error:                # noqa: BLE001 - shown by the assertion
                failed.append(error)
            finally:
                connections.close_all()
        threads = [threading.Thread(target=run, args=(at,)) for at in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(failed, [])
        self.assertEqual(StockOperation.objects.filter(kind='mortality').count(), 2)
        self.assertEqual(looked.missing(), [])
