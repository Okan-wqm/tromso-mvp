"""Fish that went to food, or left alive, and turned out to be inside a medicine withdrawal (the vet's finding 2 of 2.1.2027: one tick in
the forgotten bath's dialog, and after it the harvest's row, Stock records and the overviews said nothing). The case stands on the
harvest, its batch, both overviews and the Control centre until somebody has written who was told, when, and what became of the fish
(farm/health/cases.py); the harvest's row and the files say it for good."""
import csv
import io
from datetime import timedelta, timezone as dt_timezone
from importlib import import_module

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from config import attention, control
from core.island_props import props_of
from core.models import AuditLog
from core.testing import rewriting

from .. import withdrawal_gate
from ..handling import check
from ..health import cases, services, withdrawal
from ..models import WithdrawalAcknowledgement, WithdrawalCase, WithdrawalCaseStep
from ..models.handling import HandlingKind
from ..models.site import zone_of
from ..models.stock import OperationKind
from ..stock import services as stock_services
from .helpers import logged, may_record, role
from .test_harvest_inside_withdrawal import HarvestInsideTestCase

OPEN, WAS, OVER = 'Inside a withdrawal: not dealt with', 'Was inside a withdrawal', 'No longer inside a withdrawal'


class CaseTestCase(HarvestInsideTestCase):
    """500 fish harvested for food three days ago, and then the bath of five days ago is entered: held until three days ahead."""

    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_harvestrecord')
        self.client.force_login(self.user)
        self.bath = self.medicine(days=7)

    def forgotten(self):
        harvest = self.harvest(3)
        self.treatment = self.going_on(self.treat, self.bath, 5, 5)
        return harvest

    def case(self, operation):
        return cases.of([operation.pk]).get(operation.pk)

    def told(self, *names, **more):
        return {**{key: value for name in names for key, value in ((name, 'Somebody'), (f'{name}_at', timezone.now()))}, **more}

    def answer(self, operation, **more):
        return cases.record(self.user, operation, **self.told(*cases.TOLD), **{'outcome': 'stopped', **more})

    def row(self, operation, address='farm:stock_records', **query):
        """The operation's row of a list in the new look: (its marks, its sub lines, the addresses of its actions)."""
        html = self.client.get(reverse(address), {**query, 'ui': 'next'}).content.decode()
        rows = {row['key']: row for row in props_of(html, 'list-page')['table']['rows']}
        row = rows.get(str(operation.pk))
        if row is None:
            return None
        cell = row['cells']['operation' if address == 'farm:stock_records' else 'notes']
        return [chip['text'] for chip in cell['chips']], cell['sub'], [action['href'] for action in row['actions']]


class OpenedTests(CaseTestCase):
    def test_the_forgotten_bath_opens_a_case_on_the_harvest(self):
        harvest = self.forgotten()
        [row] = WithdrawalCase.objects.all()
        self.assertEqual((row.operation, row.batch, row.source, row.until, row.approximate, row.opened_by),
                         (harvest, self.batch, f'treatment:{self.treatment.pk}', self.day(-3), False, self.user))
        case = self.case(harvest)
        self.assertTrue(case.open)
        self.assertEqual(case.chip, ('critical', OPEN))
        self.assertIn('lies inside the medicine withdrawal', case.said[0])
        self.assertIn(self.bath.name, case.said[0])
        self.assertIn('Mattilsynet was told', case.said[-1])

    def test_fish_sent_to_destruction_or_ticked_at_the_delivery_are_no_finding(self):
        self.treat(self.bath, 5, 5)
        seen = check.assess('harvest', self.t1, self.day(1), self.batch).fingerprint
        stock_services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=10, measured_weight_kg=12,
                                      facility=self.facility, handling_ack=seen, purpose='destruction')
        delivered = self.deliver(1)
        self.assertEqual(cases.open_found(withdrawal.harvests_inside()), 0)
        self.assertIsNone(self.case(delivered))

    def deliver(self, days_ago, count=10):
        seen = check.assess(HandlingKind.TRANSPORT, self.t1, self.day(days_ago), self.batch, operation=OperationKind.DELIVERY).fingerprint
        return stock_services.record_delivery(self.user, unit=self.t1, batch=self.batch, day=self.day(days_ago), count=count,
                                              destination='Another farm', handling_ack=seen or None)

    def test_a_live_delivery_brought_inside_afterwards_is_a_case(self):
        delivered = self.deliver(3)
        self.going_on(self.treat, self.bath, 5, 5)
        self.assertIn('delivery', self.case(delivered).said[0].lower())
        self.assertTrue(self.case(delivered).open)

    def test_the_daily_check_opens_what_came_inside_without_a_question(self):
        harvest = self.harvest(3)
        with withdrawal_gate.opened('test fixture: a withdrawal no person was asked about'):
            self.treat_unasked()
        self.assertIsNone(self.case(harvest))
        out = io.StringIO()
        call_command('check_withdrawal', '--open-cases', stdout=out)
        self.assertIn('1 new case opened', out.getvalue())
        [row] = WithdrawalCase.objects.all()
        self.assertIsNone(row.opened_by)
        log = AuditLog.objects.get(entity_type='stock operation', entity_id=str(harvest.pk), severity=AuditLog.Severity.CRITICAL)
        self.assertIn('lies inside', logged(log, cases.FOUND_INSIDE))
        call_command('check_withdrawal', '--open-cases', stdout=out)
        self.assertEqual(WithdrawalCase.objects.count(), 1)

    def treat_unasked(self):
        """The bath as a path outside the guard would leave it."""
        from ..models import Treatment
        treatment = Treatment.objects.create(medicine=self.bath, method='bath', reason='sea_lice', start_date=self.day(5),
                                             end_date=self.day(5), created_by=self.user, updated_by=self.user)
        treatment.units.add(self.t1)
        return treatment

    def test_what_was_found_and_done_is_written_once(self):
        harvest = self.forgotten()
        self.answer(harvest)
        for model, change in ((WithdrawalCase, {'until': None}), (WithdrawalCaseStep, {'outcome': 'to_food'})):
            with self.subTest(model=model), self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.update(**change)
            with self.subTest(model=model), self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.all().delete()


class AnsweredTests(CaseTestCase):
    def test_it_is_open_until_all_three_are_told_and_the_fish_are_said(self):
        harvest = self.forgotten()
        for name in cases.TOLD:
            cases.record(self.user, harvest, **self.told(name))
            self.assertTrue(self.case(harvest).open, name)
        cases.record(self.user, harvest, outcome='recalled')
        case = self.case(harvest)
        self.assertEqual((case.open, case.chip), (False, ('neutral', WAS)))
        said = ' '.join(case.said)
        self.assertIn('Called back from the market', said)
        self.assertIn('Mattilsynet told on', said)
        self.assertEqual(AuditLog.objects.filter(entity_type='stock operation', entity_id=str(harvest.pk),
                                                 severity=AuditLog.Severity.CRITICAL).count(), 4)

    def test_who_is_not_told_needs_why(self):
        harvest = self.forgotten()
        cases.record(self.user, harvest, **self.told('receiver_told', 'vet_told'), not_told='Mattilsynet: the vet found no reason to',
                     outcome='stopped')
        self.assertFalse(self.case(harvest).open)

    def test_half_an_answer_is_refused_on_its_field(self):
        harvest = self.forgotten()
        tomorrow = timezone.now() + timedelta(days=1)
        for given, field in (({}, '__all__'), ({'vet_told': 'NN'}, 'vet_told_at'), ({'vet_told_at': timezone.now()}, 'vet_told'),
                             ({'vet_told': 'NN', 'vet_told_at': tomorrow}, 'vet_told_at'), ({'outcome': 'other'}, 'note')):
            with self.subTest(given=given), self.assertRaises(ValidationError) as caught:
                cases.record(self.user, harvest, **given)
            self.assertIn(field, caught.exception.message_dict)
        self.assertFalse(WithdrawalCaseStep.objects.exists())

    def test_a_second_withdrawal_found_later_is_told_of_again(self):
        harvest = self.forgotten()
        self.answer(harvest)
        self.going_on(self.treat, self.medicine('Another vet.', days=9), 4, 4)
        case = self.case(harvest)
        self.assertEqual(len(case.rows), 2)
        self.assertTrue(case.open)
        self.answer(harvest)
        self.assertFalse(self.case(harvest).open)

    def test_a_course_voided_afterwards_closes_it_and_says_so(self):
        harvest = self.forgotten()
        self.going_on(services.void_treatment, self.user, self.treatment, 'Entered on the wrong unit')
        case = self.case(harvest)
        self.assertEqual((case.open, case.chip), (False, ('neutral', OVER)))
        self.assertTrue(any('inside no withdrawal' in said for said in case.said))
        self.assertEqual(cases.waiting(), [])

    def test_the_same_form_twice_is_one_step(self):
        harvest = self.forgotten()
        given = self.told('vet_told')
        self.assertEqual(cases.record(self.user, harvest, **given), cases.record(self.user, harvest, **given))

    def test_only_who_may_change_treatments(self):
        harvest = self.forgotten()
        reader = get_user_model().objects.create_user('case.reader', password='x')
        reader.groups.add(role('Case reader', 'view_stockoperation', 'view_treatment'))
        with self.assertRaises(PermissionDenied):
            cases.record(reader, harvest, outcome='stopped')
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse('farm:withdrawal_case', args=[harvest.pk])).status_code, 403)
        marks, _sub, links = self.row(harvest)
        self.assertEqual((marks, [link for link in links if 'withdrawal-case' in link]), ([OPEN], []))


class PagesTests(CaseTestCase):
    def test_the_harvests_row_says_it_in_both_lists(self):
        harvest = self.forgotten()
        for address in ('farm:stock_records', 'farm:harvests'):
            with self.subTest(address=address):
                marks, sub, links = self.row(harvest, address)
                self.assertIn(OPEN, marks)
                self.assertTrue(any('lies inside the medicine withdrawal' in line for line in sub), sub)
                self.assertTrue(any('/withdrawal-cases/' in link for link in links), links)
                self.assertContains(self.client.get(reverse(address), {'ui': 'classic'}), OPEN)
        self.answer(harvest)
        for address in ('farm:stock_records', 'farm:harvests'):
            marks, sub, links = self.row(harvest, address)
            self.assertIn(WAS, marks)
            self.assertFalse([link for link in links if '/withdrawal-cases/' in link])

    def test_the_filter_finds_them_and_the_file_says_it(self):
        other = self.harvest(8, count=10)                       # before the bath
        harvest = self.forgotten()
        self.assertIsNotNone(self.row(harvest, inside='1'))
        self.assertIsNone(self.row(other, inside='1'))
        text = b''.join(self.client.get(reverse('farm:stock_records'), {'format': 'csv'}).streaming_content).decode('utf-8-sig')
        rows = {row['operation_id']: row for row in csv.DictReader(io.StringIO(text), delimiter=text.partition('\n')[0].count(';') and ';' or ',')}
        self.assertIn(OPEN, rows[str(harvest.pk)]['inside_a_withdrawal'])
        self.assertEqual(rows[str(other.pk)]['inside_a_withdrawal'], '')

    def test_the_batch_says_it(self):
        self.forgotten()
        self.assertContains(self.client.get(reverse('farm:stock_batch', args=[self.batch.pk])), OPEN)

    def test_the_dialog_writes_it_on_the_sites_clock(self):
        harvest = self.forgotten()
        url = reverse('farm:withdrawal_case', args=[harvest.pk])
        page = self.client.get(url)
        self.assertContains(page, 'matloven § 6')
        wall = (timezone.now().astimezone(zone_of(self.bergen)) - timedelta(minutes=10)).replace(tzinfo=None, second=0, microsecond=0)
        typed = f'{wall:%d.%m.%Y %H:%M}'
        self.assertEqual(self.client.post(url, {'receiver_told': 'NN'}).status_code, 422)
        self.assertRedirects(self.client.post(url, {'receiver_told': 'NN', 'receiver_told_at': typed}),
                             reverse('farm:stock_records'), fetch_redirect_response=False)
        step = WithdrawalCaseStep.objects.get()
        self.assertEqual(step.receiver_told_at.astimezone(dt_timezone.utc), wall.replace(tzinfo=zone_of(self.bergen)))
        self.assertEqual(step.created_by, self.user)

    def test_a_harvest_without_a_case_has_no_such_page(self):
        self.assertEqual(self.client.get(reverse('farm:withdrawal_case', args=[self.harvest(3).pk])).status_code, 404)


class OverviewsTests(CaseTestCase):
    def test_both_overviews_and_the_control_centre_stand_critical_until_it_is_dealt_with(self):
        harvest = self.forgotten()
        [ask] = attention.inside(self.user)
        self.assertEqual((ask.status, ask.count), ('critical', 1))
        self.assertIn('/withdrawal-cases/', ask.url)
        new = self.client.get(reverse('production_home'), {'ui': 'next'}).content.decode()
        first = props_of(new, 'production')['attention']['rows'][0]
        self.assertEqual((first['kind'], first['chip']), ('withdrawal-case', {'kind': 'critical', 'text': 'Inside a withdrawal'}))
        self.assertContains(self.client.get(reverse('production_home'), {'ui': 'classic'}), 'data-attention="withdrawal-case"')
        company = self.client.get('/', {'ui': 'next'}).content.decode()
        self.assertIn('"key": "urgent-0"', company)
        self.assertIn('inside=1', company)
        self.assertEqual([sign.status for sign in control.harvest(self.user)][:1], [control.CRITICAL])
        self.answer(harvest)
        self.assertEqual(attention.inside(self.user), [])
        self.assertNotIn('withdrawal-case', self.client.get(reverse('production_home'), {'ui': 'next'}).content.decode())
        self.assertEqual([sign for sign in control.harvest(self.user) or [] if sign.status == control.CRITICAL], [])

    def test_a_person_who_may_not_read_the_stock_is_told_nothing(self):
        self.forgotten()
        outsider = get_user_model().objects.create_user('case.outsider', password='x')
        outsider.groups.add(role('Case outsider', 'view_treatment'))
        self.assertEqual(attention.inside(outsider), [])


class FormerRowsTests(CaseTestCase):
    def test_the_harvests_acknowledged_before_get_their_case(self):
        """farm/0099: what a person was asked about before there were cases."""
        harvest = self.forgotten()
        with rewriting(WithdrawalCase):
            WithdrawalCase.objects.all().delete()
        asked = WithdrawalAcknowledgement.objects.get(harvest=harvest)
        with connection.cursor() as cursor:
            cursor.execute(import_module('farm.migrations.0099_withdrawal_cases').FOUND)
        [row] = WithdrawalCase.objects.all()
        self.assertEqual((row.operation, row.batch, row.source, row.until, row.opened_by, row.opened_at),
                         (harvest, self.batch, asked.source, asked.until, self.user, asked.created_at))
        self.assertTrue(self.case(harvest).open)
