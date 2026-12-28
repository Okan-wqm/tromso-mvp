"""What a used medicine is stays as it was given (HLT-3, 28.12.2026): a treatment names its medicine and copies nothing of
it, so an edit of the medicine rewrote what the fish had been given, on the Treatments page and in a past week's lice
report, unasked."""
from django.core.exceptions import ValidationError
from django.urls import reverse

from ..health import services
from ..models import Medicine
from .test_health import HealthTestCase, medicine_data


class UsedMedicineTests(HealthTestCase):
    OTHER = {'kind': 'antibacterial', 'administration': 'injection', 'active_substance': 'florfenicol',
             'lice_report_code': ''}

    def edit(self, medicine, **fields):
        return self.client.post(reverse('farm:medicine_edit', args=[medicine.pk]),
                                medicine_data(version=str(Medicine.objects.get(pk=medicine.pk).version), **fields))

    def stored(self, medicine):
        return Medicine.objects.values('name', 'notes', *Medicine.FIXED).get(pk=medicine.pk)

    def test_a_medicine_a_treatment_names_keeps_what_the_fish_were_given(self):
        medicine = self.medicine(days=1, strength_value=500, strength_unit='MILLIGRAM_PER_GRAM')
        self.treat(medicine, 5, 5)
        before = self.stored(medicine)
        answer = self.edit(medicine, name='Another product', **self.OTHER)
        self.assertEqual(self.stored(medicine), before)
        self.assertEqual(sorted(answer.context['form'].errors), sorted(Medicine.FIXED))

    def test_its_name_its_notes_and_a_strength_never_given_stay_open(self):
        medicine = self.medicine(days=1)
        self.treat(medicine, 5, 5)
        self.edit(medicine, name='Salmosan vet. 500 mg/g', notes='Keep dry', active_substance='Azamethiphos',
                  strength_value='500', strength_unit='MILLIGRAM_PER_GRAM')
        self.assertEqual(self.stored(medicine), {
            'name': 'Salmosan vet. 500 mg/g', 'notes': 'Keep dry', 'kind': 'lice', 'administration': 'bath',
            'active_substance': 'Azamethiphos', 'lice_report_code': 'AZAMETHIPHOS', 'strength_value': 500,
            'strength_unit': 'MILLIGRAM_PER_GRAM'})

    def test_one_no_treatment_names_is_changed_freely(self):
        medicine = self.medicine(days=1)
        self.edit(medicine, name='Another product', **self.OTHER)
        self.assertEqual({name: self.stored(medicine)[name] for name in self.OTHER}, self.OTHER)

    def test_a_voided_treatment_was_given_with_it_all_the_same(self):
        medicine = self.medicine(name='No row')
        course = self.treat(medicine, 5, 5)
        self.going_on(services.void_treatment, self.user, course, 'the wrong tank')
        medicine.active_substance = 'florfenicol'
        with self.assertRaises(ValidationError) as refused:
            medicine.full_clean()
        self.assertEqual(list(refused.exception.message_dict), ['active_substance'])
