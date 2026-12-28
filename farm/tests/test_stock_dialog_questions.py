"""What two rules of the stock ask of one dialog together: the figures that look typed wrong (audit STK-12), the fish a
listed disease stops (LAW-3) and what fish were given before they came (HLT-2). Each came with its own field; a dialog that
forgets to show one refuses the save for ever, and a stocking entered again without its medicine frees the fish."""
from django.core.exceptions import ValidationError
from django.urls import reverse

from ..forms.stock import DISEASE_FIELDS, BatchInputForm, DiseaseAsked, LooksWrong, OpeningBalanceForm
from ..health import services as health_services
from ..models import Batch, StockOperation, Treatment
from ..stock import services
from ..stock.views import OPERATIONS
from . import test_stock_entered_again as entered_again
from .helpers import going_on
from .test_medicine_before_arrival import BeforeArrivalTestCase

MODAL = {'X-Modal': '1'}


class EveryQuestionHasItsBoxTests(BeforeArrivalTestCase):
    def test_a_dialog_shows_the_box_of_every_question_its_service_asks(self):
        for form in {*(form for form, _heading in OPERATIONS.values()), BatchInputForm, OpeningBalanceForm}:
            asked = {'unusual_ack'} if issubclass(form, LooksWrong) else set()
            if issubclass(form, DiseaseAsked):
                asked |= {name for name in DISEASE_FIELDS if name in form.base_fields}
            with self.subTest(form=form.__name__):
                self.assertTrue(asked)
                self.assertLessEqual(asked, set(form.ack_fields))

    def test_a_harvest_typed_a_zero_wrong_can_be_gone_on_with(self):
        url = reverse('farm:stock_harvest', args=[self.t1.pk])
        data = {'token': '5c3f5a54-0c1e-4f7b-9d0e-6a8f1d2b3c4d', 'batch': self.batch.pk, 'date': self.today.isoformat(),
                'count': '100', 'measured_weight_kg': '125', 'facility': self.facility.pk,
                'handling_ack': self.assess(self.batch, self.t1).fingerprint}
        answer = self.client.post(url, data, headers=MODAL)
        self.assertEqual(answer.status_code, 422)
        form = answer.context['form']
        self.assertEqual([field.name for field in form.shown_acks], ['unusual_ack'])
        ack = form.fields['unusual_ack'].widget.fingerprint
        self.assertContains(answer, f'value="{ack}"', status_code=422)
        self.assertEqual(self.client.post(url, {**data, 'unusual_ack': ack}, headers=MODAL).status_code, 204)


class StockingEnteredAgainTests(BeforeArrivalTestCase):
    """A stocking with a wrong count, voided and entered again: the medicine its fish came with comes along."""
    drawer = entered_again.EnterAgainPageTests.drawer
    posted = entered_again.EnterAgainPageTests.posted

    def again(self, batch, **changed):
        operation = batch.movements.get().operation
        services.void(self.user, operation, 'typed 1000 for 100')
        items, _page = self.drawer(self.t2)
        url = items[operation.pk]['again_url']
        opened, data = self.posted(url)
        answer = self.client.post(url, {**data, **changed}, headers=MODAL)
        self.assertEqual(answer.status_code, 204, answer.context and answer.context['form'].errors)
        return opened, StockOperation.objects.get(replaces=operation).movements.get().batch

    def test_the_medicine_holds_the_fish_as_before(self):
        bath = self.medicine(days=20)
        batch = self.bring(medicine=bath, medicine_prescription='RX-77')
        until = self.held_until()
        _opened, new = self.again(batch)
        self.assertEqual((new.medicine_before, self.held_until()), ('given', until))
        given = Treatment.objects.get(before_batch=new)
        self.assertEqual((given.medicine, given.end_date, given.prescription_ref), (bath, self.day(3), 'RX-77'))

    def test_not_known_stays_not_known(self):
        _opened, new = self.again(self.bring('unknown'))
        self.assertEqual((new.medicine_before, len(self.held(self.t2))), ('unknown', 1))

    def test_a_second_medicine_is_said_and_one_voided_as_wrong_is_not_brought_back(self):
        batch = self.bring(medicine=self.medicine(days=20))
        self.correct(batch, 'given', self.medicine('Betamax vet.', days=30), last_ago=5)
        wrong = self.medicine('Wrongly noted vet.', days=99)
        self.correct(batch, 'given', wrong, last_ago=2)
        going_on(health_services.void_treatment, self.user, Treatment.objects.get(medicine=wrong), 'not these fish')
        opened, new = self.again(batch)
        self.assertContains(opened, 'These fish were also given Betamax vet. before they came')
        self.assertNotContains(opened, 'also given Wrongly noted vet.')
        self.assertEqual([each.medicine.name for each in Treatment.objects.filter(before_batch=new)], ['Salmosan vet.'])


class AnsweredAtOnceTests(BeforeArrivalTestCase):
    def test_an_answer_about_medicine_is_not_written_over_someone_elses(self):
        batch = Batch.objects.get(pk=self.bring('unknown').pk)
        seen = batch.version
        going_on(self.correct, batch, 'none', seen=seen)
        with self.assertRaisesMessage(ValidationError, 'Someone else changed this batch'):
            self.correct(batch, 'given', self.medicine(days=20), last_ago=3, seen=seen)
        self.assertEqual(Batch.objects.get(pk=batch.pk).medicine_before, 'none')
        self.assertFalse(Treatment.objects.filter(before_batch=batch).exists())

    def test_the_answer_and_the_year_class_are_saved_together(self):
        batch = Batch.objects.get(pk=self.bring('').pk)            # stocked before it was asked
        bath = self.medicine(days=20)
        answer = self.client.post(reverse('farm:stock_batch', args=[batch.pk]), {
            'version': batch.version, 'year_class': '2026', 'medicine_before': 'given', 'medicine_given': bath.pk,
            'medicine_last_day': self.day(3).isoformat()}, headers=MODAL)
        self.assertEqual(answer.status_code, 204, answer.context and answer.context['form'].errors)
        batch.refresh_from_db()
        self.assertEqual((batch.year_class, batch.medicine_before, Treatment.objects.get(before_batch=batch).medicine),
                         (2026, 'given', bath))
