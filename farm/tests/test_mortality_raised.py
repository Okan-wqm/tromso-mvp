"""Raised mortality (farm/stock/raised.py): the dead of a day and of seven days against the farm's editable limits by the size
of the fish, read from the ledger wherever it is said: the question at the save, Production units, the unit's drawer, the
overviews, the Control centre and the alarms. A death entered late, corrected or voided moves all of them."""
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone, translation

from alarms.engine import run_once
from alarms.models import Alarm, ClearCause, Severity
from config import attention
from config.company import overview as company_overview
from config.company_props import overview_props
from config.control import CRITICAL, WARNING, stock as stock_signs
from core.models import AuditLog
from reports import due
from reports.models import ReportKind

from ..health import notices
from ..models import HealthEvent, MortalityLimit, Site
from ..stock import raised, services
from .helpers import make_species, no_round_asked, role
from .test_stock import make_unit
from .test_stock_typed_wrong import MODAL
from .test_stock_unusual import UnusualCase


class RaisedCase(UnusualCase):
    """50,000 fish of 100 g in T-02 since twenty days: raised above 0.05 % on a day and 0.35 % in seven days, critical above 0.5 %
    and 1 %."""

    def setUp(self):
        super().setUp()
        no_round_asked(self)
        self.big = self.stock(self.t2, count=50000, weight='100', days_ago=20)

    def die(self, count, days_ago=0, batch=None, unit=None, **fields):
        return self.mortality(batch or self.big, count, days_ago=days_ago, unit=unit or self.t2, **fields)

    def post_dead(self, count, days_ago=0, **fields):
        return self.client.post(reverse('farm:stock_mortality', args=[self.t2.pk]), self.data(
            batch=str(self.big.pk), count=str(count), cause='unknown', date=self.day(days_ago).isoformat(), **fields), headers=MODAL)

    def level(self, unit=None):
        found = raised.now().get((unit or self.t2).pk)
        return found and (found.level, found.span)


class AskedAtTheSaveTests(RaisedCase):
    def asked_of(self, answer):
        self.assertEqual(answer.status_code, 422, 'saved without a word')
        [said] = answer.context['form'].errors['unusual_ack']
        return said, {'unusual_ack': answer.context['form'].fields['unusual_ack'].widget.fingerprint}

    def test_a_count_that_takes_the_unit_to_critical_is_asked_about_and_kept_in_the_log(self):
        """The vet review's finding 5: 50, 600 and 4,900 dead of 50,000 fish were all saved without a question."""
        self.assertEqual(self.post_dead(50, days_ago=2).status_code, 204)         # 0.1 %: raised, said, not asked about
        said, answer = self.asked_of(self.post_dead(600, days_ago=1))
        self.assertIn('T-02 is at a critical number of deaths: 600 of the 49,950 fish dead on ', said)
        self.assertIn('1.21 % (critical above 0.5 %)', said)
        self.assertIn('asks whether Mattilsynet must be told', said)
        self.assertGoesOn(reverse('farm:stock_mortality', args=[self.t2.pk]), self.data(
            batch=str(self.big.pk), count='600', cause='unknown', date=self.day(1).isoformat(), **answer), 'critical above 0.5 %')
        said, _answer = self.asked_of(self.post_dead(4900))                       # critical already: the new day is asked about all the same
        self.assertIn('4,900 of the 49,350 fish', said)

    def test_the_seven_days_are_asked_about_once_when_they_become_critical(self):
        for back in (6, 5, 4, 3, 2):
            self.die(100, days_ago=back)                                          # 0.2 % a day, 1 % together
        said, _answer = self.asked_of(self.post_dead(10, days_ago=1))
        self.assertIn('510 of the 50,000 fish dead in 7 days, 1.02 % (critical above 1 %)', said)
        self.die(10, days_ago=1)
        self.assertEqual(self.post_dead(12).status_code, 204, 'the unit is critical already: no tick for every count after it')

    def test_few_fish_of_a_small_tank_are_no_rise(self):
        self.assertEqual(self.post('mortality', count='2', cause='unknown').status_code, 204)      # 0.2 % of 1,000, two fish
        self.assertIsNone(self.level(self.t1))

    def test_the_round_asks_on_its_row(self):
        url = reverse('farm:mortality_round') + f'?site={self.bergen.pk}'
        page = self.client.get(url)
        row = next(row for row in page.context['rows'] if row.unit.pk == self.t2.pk)
        header = page.context['header']
        data = {'token': str(header['token'].value()), 'opened_on': self.today.isoformat(), 'date': self.today.isoformat(),
                row.add_prefix('count'): '600', row.add_prefix('cause'): 'unknown', row.add_prefix('shown_mark'): ''}
        answer = self.client.post(url, data)
        self.assertEqual(answer.status_code, 422)
        self.assertContains(answer, 'T-02 is at a critical number of deaths', status_code=422)


    def test_two_batches_of_one_unit_are_judged_together_in_a_round_as_one_by_one(self):
        """Each alone is under the day's 0.5 %; the second count makes the unit critical, on its own row, though the round reads the unit
        once; and its fish are weighed without those counted before it, as in the unit's own dialog."""
        second = self.stock(self.t2, count=50000, weight='150', days_ago=15, ack=True)
        rows = [services.DeadRow(self.t2, batch, 300, 'unknown', answer=services.unusual.Answer('', self.today)) for batch in (self.big, second)]
        with self.assertRaises(services.RowsRefused) as round_:
            services.record_mortality_round(self.user, day=self.today, rows=rows)
        self.assertEqual(list(round_.exception.rows), [1])
        self.die(300)
        with self.assertRaises(ValidationError) as alone:
            services.record_mortality(self.user, unit=self.t2, batch=second, day=self.today, count=300, cause='unknown', answer=rows[1].answer)
        self.assertEqual(round_.exception.rows[1].message_dict, alone.exception.message_dict)
        self.assertIn('600 of the 100,000 fish dead on', alone.exception.message_dict['unusual_ack'][0])


class JudgedTests(RaisedCase):
    def test_the_level_follows_the_ledger(self):
        """A death entered late, corrected (void and a new record) or voided moves it."""
        self.assertIsNone(self.level())
        small = self.die(25)
        self.assertIsNone(self.level(), '0.05 % is at the limit, not over it')
        more = self.die(1)
        self.assertEqual(self.level(), ('warning', 'day'))
        services.void(self.user, more, 'counted twice')
        self.assertIsNone(self.level())
        self.die(600, days_ago=5)                                                 # entered late
        self.assertEqual(self.level(), ('critical', 'week'))
        services.void(self.user, small, 'the wrong unit')
        self.assertEqual(self.level(), ('critical', 'week'))

    def test_yesterday_stands_until_tonight(self):
        self.die(30, days_ago=1)
        self.assertEqual(self.level(), ('warning', 'day'))
        self.die(30, days_ago=2, unit=self.t1, batch=self.batch)
        self.assertEqual(self.level(self.t1), ('critical', 'week'))               # 3 % of a thousand

    def test_heavier_fish_are_judged_by_their_own_limit(self):
        heavy = self.stock(self.t3, count=8000, weight='600', days_ago=20)
        self.die(3, batch=heavy, unit=self.t3)                                    # 0.0375 %: over 0.025, under 0.05
        self.assertEqual(self.level(self.t3), ('warning', 'day'))
        MortalityLimit.objects.filter(from_weight_g=500).update(day_warning=Decimal('0.05'))
        self.assertIsNone(self.level(self.t3))

    def test_the_last_fish_of_a_unit_are_not_forgotten(self):
        self.die(50000)
        self.assertEqual(self.level(), ('critical', 'day'))
        self.assertEqual(raised.now()[self.t2.pk].percent, 100)

    def test_fish_lighter_than_every_limit_are_judged_by_the_lowest(self):
        """The independent check's finding 3: with no limit under 500 g, 20,000 dead of 50,000 fish of 100 g were raised nowhere."""
        MortalityLimit.objects.filter(target='production', from_weight_g__lt=500).delete()
        said = self.post_dead(20000)
        self.assertIn('T-02 is at a critical number of deaths', said.context['form'].errors['unusual_ack'][-1])
        self.die(20000)
        self.assertEqual((self.level(), raised.now()[self.t2.pk].limit), (('critical', 'day'), MortalityLimit.objects.get(target='production').day_critical))

    def test_fish_put_in_since_do_not_end_it(self):
        """The independent check's finding 5: all 50,000 dead, 1,000 put in the same day, and nothing was raised any more."""
        new = {}
        for back, unit in ((0, self.t2), (1, self.t3)):
            batch = self.big if unit == self.t2 else self.stock(unit, count=50000, weight='100', days_ago=20)
            self.die(50000, days_ago=back, batch=batch, unit=unit)
            new[unit] = self.stock(unit, count=1000, weight='90', days_ago=0)
            with self.subTest(dead_days_ago=back):
                found = raised.now()[unit.pk]
                self.assertEqual((found.level, found.span, found.day, found.dead, found.fish), ('critical', 'day', self.day(back), 50000, 50000))
                self.assertIn('100 % (critical above 0.5 %); other fish have been put in since', str(found.said))
        self.die(20, batch=new[self.t3], unit=self.t3)                            # 2 % of the new ones: theirs is said first
        found = raised.now()[self.t3.pk]
        self.assertEqual((found.dead, found.fish, found.gone), (20, 1000, False))

    def test_fish_put_in_two_days_later_start_anew(self):
        self.die(50000, days_ago=2)
        new = self.stock(self.t2, count=1000, weight='90', days_ago=0)
        self.assertIsNone(self.level())
        self.die(4, batch=new)
        self.assertEqual((self.level(), raised.now()[self.t2.pk].fish), (('warning', 'day'), 1000))

    def test_what_died_before_a_batch_left_and_came_back_is_counted_of_all_there_were(self):
        self.die(30, days_ago=1)
        services.record_transfer(self.user, source=self.t2, batch=self.big, day=self.today, legs=[(self.t3, 49970)], reason='density')
        services.record_transfer(self.user, source=self.t3, batch=self.big, day=self.today, legs=[(self.t2, 400)], reason='density')
        found = raised.now()[self.t2.pk]
        self.assertEqual((found.level, found.dead, found.fish), ('warning', 30, 50000))

    def test_no_limit_is_no_rise(self):
        self.die(600)
        MortalityLimit.objects.all().delete()
        self.assertEqual(raised.now(), {})

    def test_it_is_said_in_the_readers_language(self):
        self.die(600)
        found = raised.now()[self.t2.pk]
        self.assertEqual(str(found.said), f'600 of the 50,000 fish dead on {services.shown_date(self.today)}, 1.2 % (critical above 0.5 %)')
        with translation.override('nb'):
            self.assertIn('1,2 %', str(found.said))

    def test_cleaner_fish_are_judged_beside_the_fish_they_clean(self):
        wrasse = make_species('WRA', 'Ballan wrasse', 'Labrus bergylta', cleaner_fish_type='wrasse')
        Site.objects.filter(pk=self.sea.site_id).update(type='sea_cage', latitude=69, longitude=18)      # cleaner fish join others only at sea
        cage = make_unit('M-01', self.sea, water_type='saltwater')
        self.stock(cage, count=10000, weight='100', days_ago=20)
        self.die(20, batch=self.stock(cage, count=1000, weight='40', days_ago=10, species=wrasse), unit=cage)
        found = raised.now()[cage.pk]
        self.assertEqual((found.level, found.target, found.fish), ('critical', 'cleaner_fish', 1000))
        self.assertIn('20 of the 1,000 cleaner fish dead on', str(found.said))

    def test_a_year_of_records_costs_no_more(self):
        """One grouped question finds the units with enough dead: the others are never read."""
        with self.assertNumQueries(3):       # the limits, the units, the dying
            raised.now()


class SaidTests(RaisedCase):
    """Wherever the unit's fish are read, the rise stands first and says what is done about it."""

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')

    def someone(self, name, *codenames):
        person = get_user_model().objects.create_user(name, f'{name}@example.com')
        person.groups.add(role(f'{name} role', *codenames))
        return person

    def asks(self, person=None):
        return attention.deaths(person or self.admin)

    def test_the_overviews_say_it_first_and_the_control_centre_is_red(self):
        self.assertEqual((self.asks(), stock_signs(self.admin)), ([], []))
        self.die(30)
        [row] = self.asks()
        self.assertEqual((row.status, row.title, row.chip), ('warning', 'T-02', 'Raised mortality'))
        self.die(600)
        self.die(30, unit=self.t1, batch=self.batch)                              # 3 % of 1,000
        self.assertEqual([(row.title, row.status) for row in self.asks()], [('T-01', 'critical'), ('T-02', 'critical')])
        self.assertEqual([(sign.status, sign.text) for sign in stock_signs(self.admin)], [(CRITICAL, '2 units with critical mortality')])
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('production_home'), {'ui': look})
                self.assertContains(page, '630 of the 50,000 fish dead on')
                body = page.content.decode()
                self.assertLess(body.index('630 of the 50,000 fish dead on'), body.index('TM-') if 'TM-' in body else len(body))
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('home'), {'ui': look}), 'Critical mortality')      # the company's page opens with it
        found = company_overview(self.admin)
        tile = overview_props(self.admin, found=found)['today']['tiles'][0]
        self.assertEqual((tile['label'], tile['figure'], tile['status'], tile['sub2']), ('Critical mortality', '2', 'critical', 'T-02'))
        self.assertIn('T-01: 30 of the 1,000 fish dead on', tile['sub'])
        self.assertRegex(str(overview_props(self.admin, found=found)['today']['how']), r'Critical mortality: Production units · \d\d:\d\d')

    def test_a_kind_of_fish_no_limit_judges_is_said_in_the_control_centre(self):
        self.assertEqual(stock_signs(self.admin), [])
        MortalityLimit.objects.filter(target='cleaner_fish').delete()
        self.assertEqual(stock_signs(self.admin), [], 'the farm has no cleaner fish')
        MortalityLimit.objects.all().delete()
        for person, page in ((self.admin, 'farm:mortalitylimit_list'), (self.someone('keeper', 'view_tank', 'view_stockoperation'), 'farm:production_units')):
            [sign] = stock_signs(person)
            self.assertEqual((sign.status, sign.text, sign.url), (
                WARNING, 'Production fish: no mortality limit is on file, so no rise in their deaths is said', reverse(page)))

    def test_an_older_event_does_not_answer_for_a_new_rise(self):
        """The independent check's finding 2: an event of 25 days ago, answered and still open, stood for 20,000 dead today; neither the
        new record nor § 14 was asked for."""
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(25), kind='mortality', diagnosis='ipn', confirmation='confirmed',
                                           serious_welfare=False)
        event.units.add(self.t2)
        self.die(20000)
        older = f'The health event of {services.shown_date(event.date)}, still open, is from before this rise.'
        for answered in (False, True):                                            # not serious, or told of already
            HealthEvent.objects.update(serious_welfare=answered)
            [row] = self.asks()
            self.assertEqual(row.link, 'Record health event')
            for words in ('record the rise as a health event', 'whether Mattilsynet must be told', older):
                self.assertIn(words, row.text)
        HealthEvent.objects.update(serious_welfare=False)
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t2.pk), 'ui': look})
            self.assertContains(drawer, older)
        form = self.client.get(row.url, headers=MODAL).context['form'].initial
        self.client.post(row.url, {'site': str(self.bergen.pk), 'date': form['date'].isoformat(), 'kind': 'mortality', 'units': [str(self.t2.pk)],
                                   'serious_welfare': 'true'})
        new = HealthEvent.objects.get(date=self.today)
        self.assertEqual([each.key for each in attention.to_notify(self.admin)], [f'notice-{new.pk}'])
        self.assertIn(f'Health event recorded for {services.shown_date(self.today)}.', self.asks()[0].text)

    def test_an_older_event_with_its_question_open_is_where_it_is_answered(self):
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(25), kind='mortality')
        event.units.add(self.t2)
        self.die(20000)
        [row] = self.asks()
        self.assertEqual(row.url, reverse('farm:healthevent_edit', args=[event.pk]))
        self.assertIn('Say on the event whether it was serious for the welfare of the fish', row.text)

    def test_an_event_of_the_rises_own_days_is_its_event(self):
        self.die(450, days_ago=3)                                                 # 0.9 % and 0.2 %: the week's limit
        self.die(100)
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(3), kind='mortality', serious_welfare=False)
        event.units.add(self.t2)
        self.assertEqual((self.level(), self.asks()[0].link), (('critical', 'week'), 'Health event'))

    def test_a_warning_is_a_sign_of_its_own_colour(self):
        self.die(30)
        self.assertEqual([(sign.status, sign.text) for sign in stock_signs(self.admin)], [(WARNING, '1 unit with raised mortality')])

    def test_who_may_not_read_the_stock_is_told_nothing(self):
        self.die(600)
        nobody = self.someone('store', 'view_site')
        self.assertEqual((self.asks(nobody), stock_signs(nobody), company_overview(nobody)['urgent']), ([], None, []))

    def test_production_units_and_the_drawer_say_it_in_both_looks(self):
        self.die(600)
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('farm:production_units'), {'ui': look})
                self.assertContains(page, 'Critical mortality')
                self.assertContains(page, '600 of the 50,000 fish dead on')
        drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t2.pk), 'ui': 'classic'})
        self.assertContains(drawer, 'data-rise="critical"')
        self.assertContains(drawer, 'whether Mattilsynet must be told')
        away = self.client.get(reverse('farm:production_units'), {'unit': str(self.t2.pk), 'q': 'T-01', 'ui': 'classic'})
        self.assertContains(away, 'data-rise="critical"')                         # the drawer's unit is none of the rows shown

    def test_a_keeper_is_told_whom_to_tell_and_a_recorder_gets_the_form_filled_in(self):
        self.die(600)
        [row] = self.asks(self.someone('keeper', 'view_tank', 'view_stockoperation'))
        self.assertIn('tell who is responsible for the fish’s health', row.text)
        [row] = self.asks()
        self.assertEqual(row.link, 'Record health event')
        asked = urlsplit(row.url)
        self.assertEqual(asked.path, reverse('farm:healthevent_create'))
        self.assertEqual(parse_qs(asked.query), {'unit': [str(self.t2.pk)], 'kind': ['mortality'], 'date': [self.today.isoformat()]})
        self.client.force_login(self.admin)
        initial = self.client.get(row.url, headers=MODAL).context['form'].initial
        self.assertEqual((initial['units'], str(initial['kind']), initial['date']), ([self.t2.pk], 'mortality', self.today))

    def test_an_event_once_recorded_is_asked_of_until_it_is_answered_and_a_serious_one_is_notified_at_once(self):
        """akvakulturdriftsforskriften § 14: what had serious welfare consequences is told of at once, whatever its cause."""
        self.die(600)
        event = HealthEvent.objects.create(site=self.bergen, date=self.today, kind='mortality')
        event.units.add(self.t2)
        Site.objects.filter(pk=self.bergen.pk).update(reports_from=self.day(30))
        [row] = self.asks()
        self.assertEqual(row.link, 'Health event')
        self.assertIn('Say on the event whether it was serious for the welfare of the fish', row.text)
        self.assertEqual(notices.waiting(), [])
        HealthEvent.objects.update(serious_welfare=False)
        self.assertNotIn('Say on the event whether', self.asks()[0].text)
        self.assertEqual(notices.waiting(), [])
        HealthEvent.objects.update(serious_welfare=True)
        self.assertEqual(notices.waiting(), [event])
        self.client.force_login(self.admin)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:healthevent_list'), {'ui': look})
            self.assertContains(page, 'serious for the welfare of the fish: notify Mattilsynet at once')
            self.assertNotContains(page, 'A listed disease is suspected or confirmed')
        self.assertEqual([(row.event, row.period) for row in due.due(self.today).rows if row.kind == ReportKind.WELFARE], [(event, None)])

    def test_the_form_asks_it_and_keeps_the_answer_in_the_log(self):
        self.client.force_login(self.admin)
        data = {'site': str(self.bergen.pk), 'date': self.today.isoformat(), 'kind': 'mortality', 'units': [str(self.t2.pk)]}
        page = self.client.get(reverse('farm:healthevent_create'), headers=MODAL)
        self.assertContains(page, 'Yes: tell Mattilsynet at once')
        for said, kept in (('unknown', None), ('true', True), ('false', False)):
            self.client.post(reverse('farm:healthevent_create'), {**data, 'serious_welfare': said, 'findings': said})
            self.assertIs(HealthEvent.objects.get(findings=said).serious_welfare, kept)
        self.assertTrue(AuditLog.objects.filter(entity_type='health event', changes__icontains='serious').exists())


class AlarmTests(RaisedCase):
    def alarms(self):
        return Alarm.objects.filter(parameter='raised_mortality', unit=self.t2).order_by('severity')

    def passes(self, *seconds):
        start = timezone.now()
        for each in seconds:
            run_once(start + timedelta(seconds=each))

    def test_a_rise_is_an_alarm_that_ends_when_the_ledger_says_so(self):
        self.passes(0)
        self.assertEqual(self.alarms().count(), 0)
        late = self.die(600)
        self.passes(1, 40, 80)
        critical, warning = self.alarms()
        self.assertEqual((critical.severity, warning.severity), (Severity.CRITICAL, Severity.WARNING))
        self.assertIn('T-02: 600 of the 50,000 fish dead on', critical.summary)
        self.assertEqual(critical.site, self.bergen)
        self.passes(120)
        self.assertEqual(self.alarms().count(), 2, 'one alarm a level, however many passes')
        services.void(self.user, late, 'typed in the wrong unit')
        self.passes(160, 200, 4000)
        self.assertEqual({alarm.clearance.cause for alarm in self.alarms()}, {ClearCause.RESTORED})

    def test_new_fish_in_the_unit_do_not_end_the_alarm_of_those_that_died(self):
        self.die(50000)
        self.passes(1, 40)
        self.stock(self.t2, count=1000, weight='90', days_ago=0)
        self.passes(80, 120, 4000)
        self.assertEqual([(alarm.severity, hasattr(alarm, 'clearance')) for alarm in self.alarms()],
                         [(Severity.CRITICAL, False), (Severity.WARNING, False)])


class LimitsTabTests(RaisedCase):
    data = {'target': 'production', 'from_weight_g': '2000', 'day_warning': '0.02', 'day_critical': '0.2', 'week_warning': '0.1',
            'week_critical': '0.8', 'least_dead': '5', 'reference': 'Our own vet'}

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Limits', 'view_mortalitylimit', 'add_mortalitylimit', 'change_mortalitylimit', 'delete_mortalitylimit'))

    def test_a_limit_is_added_changed_and_deleted_and_the_judge_follows(self):
        big = self.stock(self.t3, count=1900, weight='2500', days_ago=20)
        self.die(6, batch=big, unit=self.t3)                                      # 0.32 %
        self.assertEqual(self.level(self.t3), ('critical', 'day'))
        create = reverse('farm:mortalitylimit_create')
        for wrong, said in (({'from_weight_g': '500'}, 'already have a limit from this weight'),
                            ({'day_critical': '0.01'}, 'Critical is at or above raised')):
            self.assertContains(self.client.post(create, {**self.data, **wrong}), said)
        self.client.post(create, {**self.data, 'day_critical': '0.5'})
        limit = MortalityLimit.objects.get(reference='Our own vet')
        self.assertEqual((limit.from_weight_g, limit.day_critical, limit.least_dead), (2000, Decimal('0.5'), 5))
        self.assertEqual(self.level(self.t3), ('warning', 'day'))
        self.client.post(reverse('farm:mortalitylimit_edit', args=[limit.pk]), {**self.data, 'version': str(limit.version)})
        self.assertEqual(self.level(self.t3), ('critical', 'day'))
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:mortalitylimit_list'), {'ui': look}), 'Our own vet')
        self.client.post(reverse('farm:mortalitylimit_delete', args=[limit.pk]), {'version': str(limit.version + 1)})
        self.assertEqual(list(AuditLog.objects.filter(entity_type='mortality limit').order_by('created_at').values_list('action', flat=True)),
                         ['create', 'update', 'delete'])
