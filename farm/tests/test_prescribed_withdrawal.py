"""The withdrawal of a course is the longer of the product's and the prescription's (the vet's finding 1 of 2.1.2027: florfenicol
given at twice the dose and four days longer than its product text, with 500 degree-days on the prescription, was held for the
product's 150 and nothing was said).

A course given otherwise than the product text says (a larger dose, another length) has its withdrawal lengthened by the
regulation's factor: (EU) 2019/6 art. 115 no. 1 d and no. 2, as Mattilsynet's "Tilbakeholdelsestider (artikkel 115)" words it for
fish. What cannot be compared is said."""
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import translation

from core import logwords
from core.models import AuditLog, PlatformSettings
from core.testing import platform_settings_data

from .. import withdrawal_gate
from ..handling import check
from ..health import read as health_read, repeated, services, withdrawal
from ..models import MedicineWithdrawal, Treatment, WithdrawalAcknowledgement
from ..models.health import PAPERWORK_FIELDS
from .helpers import brought, brought_data, correction_window, role, rows_data
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_health import HealthTestCase


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


class PrescribedTestCase(HealthTestCase):
    """T-01's batch (stocked 10 days ago) in water of 10 °C; a medicated-feed medicine whose product text says 150 degree-days at
    up to 10 mg/kg for 10 days."""

    def setUp(self):
        super().setUp()
        for days_ago in range(1, 10):
            self.temperature(self.t1, days_ago, '10')
        self.florfenicol = self.medicine('Florfenikol vet.', administration='in_feed', kind='antibacterial',
                                         active_substance='florfenicol')
        self.row = self.label(self.florfenicol, degree_days=150, dose_value=10, dose_unit='mg_kg_day', length_min=10,
                              length_max=10)

    def label(self, medicine, **values):
        with withdrawal_gate.opened('test fixture: a withdrawal row straight in the database'):
            return MedicineWithdrawal.objects.create(medicine=medicine, **{'basis': 'label', **values})

    def course(self, medicine=None, first=9, last=0, **fields):
        """The course recorded, past what its dialog asks (`asked`): a dose or a length other than the text's is a question."""
        medicine = medicine or self.florfenicol
        fields = {'dose_value': Decimal(10), 'dose_unit': 'mg_kg_day', 'reason': 'bacterial', **fields}
        ack = self.asked(medicine=medicine, day=self.day(first), last_day=self.day(last), **fields).fingerprint
        return self.going_on(self.treat, medicine, first, last, handling_ack=ack or None, **fields)

    def asked(self, **fields):
        """The treatment dialog's question of such a course."""
        values = {**brought(), 'dose_value': Decimal(10), 'dose_unit': 'mg_kg_day', 'day': self.day(9), 'last_day': self.today,
                  'medicine': self.florfenicol, 'units': [self.t1], 'reason': 'bacterial', **fields}
        medicine = values['medicine']
        with mock.patch.object(repeated, 'asked', return_value=[]):                # as `treat`: a question of its own
            return services.handling(
                values['units'], values['day'], medicine.administration, medicine, values['reason'], values['medicine_source'],
                values['outside_supplier'], last_day=values['last_day'], amount=values['amount_value'],
                **{name: values[name] for name in ('prescribed_by', 'prescription_ref', 'dose_value', 'dose_unit', 'amount_unit')},
                bath_minutes=values.get('bath_minutes'), prescribed_degree_days=values['withdrawal_degree_days'],
                prescribed_days=values.get('withdrawal_days'))

    def rule(self, unit=None):
        [held] = self.held(unit)
        return held.rule

    def told(self):
        [held] = self.held()
        return withdrawal.describe(held)


class DialogTests(HealthTestCase):
    def test_the_prescriptions_500_degree_days_hold_the_fish(self):
        # (red before 2.1.2027: the dialog had no such field, and the fish were held for 150)
        self.client.force_login(self.user)
        for days_ago in range(1, 10):
            self.temperature(self.t1, days_ago, '10')
        medicine = self.medicine('Florfenikol vet.', degree_days=150, administration='in_feed', kind='antibacterial',
                                 active_substance='florfenicol')
        response = self.client.post(reverse('farm:treatment_record'), {
            'token': '5b0c2f0c-6d3f-4b1a-9a51-3b1d6f0f7c11', 'units': [str(self.t1.pk)], 'method': 'in_feed',
            'medicine': str(medicine.pk), 'reason': 'bacterial', 'start_date': self.day(3).isoformat(),
            'end_date': self.day(1).isoformat(), 'dose_value': '20', 'dose_unit': 'mg_kg_day', **brought_data(),
            'withdrawal_degree_days': '500'})
        self.assertIn(response.status_code, (200, 302), response.content[:2000])
        [held] = self.held()
        self.assertEqual(held.rule.degree_days, 500)
        self.assertEqual(held.until, self.day(-50))             # 50 days of 10 °C from today on
        self.assertIn('withdrawal 500 degree-days on the prescription', withdrawal.describe(held))
        self.assertIn('The product’s is 150 degree-days.', withdrawal.describe(held))


class FactorTests(PrescribedTestCase):
    def test_the_dose_and_the_length_of_the_product_text_count_as_it_states(self):
        self.course()
        rule = self.rule()
        self.assertEqual((rule.degree_days, rule.off, rule.unknown), (150, (), ()))
        self.assertNotIn('1.5', self.told())
        self.assertNotIn('could not be compared', self.told())

    def test_a_larger_dose_lengthens_it(self):
        self.course(dose_value=Decimal(20))
        self.assertEqual(self.rule().degree_days, 225)
        text = self.told()
        self.assertIn('withdrawal 150 degree-days × 1.5 = 225 degree-days.', text)
        self.assertIn('The dose was 20 mg/kg biomass per day, and the product text says at most 10.', text)
        self.assertIn('(EU) 2019/6, art. 115', text)
        [held] = self.held()
        self.assertEqual(held.until, self.day(-24))             # 225 at 10 °C from tomorrow: 23 days, free on the 24th

    def test_a_course_of_another_length_lengthens_it_shorter_or_longer(self):
        # "annen behandlingslengde": another length, not only a longer one
        for first, days in ((0, 1), (5, 6)):
            with self.subTest(days=days), transaction.atomic():
                self.course(first=first)
                self.assertEqual((self.rule().degree_days, self.rule().off), (225, ('length',)))
                self.assertIn(f'It was given for {days} day', self.told())
                self.assertIn('and the product text says 10 days.', self.told())
                transaction.set_rollback(True)

    def test_a_shorter_course_is_not_judged_when_the_product_text_gives_only_the_longest(self):
        with withdrawal_gate.opened('test fixture'):
            MedicineWithdrawal.objects.filter(pk=self.row.pk).update(length_min=None)
        self.course(first=5)
        self.assertEqual(self.rule().off, ())

    def test_a_smaller_dose_is_not_a_larger_one(self):
        self.course(dose_value=Decimal(5))
        self.assertEqual(self.rule().degree_days, 150)

    def test_days_are_rounded_up_and_the_safety_margin_comes_on_top(self):
        # art. 115 no. 2: a fraction of days is rounded up to the nearest day
        medicine = self.medicine('Sju døgn', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(medicine, days=7, safety_margin_pct=20, dose_value=10, dose_unit='mg_kg_day', length_max=14)
        self.course(medicine, dose_value=Decimal(11))
        self.assertEqual((self.rule().days, self.rule().degree_days), (14, None))         # 7 × 1.5 = 10.5 → 11; + 20 % = 13.2 → 14
        self.assertIn('7 days × 1.5 + 20 % safety margin = 14 days', self.told())

    def test_a_withdrawal_of_zero_used_otherwise_holds_25_degree_days(self):
        medicine = self.medicine('Null døgn', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(medicine, days=0, dose_value=10, dose_unit='mg_kg_day', length_max=10)
        self.course(medicine, dose_value=Decimal(20))
        self.assertEqual((self.rule().degree_days, self.rule().days), (25, 0))
        self.assertIn('at least 25 degree-days', self.told())

    def test_a_bath_is_compared_by_its_minutes(self):
        bath = self.medicine('Salmosan vet.')
        self.label(bath, degree_days=10, dose_value='0.2', dose_unit='mg_l', length_min=30, length_max=60)
        dose = {'dose_value': Decimal('0.2'), 'dose_unit': 'mg_l', 'reason': 'sea_lice'}
        for minutes, off in ((45, ()), (90, ('length',))):
            with self.subTest(minutes=minutes), transaction.atomic():
                self.course(bath, first=0, bath_minutes=minutes, **dose)
                self.assertEqual(self.rule().off, off)
                if off:
                    self.assertIn('It was given for 90 minutes, and the product text says 30 to 60 minutes.', self.told())
                transaction.set_rollback(True)

    def test_a_row_the_vet_has_set_has_no_product_text_to_compare_with(self):
        medicine = self.medicine('Uten preparatomtale', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(medicine, degree_days=100, basis='vet')
        self.course(medicine, dose_value=Decimal(99))
        self.assertEqual((self.rule().degree_days, self.rule().off, self.rule().unknown), (500, (), ()))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.label(self.medicine('Annen', administration='in_feed', kind='antibacterial', active_substance='x'), degree_days=100,
                       basis='vet', dose_value=10, dose_unit='mg_kg_day')


class NotComparedTests(PrescribedTestCase):
    def test_what_is_not_known_is_said_with_its_reason(self):
        plain = self.medicine('Uten doser', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(plain, degree_days=150)
        for medicine, fields, why in (
                (plain, {}, 'the product text’s dose and length are not recorded for Uten doser'),
                (None, {'dose_value': None, 'dose_unit': ''}, 'the dose given is not recorded'),
                (None, {'dose_value': Decimal(2), 'dose_unit': 'mg_l'}, 'the two doses are in different units')):
            with self.subTest(why=why), transaction.atomic():
                self.course(medicine, **fields)
                self.assertEqual(self.rule().degree_days, 150)
                self.assertTrue(self.rule().unknown)
                self.assertIn('could not be compared with the product text', self.told())
                self.assertIn(why, self.told())
                transaction.set_rollback(True)

    def test_a_bath_without_its_minutes(self):
        bath = self.medicine('Salmosan vet.')
        self.label(bath, degree_days=10, dose_value='0.2', dose_unit='mg_l', length_max=60)
        self.course(bath, first=0, dose_value=Decimal('0.2'), dose_unit='mg_l', reason='sea_lice')
        self.assertIn('the bath time is not recorded', self.told())

    def test_nothing_is_said_when_the_prescription_covers_what_the_comparison_could_add(self):
        plain = self.medicine('Uten doser', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(plain, degree_days=150)
        self.course(plain, withdrawal_degree_days=Decimal(225))
        self.assertEqual(self.rule().degree_days, 225)
        self.assertNotIn('could not be compared', self.told())


class LongerCountsTests(PrescribedTestCase):
    def test_a_shorter_one_on_the_prescription_never_shortens_it(self):
        self.course(withdrawal_degree_days=Decimal(100), withdrawal_days=3)
        rule = self.rule()
        self.assertEqual((rule.degree_days, rule.days), (150, 3))
        self.assertIn('withdrawal 150 degree-days or 3 days on the prescription, whichever ends later.', self.told())
        self.assertIn('The prescription says 100 degree-days: the longer counts.', self.told())

    def test_none_on_the_prescription_is_no_second_end_of_it(self):
        for name in ('withdrawal_degree_days', 'withdrawal_days'):
            with self.subTest(name), transaction.atomic():
                self.course(**{'withdrawal_degree_days': None, name: 0})
                self.assertEqual((self.rule().degree_days, self.rule().days), (150, None))
                self.assertIn('withdrawal 150 degree-days. The prescription says 0', self.told())
                transaction.set_rollback(True)

    def test_the_prescriptions_days_end_later_than_the_products_degree_days(self):
        self.course(withdrawal_days=40)
        [held] = self.held()
        self.assertEqual(held.until, self.day(-41))

    def test_a_medicine_without_a_row_is_held_as_the_vet_wrote_and_for_at_least_500(self):
        # restkontrollforskriften § 9b: no other Norwegian withdrawal, at least 500 degree-days
        bare = self.medicine('Uten rad', administration='in_feed', kind='antibacterial', active_substance='x')
        for values, degree_days, days, said in (
                ({'withdrawal_degree_days': Decimal(600)}, 600, None, '600 degree-days on the prescription'),
                ({'withdrawal_degree_days': Decimal(100)}, 500, None,
                 '100 degree-days on the prescription (set by the vet: at least 500 degree-days)'),
                ({'withdrawal_degree_days': None, 'withdrawal_days': 30}, 500, 30,
                 '30 days on the prescription (set by the vet: at least 500 degree-days)')):
            with self.subTest(values=values), transaction.atomic():
                self.course(bare, **values)
                self.assertEqual((self.rule().degree_days, self.rule().days), (degree_days, days))
                self.assertIn(said, self.told())
                transaction.set_rollback(True)

    def test_such_a_course_is_not_unresolved_and_its_end_is_not_given_up(self):
        bare = self.medicine('Uten rad', administration='in_feed', kind='antibacterial', active_substance='x')
        with correction_window(3650):
            old = self.stock(self.t2, count=1000, days_ago=400)
            course = self.course(bare, 390, 380, units=[self.t2], withdrawal_days=10)
        self.assertEqual(withdrawal.unresolved(), [])
        [held] = self.held(self.t2)                                  # 500 degree-days nobody can count hold on
        self.assertEqual((held.treatment, held.batch_id, held.until), (course, old.pk, None))

    def test_days_alone_on_a_prescription_do_not_let_a_course_go_by_its_age(self):
        # a days-only product row, and degree-days on the prescription: not left out by its age (`Reader._over`)
        medicine = self.medicine('Sju døgn', days=7, administration='in_feed', kind='antibacterial', active_substance='x')
        with correction_window(3650):
            self.stock(self.t2, count=1000, days_ago=400)
            self.course(medicine, 200, 200, units=[self.t2], withdrawal_degree_days=Decimal(2000))
        for days_ago in range(1, 200):
            self.temperature(self.t2, days_ago, '5')
        [held] = self.held(self.t2)
        self.assertGreater(held.until, self.today)

    def test_the_harvest_for_food_is_refused_by_the_prescriptions_end(self):
        self.course(first=9, last=5, withdrawal_degree_days=Decimal(500))
        found = check.assess('harvest', self.t1, self.today, self.batch)
        [warning] = [each for each in found.warnings if each.warning == 'withdrawal']
        self.assertEqual(warning.block.until, self.day(-46))
        self.assertIn('500 degree-days on the prescription', warning.message())


class AskedTests(PrescribedTestCase, HarvestInsideTestCase):
    def test_a_prescription_without_its_withdrawal_is_asked_about_and_marked(self):
        said = {'withdrawal_degree_days': None}
        [question] = [each for each in self.asked(**said).paperwork]
        self.assertEqual(question.field, 'withdrawal_degree_days')
        self.assertIn('the withdrawal on the prescription is not said', question.message())
        course = self.course(**said)
        self.assertEqual(health_read.missing_paperwork(course), ['withdrawal_degree_days'])
        entry = AuditLog.objects.filter(entity_id=str(course.pk)).latest('created_at')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertEqual(health_read.missing_paperwork(self.withdrawn(course)), [])

    def withdrawn(self, course):
        course = self.going_on(services.complete_paperwork, self.user, course, withdrawal_degree_days=Decimal(500))
        self.assertEqual(self.rule().degree_days, 500)
        return course

    def test_a_medicine_not_on_prescription_is_not_asked_about_it(self):
        self.florfenicol.prescription_only = False
        self.florfenicol.save()
        self.assertEqual(self.asked(withdrawal_degree_days=None).paperwork, [])

    def test_a_dose_above_the_product_text_is_asked_about_as_it_is_entered(self):
        found = self.asked(dose_value=Decimal(20))
        [question] = found.reported
        self.assertIn('20 mg/kg biomass per day', question.message())
        self.assertIn('225 degree-days', question.message())
        self.assertEqual(self.asked().reported, [])

    def test_the_dialog_says_what_it_could_not_compare(self):
        with withdrawal_gate.opened('test fixture'):
            MedicineWithdrawal.objects.filter(pk=self.row.pk).update(dose_value=None, dose_unit='')
        self.assertIn('could not be compared with the product text', ' '.join(self.asked().notes))

    def test_completing_it_asks_when_it_brings_a_recorded_harvest_inside(self):
        plain = self.medicine('En dag', administration='in_feed', kind='antibacterial', active_substance='x')
        self.label(plain, days=1, dose_value=10, dose_unit='mg_kg_day', length_max=10)
        course = self.course(plain, 9, 9, withdrawal_degree_days=None)
        self.harvest(2)                                              # free since 7 days ago, harvested for food 2 days ago
        with self.assertRaises(withdrawal.WithdrawalChanged) as refused:
            services.complete_paperwork(self.user, course, withdrawal_degree_days=Decimal(500))
        self.assertEqual(len(refused.exception.change.harvested), 1)
        services.complete_paperwork(self.user, course, withdrawal_degree_days=Decimal(500),
                                    withdrawal_ack=refused.exception.change.fingerprint)
        self.assertEqual(WithdrawalAcknowledgement.objects.filter(warning='harvested').count(), 1)
        self.assertEqual(len(withdrawal.harvests_inside()), 1)


class SettingTests(PrescribedTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Platform owner', 'view_platformsettings', 'change_platformsettings'))
        self.client.force_login(self.user)

    def test_the_factor_and_the_least_are_the_platforms_and_go_through_the_guard(self):
        row = PlatformSettings.get()
        self.assertEqual((row.off_text_withdrawal_factor, row.off_text_withdrawal_degree_days), (Decimal('1.5'), 25))
        self.course(dose_value=Decimal(20))
        row.off_text_withdrawal_factor = Decimal(2)
        with self.assertRaises(withdrawal_gate.UnguardedWithdrawalWrite):
            row.save()
        with withdrawal_gate.opened('test fixture'):
            row.save()
        self.assertEqual(self.rule().degree_days, 300)

    def test_never_below_the_regulations(self):
        for values in ({'off_text_withdrawal_factor': Decimal('1.4')}, {'off_text_withdrawal_degree_days': 24}):
            with self.subTest(values), self.assertRaises(IntegrityError), transaction.atomic(), \
                    withdrawal_gate.opened('test fixture'):
                PlatformSettings.objects.update(**values)

    def test_lowering_it_asks_before_it_frees_fish(self):
        with withdrawal_gate.opened('test fixture'):
            PlatformSettings.objects.update(off_text_withdrawal_factor=Decimal(3))
            MedicineWithdrawal.objects.filter(pk=self.row.pk).update(degree_days=40)
        self.course(first=9, last=9, dose_value=Decimal(20), withdrawal_degree_days=Decimal(0))      # 80 of 120 degree-days
        self.assertEqual(self.rule().degree_days, 120)
        url = reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk])
        response = self.client.post(url, platform_settings_data(off_text_withdrawal_factor='1.5'))
        self.assertContains(response, 'withdrawal_ack', status_code=response.status_code)
        self.assertEqual(PlatformSettings.get().off_text_withdrawal_factor, 3)                       # nothing saved, asked


class RowTests(PrescribedTestCase):
    def test_a_medicines_list_takes_the_dose_and_the_length_and_logs_them(self):
        self.user.groups.add(role('Medicine editor', 'view_medicine', 'change_medicine'))
        self.client.force_login(self.user)
        medicine = self.medicine('Ny', administration='in_feed', kind='antibacterial', active_substance='x')
        response = self.client.post(reverse('farm:medicine_withdrawals', args=[medicine.pk]), rows_data('withdrawals', [
            {'species': '', 'degree_days': '150', 'basis': 'label', 'dose_value': '10', 'dose_unit': 'mg_kg_day', 'length_min': '7',
             'length_max': '10', 'safety_margin_pct': '', 'note': ''}], record=medicine))
        self.assertEqual(response.status_code, 302, response.context and response.context['withdrawals'].errors)
        row = medicine.withdrawals.get()
        self.assertEqual((row.dose_value, row.dose_unit, row.length_min, row.length_max), (10, 'mg_kg_day', 7, 10))
        entry = AuditLog.objects.filter(entity_id=str(medicine.pk)).latest('created_at')
        self.assertIn('at most 10 mg/kg biomass per day for 7 to 10 days', str(entry.changes))

    def test_the_logs_line_is_read_in_the_readers_language(self):
        line = ('Every species: 150 degree-days, from the product text, given at most 0.2 mg/L for 30 to 60 minutes (SPC); Salmon: 7 days, '
                'given for at most 10 days; Trout: 4 days, given at most 10 mg/kg biomass per day')
        self.assertEqual(logwords.value('medicine', 'Withdrawal', line), line)
        with translation.override('nb'):
            said = logwords.value('medicine', 'Withdrawal', line)
        for words in ('150 døgngrader, fra preparatomtalen', '0,2 mg/L', 'Salmon: 7 dager', '10 mg/kg biomasse per dag'):
            self.assertIn(words, said)

    def test_what_contradicts_itself_is_refused(self):
        for values in ({'dose_value': 10}, {'length_min': 10, 'length_max': 7}, {'dose_value': 0, 'dose_unit': 'mg_l'}):
            with self.subTest(values), self.assertRaises(IntegrityError), transaction.atomic():
                self.label(self.medicine(str(values), administration='in_feed', kind='antibacterial', active_substance='x'),
                           degree_days=1, **values)


class DatabaseTests(PrescribedTestCase):
    def test_a_treatment_without_a_medicine_has_no_withdrawal_on_a_prescription(self):
        course = self.going_on(self.treat, None, 0, 0)
        with self.assertRaises(IntegrityError), transaction.atomic(), withdrawal_gate.opened('test fixture'):
            Treatment.objects.filter(pk=course.pk).update(withdrawal_days=3)
        self.assertEqual({'withdrawal_degree_days', 'withdrawal_days'} - set(PAPERWORK_FIELDS), set())
