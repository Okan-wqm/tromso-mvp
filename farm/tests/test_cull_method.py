"""A cull says how its fish were stunned and killed, with what medicine and by whom (akvakulturdriftsforskriften § 34, read on lovdata
2027-01-02: fish are stunned before they are killed, by a blow to the head, a suitable medicine or another suitable method, and die by
bleeding, an overdose or another suitable method). A cull kept the count, the reason and the notes, so none of it could be shown; one
recorded before says "not recorded", and nothing else."""
import csv
import io
import uuid

from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog
from farm import withdrawal_gate

from ..models import Medicine, StockOperation
from ..stock import said, services
from .test_stock import StockTestCase

MODAL = {'X-Modal': '1'}


class CullMethodTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=1000)
        self.drug = Medicine.objects.create(name='Test benzocaine', kind='anaesthetic', administration='bath', active_substance='benzocaine')
        self.lice = Medicine.objects.create(name='Test lice bath', kind='lice', administration='bath', active_substance='x',
                                            lice_report_code='ANNET_VIRKESTOFF')
        self.url = reverse('farm:stock_cull', args=[self.t1.pk])
        self.client.force_login(self.user)

    def post(self, look='next', **fields):
        return self.client.post(f'{self.url}?ui={look}', {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'count': '5', 'reason': 'sick',
            'notes': '', **fields}, headers=MODAL)

    def facts(self, operation):
        return said.facts(operation, list(operation.movements.all()))

    def test_the_method_is_asked_the_medicine_is_an_anaesthetic_and_both_are_kept_logged_and_listed(self):
        answer = self.post()
        self.assertEqual(answer.status_code, 422)
        self.assertEqual(set(answer.context['form'].errors), {'method'})
        self.assertEqual(list(answer.context['form'].fields['medicine'].queryset), [self.drug])
        self.assertEqual(self.post(method='overdose', medicine=str(self.drug.pk), by='The boat crew').status_code, 204)
        cull = StockOperation.objects.get(kind='cull')
        self.assertEqual((cull.cull_method, cull.cull_medicine, cull.culled_by), ('overdose', self.drug, 'The boat crew'))
        self.assertEqual(self.facts(cull), [f'Overdose of an anaesthetic · {self.drug} · killed by The boat crew'])
        entry = AuditLog.objects.get(entity_type='stock operation', entity_id=str(cull.pk))
        self.assertEqual((entry.changes['How they were killed'][1], entry.changes['Killed by'][1], entry.severity),
                         ({'msgid': 'Overdose of an anaesthetic'}, 'The boat crew', AuditLog.Severity.NORMAL))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:stock_records'), {'ui': look})
            self.assertContains(page, 'Overdose of an anaesthetic')
        file = self.client.get(reverse('farm:stock_records'), {'format': 'csv'})
        row = [row for row in csv.DictReader(io.StringIO(b''.join(file).decode('utf-8-sig'))) if row['operation'] == 'cull'][0]
        self.assertEqual((row['cull_method'], row['cull_medicine'], row['culled_by']), ('overdose', str(self.drug.name), 'The boat crew'))

    def test_a_cull_recorded_before_says_it_is_not_recorded(self):
        cull = services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=5, reason='sick')
        self.assertEqual(self.facts(cull), ['how they were killed is not recorded'])
        self.assertEqual(self.facts(self.mortality(self.batch, 5)), [])

    def test_fish_killed_without_being_stunned_are_recorded_said_and_critical(self):
        self.assertEqual(self.post(method='not_stunned').status_code, 204)
        page = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk)})
        [message] = [str(each) for each in page.context['messages']]
        self.assertIn('They were killed without being stunned: fish must be stunned first (akvakulturdriftsforskriften § 34).', message)
        entry = AuditLog.objects.filter(entity_type='stock operation').latest('created_at')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)

    def test_what_does_not_go_together_is_said_on_its_field(self):
        for fields, name in (({'method': 'other'}, 'notes'), ({'method': 'blow', 'medicine': str(self.drug.pk)}, 'medicine'),
                             ({'method': 'overdose', 'medicine': str(self.lice.pk)}, 'medicine')):
            with self.subTest(fields=fields):
                answer = self.post(**fields)
                self.assertEqual((answer.status_code, set(answer.context['form'].errors)), (422, {name}))
        self.assertFalse(StockOperation.objects.filter(kind='cull').exists())

    def test_entered_again_it_begins_with_what_was_said(self):
        self.post(method='medicine_bled', medicine=str(self.drug.pk), by='The boat crew')
        cull = StockOperation.objects.get(kind='cull')
        services.void(self.user, cull, 'Wrong number')
        Medicine.objects.update(status='inactive')                             # off the list since: still offered for this one
        self.assertEqual(list(self.client.get(self.url, headers=MODAL).context['form'].fields['medicine'].queryset), [])
        form = self.client.get(self.url, {'replaces': str(cull.pk)}, headers=MODAL).context['form']
        self.assertEqual((form['method'].value(), form['medicine'].value(), form['by'].value()),
                         ('medicine_bled', self.drug.pk, 'The boat crew'))
        self.assertEqual(self.post(replaces=str(cull.pk), method='medicine_bled', medicine=str(self.drug.pk)).status_code, 204)

    def test_the_database_keeps_them_to_a_cull(self):
        dead = self.mortality(self.batch, 5)
        cull = services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=5, reason='sick', method='blow')
        for operation, fields in ((dead, {'cull_method': 'blow'}), (dead, {'culled_by': 'x'}), (cull, {'cull_method': 'magic'}),
                                  (cull, {'cull_medicine': self.drug})):
            with (self.subTest(fields=fields), withdrawal_gate.opened('test: the constraints alone'), self.assertRaises(IntegrityError),
                  transaction.atomic()):
                StockOperation.objects.filter(pk=operation.pk).update(**fields)
