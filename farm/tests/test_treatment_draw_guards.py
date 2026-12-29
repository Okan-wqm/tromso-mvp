"""A treatment and what it took from the store (plan/medicine-stock/SPEC.md v2, 2.9, 4.3, 4.4, 4.5, 5.8; L6): a
store treatment's amount used is worked out from its live takings, never typed; it is not voided, nor its last day moved
before a taking, while a live taking exists (void the issue first); with no store registered, neither is done. The
Treatments list says what was taken, or that nothing was yet, and offers Take from the store. Inside a system block
(the lice report) the amount counts every taking, a confidential one too."""
from decimal import Decimal
from unittest import mock

from django.urls import reverse

from farm.health import read, services
from farm.stock.dates import shown_date
from farm.tests.helpers import going_on
from inventory import services as store_services
from inventory.tests.test_draws import DrawFixtures

D = Decimal


class AmountTests(DrawFixtures):
    def test_the_amount_used_of_a_store_treatment_is_what_it_took(self):
        brought = self.course(medicine_source='outside', outside_supplier=self.vet, amount_value=D('1.5'),
                              amount_unit='KILO')
        self.assertEqual(read.amount_used([self.treatment])[self.treatment.pk], read.AmountUsed(None, '', 'not_taken'))
        self.take(quantity=D('0.4'))
        self.take(quantity=D('0.25'), day=self.day(1))
        used = read.amount_used([self.treatment, brought])
        self.assertEqual(used, {self.treatment.pk: read.AmountUsed(D('0.650'), 'LITER', 'taken'),
                                brought.pk: read.AmountUsed(D('1.500'), 'KILO', 'recorded')})

    def test_the_lice_report_reads_the_amount_taken(self):
        from reports.compute import lice
        self.take(quantity=D('0.4'))
        problems = []
        kind = lice._kind(self.treatment, problems, read.amount_used([self.treatment])[self.treatment.pk])
        self.assertEqual(kind['substance']['amount'], {'value': '0.400', 'unit': 'LITER'})
        untaken = self.course()
        problems = []
        lice._kind(untaken, problems, read.amount_used([untaken])[untaken.pk])
        self.assertIn(f'The treatment of {shown_date(untaken.start_date)} has taken nothing from the store yet '
                      '(Operations › Health): the report asks for the amount used.', problems)


class GuardTests(DrawFixtures):
    def test_a_treatment_with_a_live_taking_is_not_voided(self):
        taking = self.take(quantity=D('0.4'))
        refused = self.refused(going_on, services.void_treatment, self.boss, self.treatment, 'Wrong unit')
        self.assertEqual(refused, {'__all__': [
            f'This treatment took 0.4 L of Test Florfenicol from the store (lot S1 on {shown_date(self.day(2))} in '
            'MC-1): void that issue first (Operations › Storage › Movements), then the treatment.']})
        store_services.void(self.user, taking, 'Taken by mistake')
        going_on(services.void_treatment, self.boss, self.treatment, 'Wrong unit')
        self.treatment.refresh_from_db()
        self.assertTrue(self.treatment.is_deleted)

    def test_the_last_day_is_not_moved_before_a_live_taking(self):
        self.take(day=self.day(1))
        refused = self.refused(going_on, services.change_last_day, self.boss, self.treatment, self.day(2))
        self.assertEqual(refused, {'end_date': [
            f'Medicine was taken from the store for this treatment on {shown_date(self.day(1))}, after the new last '
            'day: void that issue first (Operations › Storage › Movements).']})
        going_on(services.change_last_day, self.boss, self.treatment, self.day(0))
        self.treatment.refresh_from_db()
        self.assertEqual(self.treatment.end_date, self.day(0))

    def test_with_no_store_a_store_treatment_is_neither_voided_nor_shortened(self):
        from farm.health import store
        brought = self.course(medicine_source='outside', outside_supplier=self.vet, amount_value=D('1.5'),
                              amount_unit='KILO')
        with mock.patch.object(store, '_provider', store.NoStore()):
            for call, args in ((services.void_treatment, ('Wrong unit',)), (services.change_last_day, (self.day(2),))):
                with self.subTest(call=call.__name__):
                    self.assertEqual(self.refused(going_on, call, self.boss, self.treatment, *args),
                                     {'__all__': ['The store’s records are not available.']})
            going_on(services.void_treatment, self.boss, brought, 'Wrong unit')       # brought: the store not asked


class ListTests(DrawFixtures):
    def test_the_list_says_what_was_taken_and_offers_take_from_the_store(self):
        untaken = self.course()
        self.take(quantity=D('0.4'))
        rows = {row['treatment'].pk: row for row in self.client.get(reverse('farm:treatments')).context['rows']}
        self.assertEqual(rows[self.treatment.pk]['source'],
                         f'0.4 L from the store: lot S1 (MC-1, {shown_date(self.day(2))})')
        self.assertEqual(rows[untaken.pk]['source'], 'Not taken from the store yet')
        self.assertTrue(rows[untaken.pk]['take_url'].startswith(reverse('inventory:take', args=[untaken.pk])))
        page = self.client.get(reverse('farm:treatments'))
        self.assertContains(page, 'Not taken from the store yet')
        self.assertContains(page, 'Take from the store')
