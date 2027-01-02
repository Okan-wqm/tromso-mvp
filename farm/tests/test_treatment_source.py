"""Where a treatment's medicine came from (plan/medicine-stock/SPEC.md v2, 2.5, 4.1, 4.5, 5.9; H1): asked with no
default, from the farm's store, brought for this treatment (who supplied it, its lots, the document) or in medicated
feed. A treatment is always saved: a source not said, or a medicine brought with no supplier, is a warning gone past
with the box, logged critical; the treatment holds its fish and is marked until its paperwork is completed. What
contradicts itself is refused, by the write path and by the database."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog

from .. import withdrawal_gate
from ..health import services
from ..models import Treatment
from .helpers import PRESCRIBED, brought_data, not_asked_again
from .test_health import HealthTestCase, treatment_data

NOT_SAID = 'Where the medicine came from is not said: the treatment is saved and marked until it is completed.'
NO_SUPPLIER = 'Who supplied it is not said: the treatment is saved and marked until it is completed.'


class SourceTestCase(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())

    def record(self, medicine, **fields):
        values = {'units': [self.t1], 'method': medicine.administration, 'reason': 'sea_lice',
                  'start_date': self.day(2), 'end_date': self.day(1), 'medicine': medicine,
                  **self.record_said(fields), **fields}
        return services.record_treatment(self.user, **values)

    @staticmethod
    def record_said(fields):
        """The rest of the medicine record, said, so that these tests ask about the source alone: the prescription, and the
        amount unless it is what is taken from the store (test_treatment_record.py tests those two)."""
        amount = {} if fields.get('medicine_source') == 'store' else {'amount_value': Decimal('0.4'), 'amount_unit': 'KILO'}
        return {**PRESCRIBED, **amount}

    def warnings_of(self, medicine, **fields):
        return services.handling([self.t1], self.day(2), medicine.administration, medicine, 'sea_lice',
                                 source=fields.get('medicine_source', ''), supplier=fields.get('outside_supplier'),
                                 last_day=self.day(1), amount=fields.get('amount_value', Decimal('0.4')), prescribed_by=PRESCRIBED['prescribed_by'],
                                 prescription_ref=PRESCRIBED['prescription_ref'], prescribed_degree_days=PRESCRIBED['withdrawal_degree_days'])

    def gone_past(self, medicine, **fields):
        """Recorded as the person does: refused on the box while its warnings are not gone past, then sent with them."""
        self.assertEqual(list(self.refused(self.record, medicine, **fields)), ['handling_ack'])
        return self.record(medicine, handling_ack=self.warnings_of(medicine, **fields).fingerprint, **fields)

    def entry(self, treatment):
        return AuditLog.objects.get(entity_type='treatment', entity_id=str(treatment.pk), action='create')


class SourceTests(SourceTestCase):
    def test_a_source_not_said_is_a_warning_and_the_treatment_is_saved_holds_its_fish_marked_and_logged_critical(self):
        from ..health.read import missing_paperwork
        medicine = self.medicine(days=7)
        self.assertEqual(self.warnings_of(medicine).messages(), [NOT_SAID])
        treatment = self.gone_past(medicine, amount_value=Decimal('1.5'), amount_unit='KILO')
        treatment.refresh_from_db()
        self.assertEqual((treatment.medicine_source, treatment.amount_value), ('', Decimal('1.500')))
        self.assertEqual(len(self.held()), 1)              # the withdrawal counts regardless of the paperwork
        self.assertEqual(missing_paperwork(treatment), ['medicine_source'])
        entry = self.entry(treatment)
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertEqual(entry.changes['Paperwork warnings acknowledged'], [None, NOT_SAID])

    def test_a_medicine_brought_with_its_supplier_lots_and_document_asks_nothing(self):
        from ..health.read import missing_paperwork
        medicine = self.medicine(days=7)
        fields = {'medicine_source': 'outside', 'outside_supplier': self.pharma, 'outside_lots': ' S-77 ',
                  'outside_reference': ' 4411 '}
        self.assertEqual(self.warnings_of(medicine, **fields).messages(), [])
        treatment = self.record(medicine, amount_value=Decimal('0.4'), amount_unit='KILO', **fields)
        treatment.refresh_from_db()
        self.assertEqual((treatment.medicine_source, treatment.outside_supplier, treatment.outside_lots,
                          treatment.outside_reference, treatment.amount_value),
                         ('outside', self.pharma, 'S-77', '4411', Decimal('0.400')))
        self.assertEqual(missing_paperwork(treatment), [])
        entry = self.entry(treatment)
        self.assertEqual(entry.severity, AuditLog.Severity.NORMAL)
        self.assertEqual((entry.changes['Where the medicine came from'], entry.changes['Supplied by'],
                          entry.changes['Lot numbers'], entry.changes['Document number']),
                         ([None, {'msgid': 'Brought for this treatment'}], [None, 'Pharmaq AS (PHQ)'], [None, 'S-77'], [None, '4411']))

    def test_a_medicine_brought_with_no_supplier_is_a_warning_and_marked(self):
        from ..health.read import missing_paperwork
        medicine = self.medicine(days=7)
        self.assertEqual(self.warnings_of(medicine, medicine_source='outside').messages(), [NO_SUPPLIER])
        treatment = self.gone_past(medicine, medicine_source='outside', outside_lots='S-77')
        self.assertEqual(missing_paperwork(treatment), ['outside_supplier'])
        self.assertEqual(self.entry(treatment).severity, AuditLog.Severity.CRITICAL)

    def test_a_medicine_from_the_store_has_no_typed_amount(self):
        from ..health.read import missing_paperwork
        medicine = self.medicine(days=7)
        refused =self.refused(self.record, medicine, medicine_source='store', amount_value=Decimal('0.4'),
                               amount_unit='KILO')
        self.assertEqual(refused, {'amount_value': [
            'The amount of a medicine from the store is what is taken from the store: leave it empty.']})
        treatment = self.record(medicine, medicine_source='store')
        self.assertEqual((treatment.medicine_source, treatment.amount_value, missing_paperwork(treatment)),
                         ('store', None, []))
        self.assertEqual(self.entry(treatment).severity, AuditLog.Severity.NORMAL)

    def test_medicated_feed_is_a_source_of_an_in_feed_treatment_only(self):
        bath = self.medicine(days=7)
        self.assertEqual(self.refused(self.record, bath, medicine_source='medicated_feed'),
                         {'medicine_source': ['Only an in-feed treatment is given in medicated feed.']})
        slice_ = self.medicine(name='Slice vet.', administration='in_feed', active_substance='emamectin', days=60)
        treatment = self.record(slice_, medicine_source='medicated_feed', amount_value=Decimal('12'),
                                amount_unit='KILO')
        self.assertEqual((treatment.medicine_source, treatment.amount_value), ('medicated_feed', Decimal('12')))

    def test_the_outside_details_are_a_brought_medicines_and_a_treatment_without_a_medicine_has_no_source(self):
        medicine = self.medicine(days=7)
        for fields, field in (({'medicine_source': 'store', 'outside_supplier': self.pharma}, 'outside_supplier'),
                              ({'medicine_source': 'store', 'outside_lots': 'S-77'}, 'outside_lots'),
                              ({'outside_reference': '4411'}, 'outside_reference')):
            with self.subTest(fields=fields):
                self.assertEqual(self.refused(self.record, medicine, method=medicine.administration, **fields), {
                    field: ['The supplier, the lots and the document are of a medicine brought for this treatment.']})
        refused = self.refused(services.record_treatment, self.user, units=[self.t1], method='thermal',
                               reason='sea_lice', start_date=self.day(1), end_date=self.day(1), medicine_source='store')
        self.assertEqual(refused, {'medicine_source': ['A treatment without a medicine has no medicine to come '
                                                       'from anywhere.']})
        thermal = services.record_treatment(self.user, units=[self.t1], method='thermal', reason='sea_lice',
                                            start_date=self.day(1), end_date=self.day(1))
        self.assertEqual(thermal.medicine_source, '')                # never asked: no warning without a medicine

    def test_the_supplier_is_one_of_medicines(self):
        medicine = self.medicine(days=7)
        refused = self.refused(self.record, medicine, medicine_source='outside', outside_supplier=self.vet)
        self.assertEqual(refused, {'outside_supplier': ['Choose a supplier of medicines and vaccines.']})

    def test_the_database_refuses_what_contradicts_itself(self):
        medicine = self.medicine(days=7)
        bath = self.record(medicine, medicine_source='outside', outside_supplier=self.pharma)
        thermal = services.record_treatment(self.user, units=[self.t1], method='thermal', reason='sea_lice',
                                            start_date=self.day(1), end_date=self.day(1))
        cases = [
            (thermal, {'medicine_source': 'outside'}, 'chk_treatments_source'),
            (bath, {'medicine_source': 'elsewhere', 'outside_supplier': None}, 'chk_treatments_source'),
            (bath, {'medicine_source': 'medicated_feed', 'outside_supplier': None},
             'chk_treatments_medicated_feed_source'),
            (bath, {'medicine_source': 'store'}, 'chk_treatments_outside_fields'),
            (bath, {'medicine_source': '', 'outside_supplier': None, 'outside_lots': 'S-1'},
             'chk_treatments_outside_fields'),
            (bath, {'medicine_source': 'store', 'outside_supplier': None, 'amount_value': Decimal('1'),
                    'amount_unit': 'KILO'}, 'chk_treatments_store_amount'),
        ]
        for treatment, values, name in cases:
            with self.subTest(values=values):
                with withdrawal_gate.opened('test: a row written behind the write path'), \
                        self.assertRaisesMessage(IntegrityError, name), transaction.atomic():
                    Treatment.objects.filter(pk=treatment.pk).update(**values)


class SourcePageTests(SourceTestCase):
    def test_the_dialog_asks_where_the_medicine_came_from_with_no_default_and_stores_the_answer(self):
        form = self.client.get(reverse('farm:treatment_record')).context['form']
        self.assertIsNone(form['medicine_source'].value() or None)
        self.assertEqual([value for value, _label in form.fields['medicine_source'].choices],
                         ['', 'store', 'outside', 'medicated_feed'])
        self.assertEqual(set(form.fields['outside_supplier'].queryset), {self.pharma})
        medicine = self.medicine(days=7)
        data = treatment_data([self.t1], method='bath', medicine=str(medicine.pk), start_date=self.day(2).isoformat(),
                              end_date=self.day(1).isoformat(), amount_value='0,4', amount_unit='KILO',
                              medicine_source='outside', outside_supplier=str(self.pharma.pk), outside_lots='S-77',
                              outside_reference='4411', **PRESCRIBED)
        back = reverse('farm:treatments')
        response = self.client.post(f"{reverse('farm:treatment_record')}?next={back}", data,
                                    headers={'Accept-Language': 'nb'})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        treatment = Treatment.objects.get()
        self.assertEqual((treatment.medicine_source, treatment.outside_supplier, treatment.outside_lots,
                          treatment.outside_reference, treatment.amount_value),
                         ('outside', self.pharma, 'S-77', '4411', Decimal('0.400')))

    def test_a_source_not_said_is_asked_in_the_dialog_and_gone_past_with_its_box(self):
        medicine = self.medicine(days=7)
        data = treatment_data([self.t1], method='bath', medicine=str(medicine.pk), start_date=self.day(2).isoformat(),
                              end_date=self.day(1).isoformat(), **{**brought_data(), 'medicine_source': '',
                                                                   'outside_supplier': ''})
        asked = self.client.post(reverse('farm:treatment_record'), data)
        self.assertEqual(asked.status_code, 422)
        self.assertContains(asked, NOT_SAID, status_code=422)
        data['handling_ack'] = asked.context['form'].handling.fingerprint
        self.assertEqual(self.client.post(reverse('farm:treatment_record'), data).status_code, 302)
        self.assertEqual(Treatment.objects.get().medicine_source, '')

    def test_the_list_says_where_each_medicine_came_from_and_marks_missing_paperwork(self):
        medicine = self.medicine(days=7)
        feed_medicine = self.medicine(name='Slice vet.', administration='in_feed', active_substance='emamectin',
                                      days=60)
        brought = self.record(medicine, medicine_source='outside', outside_supplier=self.pharma, outside_lots='S-77',
                              outside_reference='4411')
        unnamed = self.gone_past(medicine, medicine_source='outside')
        fed = self.record(feed_medicine, medicine_source='medicated_feed')
        unsaid = self.gone_past(medicine)
        page = self.client.get(reverse('farm:treatments'))
        said = {row['treatment'].pk: row['source'] for row in page.context['rows']}
        self.assertEqual(said, {
            brought.pk: 'Brought by Pharmaq AS; lots: S-77; document 4411',
            unnamed.pk: 'Brought; supplier not recorded',
            fed.pk: 'In medicated feed',
            unsaid.pk: 'Where the medicine came from was not recorded',
        })
        marked = {row['treatment'].pk for row in page.context['rows'] if row['paperwork_url']}
        self.assertEqual(marked, {unnamed.pk, unsaid.pk})
        self.assertContains(page, 'Brought by Pharmaq AS; lots: S-77; document 4411')
        self.assertContains(page, 'Paperwork missing', count=2)
