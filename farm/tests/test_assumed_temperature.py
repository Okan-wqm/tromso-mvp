"""The assumed water temperature a withdrawal counts an unmeasured day at is held against the species' optimum (4-G7): a
warm assumption ends a withdrawal too early. 30 °C was taken for salmon without a word. Said after the save, never refused,
and with no optimum it is said that nothing checks it."""
from decimal import Decimal

from django.urls import reverse

from core.tests_e2e_story import form_on
from ..models import Species
from .helpers import may_record
from .test_health import HealthTestCase


class AssumedTemperatureTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_species', 'change_species')

    def saved(self, **temperatures):
        """Saves the salmon's page with these temperatures and returns what the page then says."""
        address = reverse('farm:species_edit', args=[self.salmon.pk])
        data = {**form_on(self.client.get(address, {'ui': 'classic'}), 'scientific_name'), **temperatures}
        answer = self.client.post(address, data, follow=True)
        self.salmon.refresh_from_db()
        return [str(message) for message in answer.context['messages']]

    def test_a_value_above_the_optimum_is_said_and_saved(self):
        said = self.saved(withdrawal_temperature_c='30', optimum_temperature_c='12')
        self.assertTrue(any('30 °C, is above the optimum temperature of Atlantic salmon (12 °C)' in text for text in said), said)
        self.assertEqual(self.salmon.withdrawal_temperature_c, Decimal(30))

    def test_a_value_on_the_cold_side_is_not_doubted(self):
        said = self.saved(withdrawal_temperature_c='4', optimum_temperature_c='12')
        self.assertFalse([text for text in said if 'too early' in text], said)
        self.assertEqual(self.salmon.assumed_temperature_doubt(), '')

    def test_with_no_optimum_nothing_checks_it_and_that_is_said(self):
        said = self.saved(withdrawal_temperature_c='30', optimum_temperature_c='')
        self.assertTrue(any('Atlantic salmon has no optimum temperature to hold it against' in text for text in said), said)

    def test_no_assumption_nothing_said(self):
        self.assertEqual(Species(common_name='X', optimum_temperature_c=Decimal(12)).assumed_temperature_doubt(), '')

    def test_another_edit_does_not_say_it_again(self):
        self.saved(withdrawal_temperature_c='30', optimum_temperature_c='12')
        said = self.saved(local_name='Laks')
        self.assertFalse([text for text in said if 'too early' in text], said)
