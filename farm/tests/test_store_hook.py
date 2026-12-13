"""The store hook (plan/medicine-stock/SPEC.md v2, 2.9): the farm never imports the store; the store registers what a
treatment took from it (farm.health.store) in its AppConfig.ready, and the farm reads it through the hook: each
treatment's takings, the amount taken, the days of its live takings. It reads through the sealed managers, so it
follows the caller's reading. With no provider, nothing is "nothing taken": NoStore says the store's records are not
available."""
from decimal import Decimal

from django.test import SimpleTestCase

from inventory.tests.test_draws import DrawFixtures

D = Decimal


class RegistryTests(SimpleTestCase):
    def test_the_store_registers_its_provider_when_it_starts(self):
        from inventory.takings import TakingsProvider

        from ..health import store
        self.assertIsInstance(store.provider(), TakingsProvider)

    def test_no_provider_is_not_nothing_taken(self):
        from ..health import store
        with self.assertRaises(store.StoreUnavailable) as caught:
            store.NoStore().taken(['x'])
        self.assertEqual(str(caught.exception), 'The store’s records are not available.')


class HookTests(DrawFixtures):
    def test_the_takings_of_a_treatment_and_the_amount_taken(self):
        from ..health import store
        self.assertEqual(store.provider().taken([self.treatment.pk]), {})
        self.take(quantity=D('0.4'))
        self.take(quantity=D('0.25'), day=self.day(1))
        self.assertEqual(store.provider().taken([self.treatment.pk]), {self.treatment.pk: (D('0.650'), 'l')})
        draws = store.provider().draws_of([self.treatment.pk])[self.treatment.pk]
        self.assertEqual([(draw.day, draw.quantity, draw.unit, draw.lot, draw.location) for draw in draws],
                         [(self.day(2), D('0.400'), 'l', 'S1', 'MC-1'), (self.day(1), D('0.250'), 'l', 'S1', 'MC-1')])
        self.assertEqual(store.provider().live_draw_days(self.treatment.pk), [self.day(2), self.day(1)])
