"""Three things of the medicine withdrawals that could be done or seen on the server alone, on their pages (1.1.2027):

- a closed temperature day worked out again (Water chemistry › Temperature days; `manage.py probe_days correct` before);
- a floor under a withdrawal lifted (Treatments; `manage.py withdrawal_floors lift` before);
- a catch-up of the closing under way said (Temperature days; the heartbeat's line alone before).

Both writes stay the services' (farm/water/services.py `correct_probe_day`, farm/health/services.py `lift_floor`), through the
withdrawal guard: its question is asked on the page before anything is written, and what is asked, refused and stored is what
every other page that goes through the guard asks, refuses and stores."""
import threading
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.dates import company_today
from core.island_props import props_of
from core.models import AuditLog, PlatformSettings
from core.testing import rewriting, until
from sensors.models import Binding
from sensors.provider import PROVIDER

from .. import withdrawal_gate as gate
from ..health import services as health_services, withdrawal
from ..models import ProbeDay, ProductionDepartment, Site, WithdrawalAcknowledgement, WithdrawalFloor
from ..stock.dates import local_today, shown_date
from ..water import services
from .helpers import may_record, point_of, role
from .test_degree_days_sources import SourcesCase
from .test_gone_past import GonePastTestCase
from .test_probe_day_catch_up import CatchUpCase, Ticking
from .test_stock import make_species, make_unit, stock_fish
from .test_withdrawal_locks import bath_of

DAYS, TREATMENTS, AGAIN, LIFT = 'farm:temperature_days', 'farm:treatments', 'farm:temperature_day_again', 'farm:floor_lift'
WHY = 'the sensor hung in another tank'
GO_ON = 'Go on despite these warnings'


def said(answer):
    """What the flash messages of an answer say."""
    return ' '.join(str(message) for message in get_messages(answer.wsgi_request))


class OnScreen:
    """What both dialogs are asked. `address` is the dialog's, `as_it_was()` whether nothing was written."""

    def assert_says(self, address, *texts):
        """The dialog opened in both looks says each of `texts`: on the classic page, and in the new look's island."""
        for look in ('classic', 'next'):
            answer = self.client.get(address, query_params={'ui': look})
            page = answer.content.decode()
            if look == 'next':
                page = ' '.join(block['text'] for block in props_of(page, 'record-form')['intro'])
            for text in texts:
                self.assertIn(text, page)

    def reader(self, *codenames):
        """A client signed in as a person with those rights alone."""
        person = get_user_model().objects.create_user('reader', password='pw12345!')
        person.groups.add(role('Reads', *codenames))
        client = Client()
        client.force_login(person)
        return client

    def asked(self, address):
        """The dialog sent with a reason: the withdrawal guard's question comes back and nothing is written. Its Change."""
        for look in ('classic', 'next'):
            answer = self.client.post(address, {'reason': WHY}, query_params={'ui': look})
            self.assertEqual(answer.status_code, 422)
            self.as_it_was()
            change = answer.context['form'].withdrawal_change
            if look == 'classic':
                for text in (*change.messages(), GO_ON, change.fingerprint):
                    self.assertContains(answer, text, status_code=422)
            else:
                question = props_of(answer.content.decode(), 'record-form')['question']
                self.assertEqual((question['messages'], question['box']['value']), (change.messages(), change.fingerprint))
        return change

    def refused_without(self, address, right):
        """The list without the action, and the dialog closed, for who lacks the right; then no reason, in both looks."""
        client = self.reader(*right)
        self.assertEqual(client.get(address).status_code, 403)
        self.assertEqual(client.post(address, {'reason': WHY}).status_code, 403)
        self.as_it_was()
        for look in ('classic', 'next'):
            for reason in ('', '   '):
                answer = self.client.post(address, {'reason': reason}, query_params={'ui': look})
                self.assertEqual((answer.status_code, list(answer.context['form'].errors)), (422, ['reason']))
                self.as_it_was()
        return client

    def refused_for_a_second_person(self, address):
        """Where a second person must approve: said in the place of the box, and the box's value sent all the same is refused."""
        seen = self.asked(address).fingerprint
        PlatformSettings.objects.update(second_approval_withdrawal=True)
        for look in ('classic', 'next'):
            for ack in ('', seen):
                answer = self.client.post(address, {'reason': WHY, 'withdrawal_ack': ack}, query_params={'ui': look})
                self.assertContains(answer, 'A second person must approve', status_code=422)
                self.assertNotContains(answer, GO_ON, status_code=422)
                self.as_it_was()


class DayAgainTests(OnScreen, SourcesCase):
    """T-01: 40 degree-days after a last day 6 days ago. The sensor gave 4 °C on the first day after it and 8 °C on the four
    others: 36 by yesterday, the fish are held. The first day's readings were half there when it was closed: with the rest it
    was 10 °C, 42 by yesterday, and the fish are free today."""

    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_watermeasurement', 'delete_watermeasurement', 'add_watermeasurement', 'add_binding')
        self.readings(5, '4')
        self.probed('8', 4, 3, 2, 1)
        self.job(5)
        self.job(1)
        self.treat(self.medicine(degree_days=40), 6, 6)
        self.first = self.row(5)
        self.address = reverse(AGAIN, args=[self.first.pk])
        self.back = f'{reverse(DAYS)}?unit={self.t1.pk}'

    def warmer(self, value='10'):
        with connection.cursor() as cursor:
            cursor.execute('UPDATE sensors_reading SET value = %s WHERE ts < %s', [float(value), self.at_midnight(4)])

    def at_midnight(self, days_ago):
        return timezone.make_aware(timezone.datetime.combine(self.day(days_ago), timezone.datetime.min.time()), self.zone())

    def as_it_was(self):
        self.first.refresh_from_db()
        self.assertEqual((self.first.voided_at, self.first.void_reason, ProbeDay.objects.count()), (None, '', 5))
        self.assertEqual(WithdrawalAcknowledgement.objects.count(), 0)

    def test_the_list_leads_to_it_and_it_is_done_with_the_reason(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse(DAYS), {'unit': str(self.t1.pk), 'ui': look}).content.decode()
            self.assertIn(self.address, page)
            self.assertIn('Work out again', page)
        self.assert_says(self.address, f'on {shown_date(self.day(5))} again?', 'Now: 4.00 °C')
        self.warmer('3')                                                        # colder: nobody is freed, nothing is asked
        answer = self.client.post(self.address, {'reason': WHY}, query_params={'next': self.back})
        self.assertRedirects(answer, self.back, fetch_redirect_response=False)
        self.assertIn('was worked out again: 3.00 °C. It counts for the withdrawal.', said(answer))
        self.first.refresh_from_db()
        made = self.row(5)
        self.assertEqual((self.first.voided_by, self.first.void_reason), (self.user, WHY))
        self.assertEqual((made.how, str(made.mean_c), made.created_by, made.note), ('corrected', '3.00', self.user, WHY))
        page = self.client.get(reverse(DAYS), {'unit': str(self.t1.pk), 'voided': '1', 'ui': 'classic'})
        self.assertContains(page, WHY)
        self.assertEqual([row.again_url for row in page.context['rows'] if row.day.pk == self.first.pk], [''])
        again = self.client.post(self.address, {'reason': WHY})                  # the same page sent once more
        self.assertContains(again, 'This probe day is already voided.', status_code=422)
        self.assertEqual(ProbeDay.objects.count(), 6)

    def test_nothing_is_written_without_the_right_or_without_a_reason(self):
        client = self.refused_without(self.address, ['view_watermeasurement'])
        page = client.get(reverse(DAYS), {'ui': 'classic'})
        self.assertEqual((len(page.context['rows']), 'Work out again' in page.content.decode()), (5, False))

    def test_fish_it_would_free_are_asked_about_first_and_the_answer_is_kept(self):
        self.warmer()
        change = self.asked(self.address)
        self.assertEqual([warning.warning for warning in change.warnings], ['released'])
        self.assertTrue(self.held())
        answer = self.client.post(self.address, {'reason': WHY, 'withdrawal_ack': change.fingerprint})
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(self.held(), [])
        [kept] = WithdrawalAcknowledgement.objects.all()
        self.assertEqual((kept.warning, kept.record_type, kept.record_id, kept.created_by, kept.batch),
                         ('released', 'probe day', str(self.first.pk), self.user, self.batch))
        self.assertEqual(AuditLog.objects.filter(entity_id=str(self.first.pk), severity='critical').count(), 1)

    def test_what_changed_since_the_question_is_asked_again(self):
        self.warmer()
        seen = self.asked(self.address).fingerprint
        self.warmer('7')                                                        # 39 by yesterday: freed tomorrow, not today
        for ack in (seen, 'anything'):
            answer = self.client.post(self.address, {'reason': WHY, 'withdrawal_ack': ack})
            self.assertContains(answer, 'The warnings changed since the form was shown', status_code=422)
            self.as_it_was()

    def test_where_a_second_person_must_approve_it_is_said_and_refused(self):
        self.warmer()
        self.refused_for_a_second_person(self.address)

    def test_sensors_that_cannot_be_read_are_said_and_nothing_is_written(self):
        with mock.patch.object(PROVIDER, 'covered', side_effect=RuntimeError('down')), self.assertLogs('farm.water.sources'):
            answer = self.client.post(self.address, {'reason': WHY})
        self.assertContains(answer, 'The sensors could not be read, so nothing was changed.', status_code=422)
        self.as_it_was()

    def test_a_day_the_sensor_was_not_there_says_so(self):
        """The sensor hung somewhere else that day: its place is put right first, and the day then has no value of its own."""
        with rewriting(Binding):
            Binding.objects.update(valid_from=self.at_midnight(4))
        answer = self.client.post(self.address, {'reason': WHY})
        if answer.status_code == 422:
            answer = self.client.post(self.address, {
                'reason': WHY, 'withdrawal_ack': answer.context['form'].withdrawal_change.fingerprint})
        self.assertIn('was voided: the sensor has no reading there on that day now.', said(answer))
        self.assertEqual(ProbeDay.objects.filter(voided_at=None).count(), 4)


class FloorTests(OnScreen, GonePastTestCase):
    """A bath 9 days ago with one day of withdrawal, over long since; a floor holds its fish for 3 days more."""

    def setUp(self):
        super().setUp()
        self.course = self.treat(self.medicine(days=1), 9, 9)
        self.floor = self.floor_at(self.course, -3)
        self.address = reverse(LIFT, args=[self.floor.pk])

    def floor_at(self, course, days_ago):
        moved = withdrawal.Moved(course, self.batch.pk, self.day(days_ago), withdrawal.end_of(course, self.batch.pk))
        with gate.opened('test fixture: a floor of a landing'):
            return health_services.set_floors([moved], 'landing', 'A new rule.')[0]

    def as_it_was(self):
        self.floor.refresh_from_db()
        self.assertEqual((self.floor.lifted_at, self.floor.lifted_by, self.floor.lift_reason), (None, None, ''))
        self.assertEqual(WithdrawalAcknowledgement.objects.count(), 0)
        self.assertEqual(len(self.held()), 1)

    def test_the_question_is_asked_first_and_the_answer_is_kept(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse(TREATMENTS), {'ui': look}).content.decode()
            self.assertIn(self.address, page)
            self.assertIn(f'Lift the floor of {self.batch.code}', page)
        self.assert_says(self.address, f'With the floor, no harvest before {shown_date(self.day(-3))}',
                         f'By the days counted: harvest from {shown_date(self.day(7))}', 'A new rule.')
        change = self.asked(self.address)
        self.assertEqual([warning.warning for warning in change.warnings], ['released'])
        back = f'{reverse(TREATMENTS)}?show=floor'
        answer = self.client.post(self.address, {'reason': WHY, 'withdrawal_ack': change.fingerprint},
                                  query_params={'next': back})
        self.assertRedirects(answer, back, fetch_redirect_response=False)
        self.assertIn(f'The floor is lifted. The withdrawal of {self.batch.code}', said(answer))
        self.floor.refresh_from_db()
        self.assertEqual((self.floor.lifted_by, self.floor.lift_reason, self.held()), (self.user, WHY, []))
        [kept] = WithdrawalAcknowledgement.objects.all()
        self.assertEqual((kept.warning, kept.record_type, kept.record_id, kept.created_by),
                         ('released', 'withdrawal floor', str(self.floor.pk), self.user))
        page = self.client.get(reverse(TREATMENTS), {'ui': 'classic'})
        self.assertContains(page, f'by {self.user.get_username()}: {WHY}')
        self.assertNotContains(page, self.address)
        again = self.client.post(self.address, {'reason': 'once more'})
        self.assertContains(again, 'This floor is already lifted.', status_code=422)
        self.floor.refresh_from_db()
        self.assertEqual(self.floor.lift_reason, WHY)

    def test_nothing_is_written_without_the_right_or_without_a_reason(self):
        client = self.refused_without(self.address, ['view_treatment'])
        page = client.get(reverse(TREATMENTS), {'ui': 'classic'})
        self.assertContains(page, 'A new rule.')                                 # the floor itself is read
        self.assertNotContains(page, self.address)

    def test_what_changed_since_the_question_is_asked_again(self):
        seen = self.asked(self.address).fingerprint
        other = self.treat(self.medicine(name='Alpha Max vet.', days=7), 7, 7)   # holds the same fish one day more
        self.assertTrue(other)
        answer = self.client.post(self.address, {'reason': WHY, 'withdrawal_ack': seen})
        self.assertContains(answer, 'The warnings changed since the form was shown', status_code=422)
        self.floor.refresh_from_db()
        self.assertIsNone(self.floor.lifted_at)

    def test_where_a_second_person_must_approve_it_is_said_and_refused(self):
        self.refused_for_a_second_person(self.address)

    def test_the_list_finds_the_floors_that_hold_somebody_and_offers_no_other(self):
        over = self.treat(self.medicine(name='Alpha Max vet.', days=1), 8, 8)
        gone = self.floor_at(over, -1)
        with gate.opened('test fixture: a floor whose day has come'), rewriting(WithdrawalFloor):
            WithdrawalFloor.objects.filter(pk=gone.pk).update(not_before=self.today)
        page = self.client.get(reverse(TREATMENTS), {'ui': 'classic'})
        self.assertEqual({row['treatment'].pk: [url.split('?')[0] for _batch, url in row['lift_urls']] for row in page.context['rows']},
                         {over.pk: [], self.course.pk: [self.address]})
        held = self.client.get(reverse(TREATMENTS), {'show': 'floor', 'ui': 'classic'})
        self.assertEqual([row['treatment'].pk for row in held.context['rows']], [self.course.pk])
        self.assert_same_in_both_looks(TREATMENTS, show='floor')

    def test_the_withdrawal_itself_says_where_its_floor_is_lifted(self):
        [held] = self.held()
        self.assertIn('Whoever may edit treatments can lift it before on Treatments', withdrawal.describe(held))


class CatchUpTests(OnScreen, CatchUpCase):
    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_watermeasurement')
        self.probed('4', 7, 6, 5, 4, 3, 2, 1)
        self.job(7)

    def page(self, look='classic'):
        return self.client.get(reverse(DAYS), {'ui': look})

    def test_a_catch_up_under_way_says_since_when_and_how_far_and_goes_when_it_is_done(self):
        self.assertEqual(self.page().context['catching_up'], [])
        closed = services.catch_up_probe_days(self.at(1), days=1, budget=1, clock=Ticking(1))
        self.assertGreater(closed.left, 1)
        [line] = self.page().context['catching_up']
        self.assertIn(f'{closed.left} days up to {shown_date(self.day(1))} (UTC) are not closed yet.', line)
        self.assertIn(f'Since {shown_date(company_today())}', line)
        for look in ('classic', 'next'):
            self.assertContains(self.page(look), line)
            self.assertContains(self.page(look), 'no medicine withdrawal counted in degree-days frees any fish')
        services.catch_up_probe_days(self.at(1))
        self.assertEqual(self.page().context['catching_up'], [])
        for look in ('classic', 'next'):
            self.assertNotContains(self.page(look), 'caught up after a stop')

    def test_the_dialog_that_lifts_a_floor_says_it_too(self):
        course = self.treat(self.medicine(days=1), 9, 9)
        moved = withdrawal.Moved(course, self.batch.pk, self.day(-3), withdrawal.end_of(course, self.batch.pk))
        with gate.opened('test fixture: a floor of a landing'):
            [floor] = health_services.set_floors([moved], 'landing', 'A new rule.')
        address, warning = reverse(LIFT, args=[floor.pk]), 'its next step can set a floor lifted now again'
        self.assertNotContains(self.client.get(address), warning)
        services.catch_up_probe_days(self.at(1), days=1, budget=1, clock=Ticking(1))
        self.assert_says(address, warning)


class TwoPeopleAtOnceTests(TransactionTestCase):
    """Two people send the same dialog at the same moment, on two connections: one goes through, the other is told."""
    serialized_rollback = True      # the rows migrations write come back for later tests

    def setUp(self):
        self.boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.other = get_user_model().objects.create_superuser('other', 'other@example.com', 'x')
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.unit = make_unit('T-01', ProductionDepartment.objects.create(site=site, name='Hall B', code='HB'))
        self.today = local_today(self.unit)
        self.batch = stock_fish(self.boss, self.unit, 500, '50', days_ago=20, species=make_species())

    def both(self, address, data):
        """{who: the answer} of `address` sent by both, the second once the first waits inside its transaction."""
        answers, inside, go = {}, threading.Event(), threading.Event()
        read = withdrawal.snapshot

        def paused(*args, **kwargs):
            if threading.current_thread().name == 'boss' and not inside.is_set():
                inside.set()
                go.wait(30)
            return read(*args, **kwargs)

        def send(user):
            try:
                client = Client()
                client.force_login(user)
                answers[user.username] = client.post(address, data, query_params={'ui': 'classic'})
            finally:
                connections.close_all()

        def waiting():
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                               "AND wait_event_type = 'Lock'")
                return cursor.fetchone()[0] > 0

        with mock.patch.object(withdrawal, 'snapshot', paused):
            first = threading.Thread(target=send, args=(self.boss,), name='boss')
            second = threading.Thread(target=send, args=(self.other,), name='other')
            first.start()
            self.assertTrue(inside.wait(30))
            second.start()
            try:
                until(lambda: waiting() or not second.is_alive(), 30, 'the second person waiting for the first')
            finally:
                go.set()
                first.join(60)
                second.join(60)
        return {name: answer.status_code for name, answer in answers.items()}, answers

    def test_one_floor_is_lifted_once(self):
        course = bath_of(self.boss, self.unit, self.today - timedelta(days=9), days=1)
        moved = withdrawal.Moved(course, self.batch.pk, self.today + timedelta(days=3), withdrawal.end_of(course, self.batch.pk))
        [floor] = health_services.set_floors([moved], 'landing', 'A new rule.')
        address = reverse(LIFT, args=[floor.pk])
        client = Client()
        client.force_login(self.boss)
        seen = client.post(address, {'reason': WHY}).context['form'].withdrawal_change.fingerprint
        codes, answers = self.both(address, {'reason': WHY, 'withdrawal_ack': seen})
        self.assertEqual(codes, {'boss': 302, 'other': 422})
        self.assertContains(answers['other'], 'This floor is already lifted.', status_code=422)
        floor.refresh_from_db()
        self.assertEqual((floor.lifted_by, WithdrawalAcknowledgement.objects.count()), (self.boss, 1))

    def test_one_day_is_worked_out_again_once(self):
        with gate.opened('test fixture: a closed day straight in the database'):
            day = ProbeDay.objects.create(point=point_of(self.unit), day=self.today - timedelta(days=2), channel_no=1, mean_c='9.5',
                                          covered_seconds=86400, hours=24, readings=24, ranged=True, hours_needed=20,
                                          hold_seconds=3600, counts=True, how='closed')
        codes, answers = self.both(reverse(AGAIN, args=[day.pk]), {'reason': WHY})
        self.assertEqual(codes, {'boss': 302, 'other': 422})
        self.assertContains(answers['other'], 'This probe day is already voided.', status_code=422)
        day.refresh_from_db()
        self.assertEqual((day.voided_by, ProbeDay.objects.count()), (self.boss, 1))
