"""Medicine taken from the store against the treatment's dose (the owner's suggestions, A1; farm/health/dose.py): a store treatment
has no amount when it is saved, so its dose is asked about where the medicine is taken. More in all than the dose gives is asked
about and gone past with a tick; less never is, as the next taking may bring the rest."""
from decimal import Decimal

from django.urls import reverse

from core.models import AuditLog
from farm.models import Medicine
from farm.tests.test_treatment_dose import shown

from ..models import InventoryOperation
from .test_draws import DrawFixtures

D = Decimal
SAID = 'With this, 1.9 L of Test Florfenicol is taken for the treatment: 58 % above the 1.2 L its dose gives'


class TakenAgainstTheDoseTests(DrawFixtures):
    """80 kg of fish at 10 mg/kg for three days, of a medicine of 2 mg/mL: 1.2 L."""

    def setUp(self):
        super().setUp()
        Medicine.objects.filter(pk=self.medicine.pk).update(strength_value=D(2), strength_unit='MILLIGRAM_PER_MILLILITER')
        self.medicine.refresh_from_db()
        self.treatment = self.course(dose_value=D(10), dose_unit='mg_kg_day')

    def test_the_takings_together_are_asked_about_above_the_dose_and_never_below_it(self):
        self.take(quantity=D('0.4'))
        second = self.take(quantity=D('0.9'))
        entry = AuditLog.objects.get(entity_type='inventory operation', entity_id=str(second.pk), action='create')
        self.assertEqual(entry.severity, AuditLog.Severity.NORMAL)
        refused = self.refused(self.take, quantity=D('0.6'))
        self.assertEqual(list(refused), ['dose_ack'])
        self.assertTrue(refused['dose_ack'][0].startswith(SAID), refused)
        third = self.take(quantity=D('0.6'), acks=['dose_ack'])
        entry = AuditLog.objects.get(entity_type='inventory operation', entity_id=str(third.pk), action='create')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertTrue(entry.changes['Warnings acknowledged'][1].startswith(SAID))
        self.assertFalse(InventoryOperation.objects.get(pk=third.pk).medicine_ack)      # its own question, not another's

    def test_the_dialog_says_what_the_dose_gives_and_asks_with_its_box(self):
        self.take(quantity=D('0.4'))
        address = reverse('inventory:take', args=[self.treatment.pk])
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(address, {'ui': look})
                self.assertIn('Its dose gives 1.2 L (10 mg/kg biomass per day × 80 kg of fish, as stocked on', shown(page))
                self.assertIn('Taken so far: 0.4 L.', shown(page))
                self.assertNotIn('dose_ack', shown(page))
                data = {'token': str(page.context['form'].fields['token'].initial), 'at': '', 'side': '', 'quantity': '1.5',
                        'source': f'{self.cabinet.pk}:{self.medicine_lot().pk}', 'date': self.day(2).isoformat()}
                asked = self.client.post(f'{address}?ui={look}', data)
                self.assertEqual(asked.status_code, 422)
                self.assertIn(SAID, shown(asked))
                self.assertIn('dose_ack', shown(asked))
        self.client.post(address, {**data, 'dose_ack': 'on'})
        self.assertEqual(self.held(), D('0.6'))

    def test_a_bath_says_the_concentration_all_that_is_taken_gives(self):
        unit = self.treatment.units.get()
        type(unit).objects.filter(pk=unit.pk).update(water_depth=D('0.2'))               # 10 m x 5 m x 0.2 m: 10 m³
        bath = self.course(first=2, last=2, dose_value=D('0.2'), dose_unit='mg_l')      # 0.2 mg/L of 10 m³ at 2 mg/mL: 1 L
        address = reverse('inventory:take', args=[bath.pk])
        page = self.client.get(address, {'ui': 'next'})
        self.assertIn('Its dose gives 1 L (', shown(page))
        self.assertNotIn('Taken so far', shown(page))
        data = {'token': str(page.context['form'].fields['token'].initial), 'at': '', 'side': '', 'quantity': '0.4',
                'source': f'{self.cabinet.pk}:{self.medicine_lot().pk}', 'date': self.day(2).isoformat()}
        saved = self.client.post(f'{address}?ui=next', data, follow=True)
        said = '0.4 L in 10 m³ of water gives 0.08 mg/L; the dose is 0.2 mg/L.'
        self.assertIn(f'Taken in all: {said}', [str(message) for message in saved.context['messages']])
        page = self.client.get(address, {'ui': 'next'})
        self.assertIn(f'Taken so far: 0.4 L. {said}', shown(page))
        data = {**data, 'token': str(page.context['form'].fields['token'].initial), 'quantity': '0.8'}
        asked = self.client.post(f'{address}?ui=next', data)               # 1.2 L, 20 % above: a bath is asked above 10 %
        self.assertEqual(asked.status_code, 422)
        self.assertIn('1.2 L in 10 m³ of water gives 0.24 mg/L; the dose is 0.2 mg/L.', shown(asked))

    def test_what_cannot_be_compared_is_said_before_the_taking(self):
        page = self.client.get(reverse('inventory:take', args=[self.course().pk]))
        self.assertContains(page, 'The amount is not checked against the dose: no dose is said.')
