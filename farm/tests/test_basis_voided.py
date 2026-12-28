"""An oxygen worked out with a temperature or a salinity that was voided since (the audit's WAT-1, 26.12.2026): 25.0 °C
typed for 5.0 made 5.80 mg/L 70.2 %, OK; voided and entered right, the oxygen stayed 70.2 %, OK, where it is 45.4 %,
critical. The basis of a voided sample is not taken any more: the oxygen is worked out again with what is fresh there at
its own time, says so, and with nothing found is never OK. By the sample's id stored with the basis, and for a row
written before it was, by the time and the value among its own water's samples. The stored row stays as it was written.

By hand (Benson and Krause 1984 as the core has it, sea level, 0 ‰): 100 % is 8.26 mg/L at 25.0 °C and 12.77 at 5.0:
5.80 is 70.2 % and 45.4 %."""
from core.testing import rewriting
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .. import withdrawal_gate
from ..models import Tank, WaterMeasurement
from ..models.water import BASIS_SAMPLE
from ..water import read, services
from ..water.evaluate import Status
from .helpers import point_of
from .test_water import WaterTestCase

D = Decimal


class BasisVoidedTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.stock(self.t2)
        self.limit('oxygen_saturation_pct', critical_low=60, warning_low=70)

    def percent(self, unit=None):
        point = point_of(unit or self.t1)
        return read.latest([point], now=self.now)[point.pk].get('oxygen_saturation_pct')

    def void(self, sample):
        services.void(self.user, sample, 'typed wrong')

    def written_before(self, sample):
        """The row as one written before the basis kept its sample's id."""
        with withdrawal_gate.opened('test fixture: a row as it was written before farm 0077'):
            with rewriting(WaterMeasurement):
                WaterMeasurement.objects.filter(pk=sample.pk).update(**dict.fromkeys(BASIS_SAMPLE.values()))

    def test_the_oxygen_is_worked_out_again_with_the_temperature_entered_right(self):
        for before in (False, True):
            with self.subTest(written_before=before), transaction.atomic():
                wrong = self.sample(hours=3, temperature_c='25.0')
                oxygen = self.sample(hours=2, oxygen_mg_l='5.80')
                self.assertEqual(oxygen.oxygen_basis_temperature_sample, wrong.pk)
                if before:
                    self.written_before(oxygen)
                self.assertEqual((self.percent().value, self.percent().status), (D('70.2'), Status.OK))
                self.void(wrong)
                right = self.sample(hours=3, temperature_c='5.0')
                found = self.percent()
                self.assertEqual((found.value, found.status), (D('45.4'), Status.CRITICAL))
                self.assertIn('The temperature it was worked out with (25.0 °C) was voided', str(found.note))
                self.assertIn('Worked out from 5.0 °C', str(found.note))
                (row,) = read.history([WaterMeasurement.objects.get(pk=oxygen.pk)])
                self.assertEqual(row.readings['oxygen_saturation_pct'].status, Status.CRITICAL)
                oxygen.refresh_from_db()                                             # the row as it was written
                self.assertEqual(oxygen.oxygen_basis_temperature_c, D('25.0'))
                for sample in (oxygen, right):
                    self.void(sample)

    def test_with_no_other_temperature_it_is_never_ok(self):
        wrong = self.sample(hours=3, temperature_c='25.0')
        self.sample(hours=2, oxygen_mg_l='5.80')
        self.void(wrong)
        found = read.latest([self.mid1], now=self.now)[self.mid1.pk]
        percent = found.get('oxygen_saturation_pct')
        self.assertIsNone(percent.value)
        self.assertIn('(25.0 °C) was voided', str(percent.note))
        # 39.7 % at 0 °C to about 89 % at 40 °C: across the limits, so the oxygen cannot be judged
        self.assertEqual(found.get('oxygen_mg_l').status, Status.UNEVALUATED)

    def test_a_row_written_before_is_traced_in_its_own_water_only(self):
        # one round: both tanks 12.0 °C at one minute; only T-02's is voided, or one of two alike in T-01
        kept = self.sample(hours=3, temperature_c='12.0')
        other = self.sample(self.t2, hours=3, temperature_c='12.0')
        oxygen = self.sample(hours=2, oxygen_mg_l='9.00')
        self.written_before(oxygen)
        self.void(other)
        self.assertNotIn('voided', str(self.percent().note))
        twin = self.sample(hours=3, temperature_c='12.0')
        self.void(kept)
        self.assertNotIn('voided', str(self.percent().note))        # a live one there has the same time and value
        self.void(twin)
        self.assertIn('voided', str(self.percent().note))

    def test_a_temperature_of_the_loop_is_traced_from_each_unit(self):
        wrong = self.sample(self.ras, hours=3, temperature_c='25.0')
        stored = [self.sample(unit, hours=2, oxygen_mg_l='5.80') for unit in (self.t1, self.t2)]
        self.assertEqual({row.oxygen_basis_temperature_sample for row in stored}, {wrong.pk})
        self.written_before(stored[1])
        self.void(wrong)
        self.sample(self.ras, hours=3, temperature_c='5.0')
        for unit in (self.t1, self.t2):
            self.assertEqual((self.percent(unit).value, self.percent(unit).status), (D('45.4'), Status.CRITICAL))

    def test_a_voided_salinity_and_a_voided_conductivity_are_not_taken(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_type='saltwater', water_origin=Tank.WaterOrigin.SEAWATER)
        for code, wrong, right in (('salinity_ppt', '34.0', '3.4'), ('conductivity_25_us_cm', '50000', '6200')):
            with self.subTest(code):
                first = self.sample(hours=3, **{code: wrong})
                oxygen = self.sample(hours=2, temperature_c='12.0', oxygen_mg_l='7.00')
                self.assertEqual(oxygen.oxygen_basis_salinity_sample, first.pk)
                before = self.percent().value
                self.void(first)
                again = self.sample(hours=3, **{code: right})
                found = self.percent()
                self.assertLess(found.value, before - 5)                             # fresher water holds more oxygen
                self.assertIn('The salinity it was worked out with (', str(found.note))
                for sample in (oxygen, again):
                    self.void(sample)

    def test_the_queries_do_not_grow_with_the_oxygens_of_a_moment(self):
        # (a moment more asks once more, about 70 queries: Context.trace)
        def asked(count):
            wrong = self.sample(hours=6, temperature_c='25.0')
            rows = [self.sample(unit, hours=5, oxygen_mg_l='5.80') for unit in (self.t1, self.t2)[:count]]
            rows += [self.sample(hours=5, oxygen_mg_l='5.80') for _each in range(count - len(rows))]
            self.void(wrong)
            samples = list(WaterMeasurement.objects.filter(pk__in=[row.pk for row in rows])
                           .select_related(*read.POINT_RELATED))
            with CaptureQueriesContext(connection) as queries:
                read.history(samples)
            for row in rows:
                self.void(row)
            return len(queries)

        # (three: the fewest that are in both units and share a minute in one, which asks one query of its own)
        self.assertEqual(asked(3), asked(12))

    def test_the_void_page_names_the_oxygens_it_touches(self):
        wrong = self.sample(hours=3, temperature_c='25.0')
        first, second = self.sample(hours=2, oxygen_mg_l='5.80'), self.sample(hours=1, oxygen_mg_l='5.90')
        self.written_before(second)
        self.sample(self.t2, hours=2, temperature_c='11.0', oxygen_mg_l='9.00')
        response = self.client.get(reverse('farm:water_void', args=[wrong.pk]))
        self.assertEqual(response.context['oxygens'], [first, second])
        self.assertContains(response, 'They are worked out again without it')
        self.assertEqual(self.client.get(reverse('farm:water_void', args=[first.pk])).context['oxygens'], [])

    @withdrawal_gate.opened('test fixture: a sample written straight in the database')
    def test_the_database_holds_a_basis_sample_only_beside_a_basis(self):
        sample = self.sample(hours=1, ph='7')
        with rewriting(WaterMeasurement):
            for column in BASIS_SAMPLE.values():
                with self.subTest(column), self.assertRaises(IntegrityError), transaction.atomic():
                    WaterMeasurement.objects.filter(pk=sample.pk).update(**{column: sample.pk})
