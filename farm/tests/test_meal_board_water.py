"""The meal board's Water column of a unit without a ration: what its water measures is said all the same. It was read off the
ration, so a tank whose fish have no protocol yet said "no data" a minute after its temperature had been recorded."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of

from .. import withdrawal_gate
from ..models import WaterMeasurement
from .helpers import point_of
from .test_feeding import FeedingTestCase


class WithoutARationTests(FeedingTestCase):
    @withdrawal_gate.opened('test fixture: a sample written straight in the database')
    def measured(self, hours_ago, value):
        return WaterMeasurement.objects.create(point=point_of(self.t1), measured_at=timezone.now() - timedelta(hours=hours_ago), source='manual',
                                               temperature_c=Decimal(value))

    def water(self):
        """What the board says of T-01's water, in the classic look and the new one."""
        classic = self.client.get(reverse('farm:meal_board'), {'ui': 'classic'})
        [row] = [row for row in classic.context['rows'] if row['unit'] == self.t1]
        self.assertTrue(row['lines'][0]['why'])                       # no protocol: no ration
        [cell] = [each['cells']['water'] for each in
                  props_of(self.client.get(reverse('farm:meal_board'), {'ui': 'next'}).content.decode(), 'list-page')['table']['rows']
                  if each['cells']['unit']['text'] == 'T-01']
        return classic.content.decode(), cell

    def test_a_fresh_temperature_is_said(self):
        self.measured(0, '12')
        classic, cell = self.water()
        self.assertIn('12.0 °C', classic)
        self.assertEqual(cell['text'], '12.0 °C')

    def test_an_old_one_is_said_as_old(self):
        self.measured(24 * 9, '12')
        classic, cell = self.water()
        self.assertIn('Based on the temperature from', classic)
        self.assertEqual((cell['chip']['kind'], cell['chip']['text']), ('stale', '12.0 °C'))

    def test_none_ever_measured_is_no_data(self):
        classic, cell = self.water()
        self.assertIn('no data', classic)
        self.assertEqual(cell['text'], 'no data')
