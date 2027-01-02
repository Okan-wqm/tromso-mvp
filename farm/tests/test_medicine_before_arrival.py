"""HLT-2 (high, food safety): fish that come inside a medicine withdrawal. They could not be recorded so, the harvest check
said "No medicine withdrawal in force." and a harvest for food was taken. Now every batch stocked or taken over is asked
whether it was given medicine before it came: "Yes" holds the whole batch from the day it came to the end counted from the
real last day, "Not known" holds it as an unknown end does, and a batch never asked is said to be so. T-01 holds the 2,000
fish of HealthTestCase, answered "No"; the fish of these tests come into T-02."""
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog
from core.platform import unknown_withdrawal_days
from reports.compute import lice
from reports.periods import WEEK, Period

from .. import withdrawal_gate
from ..handling import check
from ..health import read as health_read, services, withdrawal
from ..models import Batch, HandlingAcknowledgement, StockOperation, Treatment, WithdrawalAcknowledgement
from ..stock import services as stock_services
from ..stock.dates import shown_date
from .helpers import make_facility, may_record, minimum_withdrawal
from .test_health import HealthTestCase
from .test_stock import DialogTests, make_unit

NO_WITHDRAWAL = 'No medicine withdrawal in force.'


class BeforeArrivalTestCase(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.facility = make_facility()

    def bring(self, answer='given', medicine=None, last_ago=3, came_ago=1, unit=None, **fields):
        """A batch of 1,000 fish of 3 kg stocked `came_ago` days back, given `medicine` for the last time `last_ago` days
        back (with the answer "Yes")."""
        given = {'medicine_given': medicine, 'medicine_last_day': self.day(last_ago)} if answer == 'given' else {}
        return self.stock(unit or self.t2, 1000, '3000', came_ago, medicine_before=answer, **given, **fields)

    def held_until(self, unit=None):
        return [hold.until for hold in self.held(unit or self.t2)]

    def assess(self, batch, unit=None, operation='harvest'):
        kind = 'harvest' if operation == 'harvest' else 'transport'
        return check.assess(kind, unit or self.t2, self.today, batch, operation=operation)

    def harvest(self, batch, unit=None, **fields):
        return stock_services.record_harvest(self.user, unit=unit or self.t2, batch=batch, day=self.today, count=100,
                                             measured_weight_kg=Decimal(300), facility=self.facility,
                                             handling_ack=self.assess(batch, unit).fingerprint or None, **fields)

    def correct(self, batch, answer, medicine=None, last_ago=None, **fields):
        return stock_services.correct_batch(
            self.user, batch=batch, provenance='', medicine_before=answer, medicine_given=medicine,
            medicine_last_day=None if last_ago is None else self.day(last_ago), **fields)


class HeldTests(BeforeArrivalTestCase):
    def test_days_count_from_the_real_last_day_and_hold_from_the_day_they_came(self):
        batch = self.bring(medicine=self.medicine(days=7), last_ago=3, came_ago=1)
        self.assertEqual(self.held_until(), [self.day(-5)])                     # last day + 7 + 1
        [hold] = self.held(self.t2)
        self.assertEqual((hold.batch_id, hold.since), (batch.pk, self.day(1)))
        said = withdrawal.describe(hold)
        self.assertTrue(said.startswith(f'Salmosan vet., given before these fish were taken in on {shown_date(self.day(1))}, last on '
                                        f'{shown_date(self.day(3))}: withdrawal 7 days. '), said)
        self.assertIn('could not be compared with the product text: the dose and the length given before the fish came are not recorded.', said)

    def test_the_withdrawal_on_the_papers_counts_where_it_is_the_longer(self):
        self.bring(medicine=self.medicine(days=7), medicine_withdrawal_days=20)
        self.assertEqual(self.held_until(), [self.day(3 - 20 - 1)])
        [hold] = self.held(self.t2)
        self.assertIn('withdrawal 20 days on the prescription', withdrawal.describe(hold))
        self.assertIn('The product’s is 7 days.', withdrawal.describe(hold))

    def test_a_withdrawal_that_ended_before_they_came_holds_nobody(self):
        batch = self.bring(medicine=self.medicine(days=7), last_ago=12, came_ago=2)
        self.assertEqual(self.held(self.t2), [])
        self.assertIn(NO_WITHDRAWAL, self.assess(batch).notes)

    def test_food_is_refused_destruction_is_ticked_and_a_live_delivery_is_asked(self):
        for answer in ('given', 'unknown'):
            with self.subTest(answer=answer), transaction.atomic():
                batch = self.bring(answer, medicine=self.medicine(days=7) if answer == 'given' else None)
                with self.assertRaises(ValidationError) as caught:
                    self.harvest(batch)
                self.assertEqual(list(caught.exception.message_dict), ['purpose'])
                self.assertFalse(StockOperation.objects.filter(kind='harvest').exists())
                operation = self.harvest(batch, purpose='destruction')
                log = AuditLog.objects.get(entity_id=str(operation.pk), action=AuditLog.Action.CREATE)
                self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
                self.assertEqual(len(self.assess(batch, operation='delivery').warnings), 1)
                transaction.set_rollback(True)

    def test_degree_days_count_from_the_day_after_they_came_only(self):
        """100 degree-days, last given 6 days back, here for 4 days at 10 °C, measured every day of 8 (the 4 before in an
        empty tank): counted from 3 days back, 3 days = 30 today, the 70 left at 10 °C: day 7 from today, harvest day 8 less
        the days counted. The 5 days a course given here would count are not known here."""
        for ago in range(0, 9):
            self.temperature(self.t2, ago, '10')
        batch = self.bring(medicine=self.medicine(degree_days=100), last_ago=6, came_ago=4)
        [hold] = self.held(self.t2)
        self.assertEqual(min(hold.accrual.values), self.day(3))
        self.assertEqual(hold.until, self.day(-7))                              # days 3 back to 6 ahead: ten of 10 °C
        self.assertIn('Its degree-days count from the day after that: the water before is not known here.',
                      withdrawal.describe(hold))
        self.assertEqual(hold.batch_id, batch.pk)

    def test_the_whole_batch_is_held_in_every_unit_and_the_fish_beside_it(self):
        medicine = self.medicine(days=7)
        may_record(self.user, 'add_stockoperation')
        with self.assertRaises(withdrawal.WithdrawalChanged) as asked:          # T-01's fish would wait with them
            self.bring_into_both(medicine)
        self.assertEqual({warning.batch for warning in asked.exception.change.warnings}, {self.batch})
        batch = self.bring_into_both(medicine, withdrawal_ack=asked.exception.change.fingerprint)
        self.assertEqual(self.held_until(self.t1)[0], self.day(-5))
        self.assertEqual(self.held_until(self.t2), [self.day(-5)])
        other = make_unit('T-03', self.hall)
        stock_services.record_transfer(self.user, source=self.t2, batch=batch, day=self.today, reason='other', notes='Test',
                                       legs=[(other, 400)], ack=True)
        self.assertEqual(self.held_until(other), [self.day(-5)])

    def bring_into_both(self, medicine, **fields):
        operation = stock_services.record_input(
            self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery', day=self.day(1), size_mix_ack=True,
            lines=[(self.t1, 500, Decimal(125)), (self.t2, 500, Decimal(125))], medicine_before='given',
            medicine_given=medicine, medicine_last_day=self.day(3), **fields)
        return operation.movements.first().batch

    def test_an_opening_balance_is_asked_the_same(self):
        may_record(self.user, 'change_platformsettings')
        operation = stock_services.record_opening_balance(
            self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery', stocked_on=self.day(400),
            day=self.day(1), year_class=2025, document='Test export', lines=[(self.t2, 1000, Decimal(3000))],
            medicine_before='given', medicine_given=self.medicine(days=7), medicine_last_day=self.day(3))
        self.assertEqual(self.held_until(), [self.day(-5)])
        with self.assertRaises(ValidationError):
            self.harvest(operation.movements.get().batch)

    @minimum_withdrawal(0)                      # the days of rule 8 alone: no temperature is recorded here
    def test_not_known_holds_as_an_unknown_end_and_is_then_listed_as_unresolved(self):
        batch = self.bring('unknown')
        [hold] = self.held(self.t2)
        days = unknown_withdrawal_days()
        self.assertEqual((hold.until, hold.gives_up), (None, self.day(1) + (days + 1) * (self.day(0) - self.day(1))))
        self.assertIn('It is not known whether these fish were given medicine before they were taken in on',
                      withdrawal.describe(hold))
        self.assertEqual(withdrawal.unresolved(hold.gives_up - (self.day(0) - self.day(1))), [])
        [(found, _held)] = withdrawal.unresolved(hold.gives_up)
        self.assertEqual(found, batch)

    def test_a_batch_never_asked_holds_nobody_and_is_said_so_in_the_place_of_the_all_clear(self):
        batch = self.bring('')
        self.assertEqual(self.held(self.t2), [])
        notes = self.assess(batch).notes
        self.assertNotIn(NO_WITHDRAWAL, notes)
        self.assertIn('No medicine withdrawal is recorded, and it was not asked whether these fish were given medicine before '
                      f'they were taken in ({batch.code}): ask who delivered them, and answer it in the batch’s details '
                      '(Production units).', notes)
        self.assertIsNotNone(self.harvest(batch).pk)                            # it holds nobody
        Batch.objects.filter(pk=self.batch.pk).update(medicine_before='')
        with withdrawal_gate.opened('test fixture: the batch came long ago'):
            StockOperation.objects.filter(movements__batch=self.batch).update(
                date=self.day(unknown_withdrawal_days() + 1))
        self.assertIn(NO_WITHDRAWAL, self.assess(self.batch, self.t1).notes)    # too long ago to matter


class NotThisFarmsTreatmentTests(BeforeArrivalTestCase):
    def test_no_sea_lice_report_lists_it_and_no_filed_one_moves(self):
        site, period = self.t2.production_department.site, Period.of(WEEK, self.day(3))
        self.bring(medicine=self.medicine(days=7))
        self.assertEqual(Treatment.objects.count(), 1)
        self.assertEqual(list(lice.week_treatments(site, period)), [])
        self.assertEqual(lice.left_out(site, period), [])
        rows = dict(lice.scope(site, period))
        self.assertEqual(list(rows['treatments']), [])

    def test_it_asks_for_no_paperwork_and_its_day_is_not_changed(self):
        self.bring(medicine=self.medicine(days=7))
        treatment = Treatment.objects.get()
        self.assertEqual(health_read.missing_paperwork(treatment), [])
        for call, fields in ((services.change_last_day, {'end_date': self.today}),
                             (services.complete_paperwork, {'medicine_source': 'store'})):
            with self.subTest(call=call.__name__), self.assertRaises(ValidationError):
                call(self.user, treatment, **fields)
        [row] = self.client.get(reverse('farm:treatments')).context['rows']
        self.assertEqual((row['last_day_url'], row['paperwork_url'], row['take_url'], row['source']), ('', '', '', ''))

    def test_an_in_feed_medicine_given_before_covers_no_feeding_here(self):
        medicine = self.medicine('Florfenicol', days=7, administration='in_feed', kind='antibacterial')
        self.bring(medicine=medicine, last_ago=1, came_ago=1)
        record = type('Feeding', (), {'date': self.day(1), 'unit_id': self.t2.pk})
        self.assertFalse(withdrawal.covered(record))

    @withdrawal_gate.opened('test: the database refuses what the service never writes')
    def test_the_database_keeps_the_reason_and_the_method_of_every_other_treatment(self):
        treatment = self.treat(self.medicine(days=7), 2, 2)
        for fields in ({'reason': ''}, {'method': '', 'medicine': None}):
            with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                Treatment.objects.filter(pk=treatment.pk).update(**fields)


class CorrectedTests(BeforeArrivalTestCase):
    def test_a_batch_never_asked_is_answered_in_its_details_and_a_recorded_harvest_is_asked_about(self):
        batch, medicine = self.bring(''), self.medicine(days=7)
        self.harvest(batch)
        with self.assertRaises(withdrawal.WithdrawalChanged) as asked:
            self.correct(batch, 'given', medicine, 3)
        self.correct(batch, 'given', medicine, 3, withdrawal_ack=asked.exception.change.fingerprint)
        self.assertEqual(Batch.objects.get(pk=batch.pk).medicine_before, 'given')
        self.assertEqual(self.held_until(), [self.day(-5)])
        self.assertEqual(WithdrawalAcknowledgement.objects.count(), 1)

    def test_not_known_answered_no_frees_held_fish_only_past_the_question(self):
        batch = self.bring('unknown')
        with self.assertRaises(withdrawal.WithdrawalChanged) as asked:
            self.correct(batch, 'none')
        self.assertEqual(len(self.held(self.t2)), 1)
        self.correct(batch, 'none', withdrawal_ack=asked.exception.change.fingerprint)
        self.assertEqual(self.held(self.t2), [])
        self.assertEqual((Batch.objects.get(pk=batch.pk).medicine_before, Treatment.objects.count()), ('none', 0))
        self.assertEqual(Treatment.all_objects.get().void_reason, 'Answered: No')

    def test_a_second_medicine_is_added_and_the_later_end_holds(self):
        batch = self.bring(medicine=self.medicine(days=7))
        self.correct(batch, 'given', self.medicine('Florfenicol', days=30, administration='in_feed',
                                                   kind='antibacterial'), 5)
        self.assertEqual(sorted(self.held_until()), [self.day(-5), self.day(-26)])

    def test_a_wrong_medicine_is_voided_whatever_its_age_and_the_question_is_open_again(self):
        batch = self.bring(medicine=self.medicine(days=100), last_ago=60, came_ago=20)
        for answer in ('none', 'unknown'):
            with self.subTest(answer=answer):
                self.assertEqual(self.refused(self.correct, batch, answer), {'medicine_before': [
                    'Salmosan vet. is recorded as given before they came: if that is wrong, void it first under Health › '
                    'Treatments.']})
        self.going_on(services.void_treatment, self.user, Treatment.objects.get(), 'Another batch’s papers')
        self.assertEqual((self.held(self.t2), Batch.objects.get(pk=batch.pk).medicine_before), ([], ''))
        self.correct(batch, 'none')
        self.assertEqual(Batch.objects.get(pk=batch.pk).medicine_before, 'none')

    def test_what_came_with_a_batch_is_voided_with_its_stocking(self):
        batch = self.bring(medicine=self.medicine(days=7))
        operation = StockOperation.objects.get(movements__batch=batch)
        self.going_on(stock_services.void, self.user, operation, 'Another farm’s fish')
        self.assertEqual((Treatment.objects.count(), Treatment.all_objects.get().void_reason), (0, 'Another farm’s fish'))

    def test_an_answer_says_all_of_it_and_no_more(self):
        medicine = self.medicine(days=7)
        for answer, given, last, wrong in (('given', None, 3, 'medicine_given'), ('given', medicine, None, 'medicine_last_day'),
                                           ('given', medicine, 0, 'medicine_last_day'), ('none', medicine, None, 'medicine_given'),
                                           ('unknown', None, 3, 'medicine_last_day')):
            with self.subTest(answer=answer, wrong=wrong):
                errors = self.refused(self.stock, self.t2, 1000, '3000', 1, medicine_before=answer, medicine_given=given,
                                      medicine_last_day=None if last is None else self.day(last))
                self.assertEqual(list(errors), [wrong])
        self.assertEqual(list(self.refused(self.stock, self.t2, 1000, '3000', 1, medicine_before='none', medicine_withdrawal_days=0)),
                         ['medicine_withdrawal_days'])
        self.assertEqual(Batch.objects.count(), 1)


class PagesTests(BeforeArrivalTestCase):
    post, input_data = DialogTests.post, DialogTests.input_data

    def stocking(self, **fields):
        return self.input_data([(self.t2, 5000)], origin='own_hatchery', supplier='', supplier_batch_ref='',
                               token=str(uuid.uuid4()), **fields)

    def test_the_stocking_asks_with_no_default_and_the_answer_is_shown_where_the_fish_are(self):
        url = reverse('farm:stock_input')
        self.assertEqual(self.client.get(url).context['form']['medicine_before'].value() or '', '')
        refused = self.post(url, self.stocking(medicine_before=''))
        self.assertEqual((refused.status_code, list(refused.context['form'].errors)), (422, ['medicine_before']))
        medicine = self.medicine(days=7)
        saved = self.post(url, self.stocking(medicine_before='given', medicine_given=str(medicine.pk),
                                             medicine_last_day=self.day(3).isoformat(), medicine_prescription='RX-9',
                                             medicine_withdrawal_degree_days='500'))
        self.assertEqual(saved.status_code, 204)
        treatment = Treatment.objects.get()
        self.assertEqual(treatment.withdrawal_degree_days, 500)
        self.assertEqual((treatment.prescription_ref, treatment.end_date, treatment.reason), ('RX-9', self.day(3), ''))
        listed = self.client.get(reverse('farm:treatments'))
        self.assertContains(listed, 'given before the fish came')
        [row] = listed.context['rows']
        self.assertEqual([part.batch for part in row['batches']], [treatment.before_batch])
        self.assertTrue(row['batches'][0].held)

    def test_the_question_calls_the_batch_being_stocked_the_new_one_and_takes_its_tick(self):
        self.bring(medicine=self.medicine(days=7))
        data = self.stocking(medicine_before='none', size_mix_ack='on')
        asked = self.post(reverse('farm:stock_input'), data)
        self.assertContains(asked, 'the new batch in T-02 will wait for the harvest with', status_code=422)
        self.assertNotContains(asked, 'a restricted batch', status_code=422)
        saved = self.post(reverse('farm:stock_input'), {
            **data, 'withdrawal_ack': asked.context['form'].withdrawal_change.fingerprint})
        self.assertEqual(saved.status_code, 204)
        new = Batch.objects.latest('created_at')
        [kept] = HandlingAcknowledgement.objects.all()             # the tick, on the batch it stocked
        self.assertEqual((kept.batch, kept.warning, new.medicine_before), (new, 'withdrawal', 'none'))

    def test_the_batchs_details_answer_it_later(self):
        batch = self.bring('')
        url = reverse('farm:stock_batch', args=[batch.pk])
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t2.pk})
        self.assertContains(drawer, 'not asked whether they were given medicine before they came')

        def answer(said, **fields):
            # each dialog posts the version of the batch it was opened with (STK-8)
            opened = self.client.get(url).context['form']
            return self.post(url, {'year_class': '2025', 'provenance': 'farmed', 'version': str(opened['version'].value()),
                                   'medicine_before': said, **fields})
        self.assertEqual(answer('').status_code, 204)                                            # the year alone
        batch.refresh_from_db()
        self.assertEqual((batch.year_class, batch.medicine_before), (2025, ''))
        self.assertEqual(answer('unknown').status_code, 204)
        self.assertEqual(len(self.held(self.t2)), 1)
        asked = answer('none')
        self.assertEqual(asked.status_code, 422)
        self.assertContains(asked, 'withdrawal_ack', status_code=422)
        done = answer('none', withdrawal_ack=asked.context['form'].withdrawal_change.fingerprint)
        self.assertEqual((done.status_code, self.held(self.t2)), (204, []))
