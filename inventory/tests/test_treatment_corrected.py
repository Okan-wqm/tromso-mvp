"""A treatment that took its medicine from the store, corrected in its place (the owner's suggestions, C5): its taking holds it as it holds
one being voided, and once the issue is voided the taking is entered again for the treatment that stands in its place."""
from decimal import Decimal

from farm.health import services as health_services
from farm.models import Treatment

from .. import services
from .test_draws import DrawFixtures

D = Decimal


class CorrectedTests(DrawFixtures):
    def corrected(self, **fields):
        return self.course(replaces=self.treatment, void_reason='Wrong number', **{'prescription_ref': 'RX-2', **fields})

    def test_the_taking_holds_it_and_is_then_entered_again_for_the_new_one(self):
        taking = self.take()
        said = self.refused(self.corrected)
        self.assertIn('void that issue first', str(said))
        self.assertEqual(list(Treatment.objects.all()), [self.treatment])                    # nothing half done
        services.void(self.user, taking, 'Its treatment is corrected')
        new = self.corrected()
        self.assertEqual((new.replaces, new.prescription_ref), (self.treatment, 'RX-2'))
        self.assertTrue(Treatment.all_objects.get(pk=self.treatment.pk).is_deleted)
        taking.refresh_from_db()
        self.assertEqual(services.again_treatment(taking), new)
        self.take(treatment=new, replaces=taking)
        self.assertEqual(self.held(), D('2.1'))
        self.assertIn('void that issue first', str(self.refused(health_services.void_treatment, self.boss, new, 'Again')))
