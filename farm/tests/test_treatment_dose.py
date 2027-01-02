"""The dose of a treatment against its amount of medicine (the owner's suggestions, A1; farm/health/dose.py): the two stood side by
side and nothing compared them, so a zero too many was saved without a word. An amount further from its dose than the farm's limit
is asked about where it is entered, never refused; what cannot be compared is said with its reason."""
import re
from datetime import timedelta
from decimal import Decimal
from html import unescape
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from core.models import AuditLog, PlatformSettings

from ..health import dose
from ..models import Medicine, Treatment
from .helpers import brought_data, not_asked_again
from .test_health import HealthTestCase, treatment_data

D = Decimal


def shown(response):
    return re.sub(r'\\u([0-9a-f]{4})', lambda found: chr(int(found[1], 16)), unescape(response.content.decode()))


def unit(code='T-01', water=None, volume=None):
    return SimpleNamespace(pk=code, code=code, water_volume_m3=None if water is None else D(water),
                           volume_m3=None if volume is None else D(volume))


class GivenTests(SimpleTestCase):
    """What a dose gives, worked by hand for medicines as they are sold."""

    def given(self, dose_, per, strength, of, in_unit, days=1, method='bath', water='1000', kilos='100000', fish=0):
        from datetime import date
        first = date(2026, 5, 4)
        medicine = Medicine(name='Test', strength_value=None if strength is None else D(strength), strength_unit=of)
        with mock.patch.object(dose, '_held', lambda units, day: (D(kilos), fish, None)):
            return dose.given([unit(water=water)], first, first + timedelta(days=days - 1), method, medicine, D(dose_), per,
                              in_unit)

    def test_the_amounts_of_medicines_as_they_are_sold(self):
        for name, case, amount in (
                # 0.05 mg/kg a day for 7 days in 100 t of fish: 35 g of emamectin, in a premix of 2 mg/g
                ('emamectin in feed', ('0.05', 'mg_kg_day', '2', 'MILLIGRAM_PER_GRAM', 'KILO', 7, 'in_feed'), '17.5'),
                ('the same premix, g/kg', ('0.05', 'mg_kg_day', '2', 'GRAM_PER_KILO', 'GRAM', 7, 'in_feed'), '17500'),
                # the feed itself as the medicine: 5 mg in a kg of it
                ('medicated feed', ('0.05', 'mg_kg_day', '5', 'MILLIGRAM_PER_KILO', 'TONN', 7, 'in_feed'), '7'),
                ('florfenicol', ('10', 'mg_kg_day', '50', 'PROSENT', 'KILO', 10, 'in_feed'), '20'),
                # 0.1 mg/L in 1,000 m³: 100 g of azamethiphos, half of the powder
                ('azamethiphos', ('0.1', 'mg_l', '500', 'MILLIGRAM_PER_GRAM', 'GRAM'), '200'),
                ('deltamethrin', ('0.002', 'mg_l', '10', 'MILLIGRAM_PER_MILLILITER', 'LITER'), '0.2'),
                # 1,500 mg/L in 1,000 m³: 1.5 t of peroxide; 50 % is 500 g in a kg, or in a litre
                ('peroxide, weighed', ('1500', 'mg_l', '50', 'PROSENT', 'TONN'), '3'),
                ('peroxide, in litres', ('1500', 'mg_l', '50', 'PROSENT', 'LITER'), '3000')):
            with self.subTest(name=name):
                found, why = self.given(*case)
                self.assertEqual((found.amount, why), (D(amount), ''))
        found, _why = self.given('0.1', 'ml_fish', None, '', 'LITER', days=3, method='injection', fish=50000)
        self.assertEqual((found.amount, found.basis), (D(5), '0.1 mL per fish × 50,000 fish'))     # each fish once

    def test_what_cannot_be_worked_out_says_why(self):
        for case, why in (
                (('0', 'mg_l', '500', 'MILLIGRAM_PER_GRAM', 'KILO'), 'no dose is said'),
                (('0.1', 'mg_l', None, '', 'KILO'), 'the strength of Test is not registered (Reference data › Medicines)'),
                (('0.1', 'mg_l', '10', 'MILLIGRAM_PER_MILLILITER', 'KILO'),
                 'the strength of Test is 10 mg/mL and the amount is in kg'),
                (('0.1', 'mg_l', '500', 'MILLIGRAM_PER_GRAM', 'LITER'), 'the strength of Test is 500 mg/g and the amount is in L'),
                (('0.1', 'ml_fish', None, '', 'KILO'), 'the dose is in mL and the amount in kg'),
                (('0.1', 'mg_l', '500', 'MILLIGRAM_PER_GRAM', 'KILO', 1, 'dip'),
                 'a dose in mg/L is of the water it is given in, and only a bath’s is the unit’s'),
                (('0.1', 'mg_l', '500', 'MILLIGRAM_PER_GRAM', 'KILO', 1, 'bath', None), 'the volume of T-01 is not known'),
                (('1', 'mg_kg_day', '500', 'MILLIGRAM_PER_GRAM', 'KILO', 1, 'in_feed', None, 0),
                 'how much fish T-01 held on 04.05.2026 is not known')):
            with self.subTest(why=why):
                self.assertEqual(self.given(*case), (None, why))


class DoseCase(HealthTestCase):
    """T-01 holds 2,000 fish of 125 g (250 kg) in 100 m³. A premix of 2 mg/g at 0.05 mg/kg for seven days: 43.75 g."""

    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())
        self.premix = self.medicine(name='Test premix', days=0, kind='other', administration='in_feed', strength_value=D(2),
                                    strength_unit='MILLIGRAM_PER_GRAM')
        self.powder = self.medicine(name='Test powder', days=0, kind='other', strength_value=D(500), strength_unit='MILLIGRAM_PER_GRAM')

    def sent(self, medicine, amount, amount_unit='GRAM', dose_value='0.05', dose_unit='mg_kg_day', first=7, last=1, **fields):
        return treatment_data([self.t1], method=medicine.administration, medicine=str(medicine.pk),
                              start_date=self.day(first).isoformat(), end_date=self.day(last).isoformat(), reason='other',
                              notes='Test', dose_value=dose_value, dose_unit=dose_unit,
                              **{**brought_data(self.pharma), 'amount_value': amount, 'amount_unit': amount_unit, **fields})

    def post(self, data, look='classic'):
        return self.client.post(f"{reverse('farm:treatment_record')}?ui={look}", data, follow=True)

    def asks(self, response, text):
        """The dialog came back unsaved with these words (the new look's in its props, where JSON writes × as \\u00d7)."""
        self.assertEqual(response.status_code, 422)
        self.assertIn(text, shown(response))

    def said(self, response):
        self.assertEqual(response.status_code, 200, shown(response)[-3000:])
        return [str(message) for message in response.context['messages']]


class AskedAtTheTreatmentTests(DoseCase):
    def test_a_zero_too_many_is_asked_about_and_gone_past_with_the_box(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.post(self.sent(self.premix, '437.5'), look)
                self.assertFalse(Treatment.objects.exists())
                self.asks(page, '437.5 g of Test premix is 900 % above the 43.8 g its dose gives (0.05 mg/kg biomass per '
                                'day × 250 kg of fish, as stocked on')
                self.asks(page, '× 7 days ÷ 2 mg/g; asked above 50 %)')
        found = page.context['form'].handling
        self.post({**self.sent(self.premix, '437.5'), 'handling_ack': found.fingerprint})
        treatment = Treatment.objects.get()
        entry = AuditLog.objects.get(entity_type='treatment', entity_id=str(treatment.pk), action='create')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('900 % above', str(entry.changes['Warnings acknowledged']))

    def test_it_is_asked_in_the_persons_language_and_logged_in_english(self):
        data, headers = self.sent(self.premix, '437,5', dose_value='0,05'), {'Accept-Language': 'nb'}
        address = reverse('farm:treatment_record')
        asked = self.client.post(address, data, headers=headers)
        self.asks(asked, '437,5 g')
        self.asks(asked, '0,05 mg/kg')
        self.client.post(address, {**data, 'handling_ack': asked.context['form'].handling.fingerprint}, headers=headers)
        entry = AuditLog.objects.get(entity_type='treatment', entity_id=str(Treatment.objects.get().pk), action='create')
        self.assertIn('above the 43.8 g its dose gives (0.05 mg/kg biomass per day × 250 kg of fish, as stocked on',
                      str(entry.changes['Warnings acknowledged']))

    def test_the_answer_is_of_the_amount_that_was_shown(self):
        shown = self.post(self.sent(self.premix, '437.5')).context['form'].handling.fingerprint
        self.post({**self.sent(self.premix, '4375'), 'handling_ack': shown})
        self.assertFalse(Treatment.objects.exists())

    def test_too_little_in_the_feed_is_asked_about_and_an_ordinary_amount_is_not(self):
        self.asks(self.post(self.sent(self.premix, '4.4')), '90 % below the 43.8 g its dose gives')
        for amount in ('43.75', '30', '65'):                               # half as much again, a third less
            with self.subTest(amount=amount):
                page = self.post(self.sent(self.premix, amount))
                self.assertNotIn('its dose gives', ' '.join(self.said(page)))
        self.assertEqual(Treatment.objects.count(), 3)

    def test_a_bath_is_asked_about_above_the_units_water_and_below_it_what_it_is_enough_for_is_said(self):
        bath = {'dose_value': '0.1', 'dose_unit': 'mg_l', 'first': 1}      # 100 m³ at 0.1 mg/L: 10 g, 20 g of the powder
        self.asks(self.post(self.sent(self.powder, '200', **bath)), '900 % above the 20 g its dose gives')
        self.assertFalse(Treatment.objects.exists())
        page = self.post(self.sent(self.powder, '5', **bath))
        self.assertEqual(Treatment.objects.count(), 1)
        self.assertIn('5 g in 100 m³ of water gives 0.025 mg/L; the dose is 0.1 mg/L. At this dose 5 g is enough for 25 m³ of '
                      'water; the units hold 100 m³. That is right when the water was lowered, or the bath was in a tarpaulin or a '
                      'wellboat; otherwise check the amount.', self.said(page))

    def test_a_bath_has_a_smaller_limit_of_its_own_and_its_concentration_is_always_said(self):
        bath = {'dose_value': '0.1', 'dose_unit': 'mg_l', 'first': 1}      # 20 g of the powder in 100 m³
        asked = self.post(self.sent(self.powder, '26', **bath))            # a third too strong: saved without a word before
        self.asks(asked, '30 % above the 20 g its dose gives')
        self.asks(asked, 'asked above 10 %). Check the amount, the dose and their units. 26 g in 100 m³ of water gives 0.13 mg/L; the '
                         'dose is 0.1 mg/L. A bath too strong can kill the fish: if it is not given yet, have the vet confirm it first.')
        self.assertFalse(Treatment.objects.exists())
        page = self.post(self.sent(self.powder, '22', **bath))             # 10 % above is not above 10 %
        self.assertIn('22 g in 100 m³ of water gives 0.11 mg/L; the dose is 0.1 mg/L.', self.said(page))
        PlatformSettings.objects.update(unusual_bath_percent=50)
        page = self.post(self.sent(self.powder, '26', **bath))
        self.assertIn('26 g in 100 m³ of water gives 0.13 mg/L; the dose is 0.1 mg/L.', self.said(page))
        self.assertEqual(Treatment.objects.count(), 2)

    def test_the_concentration_of_a_bath_given_on_several_days_is_each_days(self):
        page = self.post(self.sent(self.powder, '66', dose_value='0.1', dose_unit='mg_l', first=3))      # 20 g a day
        self.assertIn('66 g over 3 days in 100 m³ of water gives 0.11 mg/L each day; the dose is 0.1 mg/L.', self.said(page))

    def test_medicine_in_the_feed_keeps_the_wider_limit(self):
        page = self.post(self.sent(self.premix, '60'))                     # 37 % above 43.75 g of an estimated biomass
        self.assertEqual(Treatment.objects.count(), 1)
        self.assertNotIn('mg/L', ' '.join(self.said(page)))

    def test_what_is_not_compared_is_said_after_the_save(self):
        plain = self.medicine(name='No strength', days=0, kind='other', administration='in_feed')
        for data, why in ((self.sent(self.premix, '43.75', dose_value='', dose_unit=''), 'no dose is said'),
                          (self.sent(plain, '43.75'),
                           'the strength of No strength is not registered (Reference data › Medicines)')):
            with self.subTest(why=why):
                self.assertIn(f'The amount is not checked against the dose: {why}.', self.said(self.post(data)))
        self.assertEqual(Treatment.objects.count(), 2)

    def test_the_farms_own_limit_decides(self):
        PlatformSettings.objects.update(unusual_dose_percent=1000)
        self.post(self.sent(self.premix, '437.5'))
        self.assertEqual(Treatment.objects.count(), 1)

    def test_the_setting_says_to_confirm_it_with_the_vet(self):
        from core.forms import PlatformSettingsForm
        field = PlatformSettingsForm().fields['unusual_dose_percent']
        self.assertEqual((field.widget.attrs['min'], field.widget.attrs['max']), (10, 1000))
        bath = PlatformSettingsForm().fields['unusual_bath_percent']
        self.assertEqual((bath.widget.attrs['min'], bath.widget.attrs['max'], bath.initial or PlatformSettings().unusual_bath_percent),
                         (2, 100, 10))
        self.assertIn('Confirm the limit with your vet.', str(field.help_text))


class AskedWithThePaperworkTests(DoseCase):
    def gone_past(self, amount, **fields):
        """A treatment whose amount used was not said, saved past that question as the person does."""
        data = self.sent(self.premix, amount, amount_unit='', **fields)
        asked = self.post(data)
        self.post({**data, 'handling_ack': asked.context['form'].handling.fingerprint})
        return Treatment.objects.get()

    def test_an_amount_filled_in_later_is_asked_about_and_logged_as_critical_when_gone_past(self):
        treatment = self.gone_past(dose_value='0.05', amount='')
        address = reverse('farm:treatment_paperwork', args=[treatment.pk])
        data = {'amount_value': '437.5', 'amount_unit': 'GRAM'}
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.post(f'{address}?ui={look}', data)
                self.asks(page, '437.5 g of Test premix is 900 % above the 43.8 g its dose gives')
                self.asks(page, 'dose_ack')
        treatment.refresh_from_db()
        self.assertIsNone(treatment.amount_value)
        self.client.post(address, {**data, 'dose_ack': 'on'})
        treatment.refresh_from_db()
        self.assertEqual(treatment.amount_value, D('437.5'))
        entry = AuditLog.objects.filter(entity_type='treatment', entity_id=str(treatment.pk), action='update').get()
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('900 % above', str(entry.changes['Warnings acknowledged']))

    def test_the_box_is_not_there_until_it_is_asked(self):
        treatment = self.gone_past(dose_value='0.05', amount='')
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:treatment_paperwork', args=[treatment.pk]), {'ui': look})
            self.assertIsNone(re.search('dose_ack', page.content.decode()), look)
