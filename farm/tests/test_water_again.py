"""A water sample entered again in place of another, corrected (`services.record`'s `replaces`; the owner's suggestions, C5), as a stock
operation, a feeding and a treatment are. Voided and recorded again it asked twice about a withdrawal, and between the two the page
showed the value before it as the latest."""
from datetime import datetime, time, timedelta
from decimal import Decimal as D
from html import unescape

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from farm import withdrawal_gate
from farm.models import WaterMeasurement
from farm.models.site import zone_of
from farm.water import again, services

from .helpers import point_of, role
from .test_health import HealthTestCase
from .test_water import WaterTestCase


class AgainCase(WaterTestCase):
    def url(self, sample, look='classic'):
        return f"{reverse('farm:water_record')}?replaces={sample.pk}&ui={look}"

    def offered(self, sample):
        """What the dialog offers, as its form would post it back."""
        form = self.client.get(self.url(sample)).context['form']
        data = {bound.name: bound.value() for bound in form if bound.name not in ('withdrawal_ack', 'unusual_ack')}
        return {name: value.isoformat() if isinstance(value, datetime) else str(value)
                for name, value in data.items() if value is not None}

    def send(self, sample, look='classic', **changed):
        return self.client.post(self.url(sample, look), {**self.offered(sample), **changed})


class CorrectedTests(AgainCase):
    def test_the_void_and_the_new_one_are_one_save_and_the_old_stays_as_it_was(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                wrong = self.sample(oxygen_mg_l='9.1', temperature_c='10', notes='Foggy', source='lab')
                response = self.send(wrong, look, temperature_c='8.0', void_reason='Read the wrong line')
                self.assertEqual(response.status_code, 302)
                new = WaterMeasurement.objects.get(replaces=wrong.pk)
                old = WaterMeasurement.all_objects.get(pk=wrong.pk)
                self.assertEqual((new.temperature_c, new.oxygen_mg_l, new.notes, new.source, new.point, new.measured_at),
                                 (D('8.0'), D('9.10'), 'Foggy', 'lab', wrong.point, wrong.measured_at))
                self.assertEqual((old.is_deleted, old.void_reason, old.deleted_by, old.temperature_c),
                                 (True, 'Read the wrong line', self.user, D('10.0')))
                self.assertEqual(self.unit_water().get('temperature_c').value, D('8.0'))
                rows = AuditLog.objects.filter(entity_type='water sample')
                self.assertEqual(rows.get(action='void', entity_id=str(old.pk)).changes['Reason for voiding'],
                                 [None, 'Read the wrong line'])
                self.assertIn('T-01 › Middle', rows.get(action='create', entity_id=str(new.pk)).changes['Entered again in place of'][1])

    def test_what_was_measured_is_offered_not_what_was_worked_out_from_it(self):
        self.sample(self.t1, hours=2, temperature_c='12', salinity_ppt='33')
        wrong = services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual',
                                values={'ph': D('8.00'), 'temperature_c': D('10'), 'salinity_ppt': D('34'), 'phosphate_p_mg_l': D('0.30')},
                                ph_scale='total', phosphate_unit='po4')
        self.assertNotEqual((wrong.ph, wrong.phosphate_p_mg_l), (D('8.00'), D('0.30')))
        data = self.offered(wrong)
        self.assertEqual((data['ph'], data['ph_scale'], data['phosphate_p_mg_l'], data['phosphate_unit']),
                         ('8.00', 'total', '0.30', 'po4'))
        self.assertEqual(self.send(wrong, temperature_c='14', void_reason='The thermometer').status_code, 302)
        new = WaterMeasurement.objects.get(replaces=wrong.pk)
        self.assertEqual((new.ph_as_measured, new.ph_scale, new.phosphate_as_measured, new.phosphate_p_mg_l),
                         (D('8.00'), 'total', D('0.30'), wrong.phosphate_p_mg_l))
        self.assertNotEqual(new.ph, wrong.ph)                               # put on the NBS scale at its own temperature again

    def test_nothing_of_the_new_one_is_worked_out_from_the_old(self):
        self.sample(self.t1, hours=5, temperature_c='8', salinity_ppt='0')
        wrong = self.sample(self.t1, hours=3, temperature_c='28', salinity_ppt='0')
        form = self.client.get(self.url(wrong)).context['form']
        self.assertIn('never the corrected sample’s own', form.fields['temperature_c'].help_text)
        self.assertEqual(self.send(wrong, temperature_c='', salinity_ppt='', oxygen_mg_l='9', void_reason='No thermometer').status_code, 302)
        self.assertEqual(WaterMeasurement.objects.get(replaces=wrong.pk).oxygen_basis_temperature_c, D('8.0'))      # not its 28.0
        again_ = self.sample(self.t1, hours=2, temperature_c='28')
        self.assertEqual(self.send(again_, temperature_c='9', void_reason='28 for 8').status_code, 302)     # near the 8.0 before it: not asked

    def test_a_time_left_as_it_was_keeps_its_seconds_and_a_changed_one_is_judged(self):
        moment = self.ago(hours=1).replace(second=42)
        wrong = services.record(self.user, point=self.mid1, measured_at=moment, source='manual', values={'ph': D(7)})
        self.assertEqual(self.send(wrong, ph='7.2', void_reason='Typed wrong').status_code, 302)
        new = WaterMeasurement.objects.get(replaces=wrong.pk)
        self.assertEqual(new.measured_at, moment)
        ahead = (timezone.localtime(self.now) + timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M')
        self.assertEqual(self.send(new, measured_at=ahead, void_reason='The day').status_code, 422)
        self.assertFalse(WaterMeasurement.all_objects.get(pk=new.pk).is_deleted)                # refused: nothing is voided

    def test_the_point_may_be_what_was_wrong(self):
        wrong = self.sample(self.t1, ph='7.4')
        self.assertEqual(self.send(wrong, point=str(self.mid2.pk), void_reason='It was T-02').status_code, 302)
        self.assertEqual(WaterMeasurement.objects.get().point, self.mid2)

    def test_it_says_what_was_wrong_and_needs_the_right_to_void(self):
        wrong = self.sample(ph='7.4')
        refused = self.send(wrong, void_reason='')
        self.assertEqual(refused.status_code, 422)
        self.assertIn('void_reason', refused.context['form'].errors)
        self.user.groups.get().permissions.remove(*self.user.groups.get().permissions.filter(codename='delete_watermeasurement'))
        someone = type(self.user).objects.get(pk=self.user.pk)
        with self.assertRaises(PermissionDenied):
            services.record(someone, point=self.mid1, measured_at=self.now, source='manual', values={'ph': D(7)}, replaces=wrong.pk,
                            void_reason='Mine')
        self.assertIsNone(self.client.get(self.url(wrong)).context['replaced'])
        self.assertEqual(WaterMeasurement.objects.get(), wrong)

    def test_one_sample_is_entered_again_once_and_a_form_sent_twice_is_one_record(self):
        wrong = self.sample(ph='7.4')
        data = {**self.offered(wrong), 'ph': '7.1', 'void_reason': 'Typed wrong'}
        for _sent in range(2):
            self.client.post(self.url(wrong), data)
        self.assertEqual(WaterMeasurement.objects.get().ph, D('7.10'))
        with self.assertRaises(ValidationError) as refused:
            services.record(self.user, point=self.mid1, measured_at=self.now, source='manual', values={'ph': D(7)}, replaces=wrong.pk)
        self.assertEqual(refused.exception.messages, ['A sample is entered again in place of one recorded here, once.'])

    def test_a_voided_one_is_entered_again_from_the_history_and_the_void_dialog_offers_to_correct(self):
        wrong = self.sample(ph='7.4')
        void = reverse('farm:water_void', args=[wrong.pk])
        self.assertContains(self.client.get(void), 'To correct a sample, use Correct')
        self.assertIn('Correct the water sample', unescape(self.client.get(self.url(wrong)).content.decode()))
        services.void(self.user, wrong, 'Typed wrong')
        history = f"{reverse('farm:water')}?unit={self.t1.pk}"
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(f'{history}&ui={look}'), 'Enter again')
        self.assertIn('that was voided (Typed wrong)', unescape(self.client.get(self.url(wrong)).content.decode()))
        self.assertEqual(self.send(wrong, ph='7.1').status_code, 302)                       # voided already: no reason is asked
        self.assertEqual(again.entered_again([wrong.pk]), {wrong.pk})
        self.assertNotContains(self.client.get(history), 'Enter again')

    def test_the_database_holds_the_link(self):
        wrong = self.sample(ph='7.4')
        with self.assertRaises(DatabaseError), transaction.atomic(), withdrawal_gate.opened('test: a link written by hand'):
            WaterMeasurement.objects.filter(pk=wrong.pk).update(replaces=wrong.pk)


class WithdrawalTests(HealthTestCase):
    """Fish held by 20 degree-days, counted from this unit's one sample: the void and the new sample are one change to the guard."""

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Water keeper', 'view_watermeasurement', 'add_watermeasurement', 'delete_watermeasurement'))
        self.user = get_user_model().objects.get(pk=self.user.pk)                       # asked anew what it may do
        self.treat(self.medicine(degree_days=20), 6, 6)        # a day without a sample counts 0 °C
        noon = datetime.combine(self.day(3), time(12), tzinfo=zone_of(self.bergen))
        self.wrong = self.going_on(services.record, self.user, point=point_of(self.t1), measured_at=noon, source='manual',
                                     values={'temperature_c': D('5'), 'ph': D('7.4')})
        self.assertTrue(self.held())

    def correct(self, ack=None, **values):
        return services.record(self.user, point=point_of(self.t1), measured_at=self.wrong.measured_at, source='manual',
                               values={'temperature_c': D('5'), 'ph': D('7.4'), **values}, replaces=self.wrong.pk,
                               void_reason='Typed wrong', withdrawal_ack=ack)

    def test_a_correction_that_moves_no_withdrawal_asks_nothing(self):
        held = [(each.until, each.last_day) for each in self.held()]
        self.correct(ph=D('7.1'))
        self.assertEqual([(each.until, each.last_day) for each in self.held()], held)

    def test_one_that_frees_fish_is_asked_about_and_until_then_nothing_is_written(self):
        asked = self.refused(self.correct, temperature_c=D('25'))
        self.assertIn('withdrawal_ack', asked)
        self.assertEqual(WaterMeasurement.objects.get(), self.wrong)
        self.going_on(services.record, self.user, point=point_of(self.t1), measured_at=self.wrong.measured_at, source='manual',
                      values={'temperature_c': D('25')}, replaces=self.wrong.pk, void_reason='Typed wrong')
        self.assertEqual((WaterMeasurement.objects.get().temperature_c, [str(each.until) for each in self.held()]), (D('25.0'), []))
