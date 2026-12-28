"""What the law asks of a treatment's medicine record beside where the medicine came from (LAW-6; 4-G2, 10-G2): the amount
used, and for a prescription-only medicine who prescribed it and the prescription's number. What is not said is asked
about, gone past with the box, logged critical and marked until Complete the paperwork fills it; never refused. The amount
of a course still running is asked for once it is over."""
from decimal import Decimal

from django.urls import reverse

from core.models import AuditLog

from .. import withdrawal_gate
from ..health import services
from ..health.read import missing_paperwork
from ..models import Medicine, Treatment
from .helpers import brought_data
from .test_health import HealthTestCase, treatment_data

NO_AMOUNT = 'The amount used is not said, and the medicine record must hold it'
NO_PRESCRIBER = 'Salmosan vet. is prescription only, and who prescribed it is not said'
NO_NUMBER = 'Salmosan vet. is prescription only, and the prescription’s number is not said'
UNSAID = {'amount_value': None, 'amount_unit': '', 'prescribed_by': '', 'prescription_ref': ''}


class MedicineRecordTests(HealthTestCase):
    def data(self, medicine, **fields):
        said = {**brought_data(self.pharma), **{name: value or '' for name, value in fields.items()}}
        return treatment_data([self.t1], method='bath', medicine=str(medicine.pk), start_date=self.day(1).isoformat(),
                              end_date=self.day(1).isoformat(), **said)

    def gone_past(self, medicine, **fields):
        """Posted as the person does it: refused with the warnings, then sent with their box. (the treatment, the words)"""
        address, data = reverse('farm:treatment_record'), self.data(medicine, **fields)
        asked = self.client.post(address, data)
        self.assertEqual(asked.status_code, 422)
        self.assertEqual(list(asked.context['form'].errors), ['handling_ack'])
        checked = asked.context['form'].handling
        self.assertEqual(self.client.post(address, {**data, 'handling_ack': checked.fingerprint}).status_code, 302)
        return Treatment.objects.latest('created_at'), checked.messages()

    def test_what_is_not_said_is_asked_saved_marked_and_logged_critical(self):
        treatment, words = self.gone_past(self.medicine(days=7), **UNSAID)
        self.assertEqual([text.split(': the treatment is saved')[0] for text in words], [NO_AMOUNT, NO_PRESCRIBER, NO_NUMBER])
        self.assertEqual(missing_paperwork(treatment), ['amount_value', 'prescribed_by', 'prescription_ref'])
        entry = AuditLog.objects.get(entity_type='treatment', entity_id=str(treatment.pk), action='create')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertIn(NO_PRESCRIBER, entry.changes['Paperwork warnings acknowledged'][1])
        self.assertEqual(len(self.held()), 1)                             # the withdrawal counts whatever the paperwork
        [row] = self.client.get(reverse('farm:treatments')).context['rows']
        self.assertTrue(row['paperwork_missing'])

    def test_a_medicine_without_a_prescription_is_asked_for_its_amount_only(self):
        medicine = self.medicine(days=7, prescription_only=False)
        treatment, words = self.gone_past(medicine, **UNSAID)
        self.assertEqual(missing_paperwork(treatment), ['amount_value'])
        self.assertEqual(len(words), 1)

    def test_a_blank_typed_as_a_space_is_not_said(self):
        treatment, _words = self.gone_past(self.medicine(days=7), prescribed_by=' ')
        self.assertEqual(missing_paperwork(treatment), ['prescribed_by'])

    def test_a_record_that_says_it_all_asks_nothing(self):
        answer = self.client.post(reverse('farm:treatment_record'), self.data(self.medicine(days=7)))
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(missing_paperwork(Treatment.objects.get()), [])

    def test_the_amount_of_a_running_course_is_asked_for_once_it_is_over(self):
        course = self.treat(self.medicine(days=7), 1, -2, amount_value=None, amount_unit='')      # nothing asked
        self.assertEqual(missing_paperwork(course), [])
        with withdrawal_gate.opened('test: the course as it stands a few days later'):
            Treatment.objects.filter(pk=course.pk).update(start_date=self.day(4), end_date=self.day(1))
        self.assertEqual(missing_paperwork(Treatment.objects.get()), ['amount_value'])

    def test_what_is_taken_from_the_store_is_its_amount(self):
        treatment = self.treat(self.medicine(days=7), 1, 1, medicine_source='store')
        self.assertEqual(missing_paperwork(treatment), [])

    def test_a_treatment_without_a_medicine_is_asked_nothing(self):
        self.assertEqual(missing_paperwork(self.treat(None, 1, 1)), [])

    def test_the_paperwork_is_completed_later(self):
        treatment, _words = self.gone_past(self.medicine(days=7), **UNSAID)
        address = reverse('farm:treatment_paperwork', args=[treatment.pk])
        fields = self.client.get(address).context['form'].fields
        self.assertLessEqual({'amount_value', 'amount_unit', 'prescribed_by', 'prescription_ref'}, set(fields))
        refused = self.client.post(address, {'amount_value': '1,5', 'prescribed_by': 'Dr. Hansen'},
                                   headers={'Accept-Language': 'nb'})
        self.assertEqual(refused.status_code, 422)                       # an amount needs its unit
        self.assertEqual(list(refused.context['form'].errors), ['amount_unit'])
        done = self.client.post(address, {'amount_value': '1,5', 'amount_unit': 'KILO', 'prescribed_by': 'Dr. Hansen',
                                          'prescription_ref': 'RX-9'}, headers={'Accept-Language': 'nb'})
        self.assertEqual(done.status_code, 302)
        treatment.refresh_from_db()
        self.assertEqual((treatment.amount_value, treatment.amount_unit, treatment.prescribed_by, treatment.prescription_ref),
                         (Decimal('1.500'), 'KILO', 'Dr. Hansen', 'RX-9'))
        self.assertEqual(missing_paperwork(treatment), [])
        entry = AuditLog.objects.filter(entity_type='treatment', entity_id=str(treatment.pk), action='update').get()
        self.assertEqual(entry.changes['Prescribed by'], [None, 'Dr. Hansen'])

    def test_a_recorded_prescription_is_not_changed(self):
        treatment = self.treat(self.medicine(days=7), 1, 1)
        refused = self.refused(services.complete_paperwork, self.user, treatment, prescribed_by='Somebody else')
        self.assertEqual(list(refused), ['prescribed_by'])

    def test_a_store_medicine_is_offered_no_amount(self):
        medicine = self.medicine(days=7)
        treatment = self.treat(medicine, 1, 1, medicine_source='store')
        Medicine.objects.filter(pk=medicine.pk).update(prescription_only=True)
        self.assertNotIn('amount_value', self.client.get(
            reverse('farm:treatment_paperwork', args=[treatment.pk])).context['form'].fields)
