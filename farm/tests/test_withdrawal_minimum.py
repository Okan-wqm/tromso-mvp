"""LAW-4 (the law audit of 27.12.2026): a medicine without a Norwegian withdrawal for the fish holds them for at least 500
degree-days (restkontrollforskriften § 9b), the platform owner's "Minimum withdrawal without one in the product text".

It counts where no product text gives the end: a withdrawal of unknown end (no row for the species, medicated feed with
no treatment, not known what the fish were given before they came), which let go after 180 days however cold the water
was (180 days of 2 °C are 360 degree-days), and a row the vet has set, which could state 0 or 50. It only ever makes an
end later: the days of rule 8 stay, and a row from the product text, or one that does not say, counts as it states."""
import random
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog, PlatformSettings
from core.testing import platform_settings_data, rewriting

from .. import withdrawal_gate
from ..feeding import services as feeding_services
from ..handling import check
from ..health import withdrawal
from ..models import Feed, MedicineWithdrawal, WaterMeasurement, WithdrawalAcknowledgement
from ..stock import services as stock_services
from .helpers import correction_window, going_on, may_record, minimum_withdrawal, point_of, role, rows_data
from .test_health import HealthTestCase
from .test_stock import make_unit


class MinimumTestCase(HealthTestCase):
    """T-02: batch O, stocked 400 days ago; its water is measured every day (`water`)."""

    def setUp(self):
        super().setUp()
        with correction_window(3650):
            self.o = self.stock(self.t2, count=3000, days_ago=400)

    def water(self, value, first=399, last=1, unit=None):
        for days_ago in range(last, first + 1):
            self.temperature(unit or self.t2, days_ago, value)

    def course(self, days_ago, medicine=None):
        with correction_window(3650):
            return self.going_on(self.treat, medicine or self.medicine(name='No row'), days_ago, days_ago, units=[self.t2])

    def vet_row(self, medicine, **values):
        with withdrawal_gate.opened('test fixture: a withdrawal row straight in the database'):
            return MedicineWithdrawal.objects.create(medicine=medicine, basis='vet', **values)

    def told(self):
        [held] = self.held(self.t2)
        return withdrawal.describe(held)


class UnknownEndTests(MinimumTestCase):
    def test_in_cold_water_it_holds_on_past_the_days_until_the_degree_days_are_there(self):
        self.water('2')
        self.course(200)                                       # 199 days of 2 °C: 398 of 500, the 180 days are over
        [held] = self.held(self.t2)
        self.assertEqual((held.until, held.gives_up), (None, self.day(-51)))     # today and 50 more days at 2 °C
        [warning] = [each for each in check.assess('harvest', self.t2, self.today, self.o).warnings
                     if each.warning == 'withdrawal']
        self.assertIsNone(warning.block.until)
        self.assertEqual(withdrawal.unresolved(), [])
        text = self.told()
        self.assertIn('Until it is entered the fish are held for 180 days and for at least 500 degree-days, which they reach '
                      f'about {self.day(-51):%d.%m.%Y}.', text)
        self.assertIn('Days counted: 199 days from water samples', text)

    def test_the_coldest_unit_the_fish_are_in_counts_so_that_unit_is_not_deleted_meanwhile(self):
        # 300 of the batch were moved to T-03 before the course: never treated, held by nothing, and its water counts for
        # the same batch (rule 3), as in every withdrawal in degree-days
        t3 = make_unit('T-03', self.hall)
        with correction_window(3650):
            stock_services.record_transfer(self.user, source=self.t2, batch=self.o, day=self.day(300), legs=[(t3, 300)],
                                           reason='density')
        self.water('10')
        self.water('10', unit=t3)
        self.course(200)                                       # 199 days of 10 °C and the 180 days: both are over
        self.assertEqual((self.held(self.t2), t3.withdrawal_blockers()), ([], []))
        with withdrawal_gate.opened('test fixture: the unit was colder'):
            with rewriting(WaterMeasurement):
                WaterMeasurement.objects.filter(point=point_of(t3)).update(temperature_c=Decimal(2))
        [held] = self.held(self.t2)
        self.assertEqual((held.until, held.gives_up), (None, self.day(-51)))
        self.assertEqual(self.held(t3), [])
        self.assertIn(self.o.code, ' '.join(t3.withdrawal_blockers()))

    def test_in_warmer_water_the_days_decide_as_they_did(self):
        self.water('10')
        self.course(170)                                       # 500 degree-days after 50 days
        [held] = self.held(self.t2)
        self.assertEqual(held.gives_up, self.day(170) + timedelta(days=181))
        self.assertNotIn('Until it is entered', self.told())
        self.assertEqual(self.held(self.t2, self.day(-11)), [])

    def test_free_once_both_are_over_and_then_listed(self):
        self.water('10')
        self.course(181)
        self.assertEqual(self.held(self.t2), [])
        self.assertEqual([batch for batch, _held in withdrawal.unresolved()], [self.o])

    def test_degree_days_nobody_can_count_hold_on_and_say_what_to_enter(self):
        self.course(300)
        [held] = self.held(self.t2)
        self.assertEqual((held.until, held.gives_up), (None, None))
        self.assertIn('those cannot be counted: record the water temperature, or set the assumed water temperature of '
                      'Atlantic salmon in Reference data › Species.', self.told())
        with withdrawal_gate.opened('test fixture: the species’ assumed temperature'):
            type(self.salmon).objects.filter(pk=self.salmon.pk).update(withdrawal_temperature_c=Decimal('4'))
        self.assertEqual(self.held(self.t2), [])               # 299 days at 4 °C

    def test_medicated_feed_no_treatment_covers_holds_as_long(self):
        self.water('2')
        may_record(self.user, 'add_feedingrecord')
        feed = Feed.objects.create(name='Medisinfôr', code='MED-1', feed_type='medicated')
        with correction_window(3650):
            going_on(feeding_services.record_feeding, self.user, unit=self.t2, day=self.day(200), feed=feed,
                     amount_kg=Decimal('2'))
        [held] = self.held(self.t2)
        self.assertEqual((held.until, held.gives_up), (None, self.day(-51)))
        self.assertEqual(withdrawal.unresolved(), [])

    def test_a_unit_whose_water_the_minimum_counts_is_not_deleted_under_it(self):
        self.water('2')
        self.course(200)
        [reason] = withdrawal.held_reached([self.t2.pk])
        self.assertIn(self.o.code, reason)

    def test_it_never_ends_earlier_than_the_days_alone_give(self):
        draw = random.Random(4)
        for days_ago in range(1, 400):
            if draw.random() < .6:                             # days without a measurement, too
                self.temperature(self.t2, days_ago, str(round(draw.uniform(0.5, 14), 1)))
        for days_ago in draw.sample(range(5, 390), 12):
            with self.subTest(days_ago=days_ago), transaction.atomic():
                course = self.course(days_ago, self.medicine(name=f'No row {days_ago}'))
                with minimum_withdrawal(0):
                    alone = withdrawal.end_of(course, self.o.pk).gives_up
                held = withdrawal.end_of(course, self.o.pk).gives_up
                self.assertEqual(alone, self.day(days_ago) + timedelta(days=181))
                self.assertTrue(held is None or held >= alone, (held, alone))


class RowTheVetHasSetTests(MinimumTestCase):
    def rule(self, **values):
        medicine = self.medicine(name=f'Vet {len(values)} {values}'[:60])
        return withdrawal.Rule.of(self.vet_row(medicine, **values))

    def test_it_counts_for_at_least_the_minimum(self):
        for values, degree_days, days, text in (
                ({'degree_days': 150}, 500, None, '150 degree-days (set by the vet: at least 500 degree-days)'),
                ({'days': 7}, 500, 7, '7 days (set by the vet: at least 500 degree-days)'),
                ({'degree_days': 0}, 500, None, '0 degree-days (set by the vet: at least 500 degree-days)'),
                ({'degree_days': 600}, 600, None, '600 degree-days (set by the vet)'),
                ({'degree_days': 450, 'safety_margin_pct': Decimal(20)}, 540, None,
                 '450 degree-days + 20 % safety margin = 540 degree-days (set by the vet)')):
            with self.subTest(values=values):
                rule = self.rule(**values)
                self.assertEqual((rule.degree_days, rule.days, rule.text()), (degree_days, days, text))

    def test_a_row_from_the_product_text_and_one_that_does_not_say_count_as_they_state(self):
        for basis in ('label', ''):
            medicine = self.medicine(name=f'Basis {basis}')
            row = self.withdraw(medicine, None, degree_days=50)
            row.basis = basis
            self.assertEqual((withdrawal.Rule.of(row).degree_days, withdrawal.Rule.of(row).text()), (50, '50 degree-days'))

    def test_the_fish_are_held_to_it_and_the_harvest_for_food_is_refused(self):
        self.water('10')
        medicine = self.medicine(name='Off-label')
        self.vet_row(medicine, days=7)
        self.course(40, medicine)                              # 390 of 500 at 10 °C, the 7 days long over
        [held] = self.held(self.t2)
        self.assertEqual(held.until, self.day(-11))
        self.assertIn('withdrawal 7 days (set by the vet: at least 500 degree-days).', self.told())

    def test_the_database_refuses_another_basis(self):
        row = self.vet_row(self.medicine(name='X'), days=7)
        with self.assertRaises(IntegrityError), transaction.atomic(), withdrawal_gate.opened('test'):
            MedicineWithdrawal.objects.filter(pk=row.pk).update(basis='guess')

    def test_the_form_asks_where_a_row_is_from_and_the_list_says_when_nobody_did(self):
        self.user.groups.add(role('Medicines', 'view_medicine', 'change_medicine'))
        medicine = self.medicine(name='Slice vet.', degree_days=150)
        listing = self.client.get(reverse('farm:medicine_list'))
        self.assertContains(listing, 'Not said whether the product text or the vet gives it')
        url = reverse('farm:medicine_withdrawals', args=[medicine.pk])
        row = {'species': '', 'degree_days': '150', 'days': '', 'safety_margin_pct': '', 'note': ''}
        refused = self.client.post(url, rows_data('withdrawals', [{**row, 'basis': ''}], record=medicine))
        self.assertIn('Say where this withdrawal is from', str(refused.context['withdrawals'].forms[0].errors['basis']))
        self.client.post(url, rows_data('withdrawals', [{**row, 'basis': 'vet'}], record=medicine))
        self.assertEqual([(each.basis, each.degree_days) for each in medicine.withdrawals.all()], [('vet', 150)])
        listing = self.client.get(reverse('farm:medicine_list'))
        self.assertContains(listing, '150 degree-days (set by the vet: at least 500 degree-days)')
        self.assertNotContains(listing, 'Not said whether the product text')


class SettingTests(MinimumTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Platform owner', 'view_platformsettings', 'change_platformsettings'))
        self.row = PlatformSettings.get()
        self.assertEqual(self.row.minimum_withdrawal_degree_days, 500)

    def edit(self, value, **more):
        return self.client.post(reverse('core:platformsettings_edit', args=[self.row.pk]),
                                platform_settings_data(minimum_withdrawal_degree_days=value, **more))

    def answered(self, value):
        """The change asked about, nothing written, and then gone on with: the warnings it stored."""
        before = PlatformSettings.get().minimum_withdrawal_degree_days
        refused = self.edit(value)
        self.assertEqual(refused.status_code, 422)
        self.assertEqual(PlatformSettings.get().minimum_withdrawal_degree_days, before)
        self.assertEqual(self.edit(value, withdrawal_ack=refused.context['withdrawal_change'].fingerprint).status_code, 302)
        self.assertTrue(AuditLog.objects.filter(entity_type='platform settings', severity='critical').exists())
        return list(WithdrawalAcknowledgement.objects.values_list('warning', 'batch'))

    def test_made_smaller_it_asks_before_it_frees_fish_held_by_an_unknown_end(self):
        self.water('2')
        self.course(200)
        self.assertEqual(self.answered(100), [('released', self.o.pk)])
        self.assertEqual(self.held(self.t2), [])

    def test_made_smaller_it_asks_about_a_row_the_vet_has_set(self):
        self.water('10')
        medicine = self.medicine(name='Off-label')
        self.vet_row(medicine, days=7)
        self.course(40, medicine)
        self.assertEqual(self.answered(0), [('released', self.o.pk)])

    def test_made_longer_it_asks_before_it_holds_fish_again(self):
        self.water('2')
        medicine = self.medicine(name='Off-label')
        self.vet_row(medicine, days=7)
        self.course(300, medicine)                             # 598 degree-days: free
        self.assertEqual(self.held(self.t2), [])
        self.assertEqual(self.answered(900), [('held', self.o.pk)])
        self.assertEqual(len(self.held(self.t2)), 1)

    def test_the_data_layer_refuses_the_change_outside_the_guard(self):
        with self.assertRaises(withdrawal_gate.UnguardedWithdrawalWrite):
            PlatformSettings.objects.update(minimum_withdrawal_degree_days=10)
