"""A fish's "critical above" of 0 for NH₃-N or CO₂ (the audit's WAT-5, 26.12.2026): every water is above it, and the Water
Quality Management Chart draws a border at the limit, which the core cannot at 0: a stored 0 for the CO₂ took every unit
of the species' whole Water page down (500), and the replay said "Give a start before the end". The 0 is refused where
it is entered; one stored before is judged as it says and its border is not drawn, said so."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from ..models import WaterLimit
from ..water import calculation, messages, parameters
from .helpers import role
from .test_water import WaterTestCase

D = Decimal


class LimitZeroTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Sensor reader', 'view_reading'))
        self.stock()
        self.sample(hours=1, temperature_c='12.0', ph='7.20', alkalinity_mg_l='90', tan_mg_l='0.500', salinity_ppt='0')

    def test_critical_above_0_is_refused_where_a_border_is_drawn_at_it(self):
        for code in parameters.BORDERS:
            limit = WaterLimit(species=self.salmon, parameter=code, critical_high=D(0))
            with self.subTest(code), self.assertRaises(ValidationError) as caught:
                limit.clean()
            self.assertEqual(list(caught.exception.message_dict), ['critical_high'])
            limit.critical_high, limit.warning_high = D(1), D(0)               # a warning above 0 draws no border
            limit.clean()
        WaterLimit(species=self.salmon, parameter='nitrite_n_mg_l', critical_high=D(0)).clean()

    def test_one_stored_before_takes_no_page_down_and_says_so(self):
        for code, field in parameters.BORDERS.items():
            with self.subTest(code):
                row = self.limit(code, critical_high=0)
                chart = calculation.chart_of(self.t1, now=self.now)
                self.assertNotIn(field, chart.limits)
                self.assertEqual((len(chart.undrawn), len(chart.absent)), (1, 1))
                offer = calculation.offers(self.t1, now=self.now)[field]
                self.assertEqual((offer.value, offer.rows, offer.said), (None, (row,), str(messages.NO_BORDER_AT_0)))
                url = reverse('farm:water_unit_chart', args=[self.t1.pk])
                self.assertContains(self.client.get(url), 'so no border can be drawn')
                self.assertEqual(self.client.get(url, {'view': 'history'}).status_code, 200)
                page = self.client.get(reverse('farm:water_calculator'), {'point': f'tank:{self.t1.pk}'}, follow=True)
                self.assertContains(page, 'critical above 0: every water is above it')
                local = [(self.now - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M') for hours in (3, 0)]
                frames = self.client.get(reverse('sensors:deffeyes_frames'), {
                    'target': f'unit:{self.t1.pk}', 'start': local[0], 'end': local[1], 'step': '3600'})
                self.assertEqual(frames.status_code, 200, frames.content[:300])
                WaterLimit.objects.filter(pk=row.pk).delete()
