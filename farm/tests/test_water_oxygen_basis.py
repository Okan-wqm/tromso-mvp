"""What an oxygen entry is worked out with (second cross review, finding 1): the temperature and the salinity an oxygen
in the other unit is worked out from are stored on the sample as its PROVENANCE (`oxygen_basis_*`: the value, where it
came from, when it was measured), never as a measurement of the sample. Only a value the person types is a
measurement. The basis is found by the server when the sample is written, at the sample's own point and time, by the
one resolver (owner rule A9): the point's latest temperature and salinity fresh AT the sample's time, else fresh water's
0 for the salinity; with no temperature the person is asked for it, with no salinity the oxygen is kept and its other unit said not
to be known. So an offer is never re-stamped as a fresh value (P3), a
backdated entry never takes a value measured after it (P4), and another point's values never land on the point chosen
(P5); a temperature typed alone is a measurement and is stored (P6)."""
from core.testing import rewriting
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from .. import withdrawal_gate
from ..feeding.temperature import temperature_for
from ..models import Tank, WaterMeasurement
from ..water import freshness, messages, parameters, read, services
from ..water.evaluate import Status
from .helpers import point_of
from .test_water_sources import SourcesCase

D = Decimal


class OxygenBasisCase(SourcesCase):
    def post(self, url, data):
        return self.client.post(url, data, headers={'X-Modal': '1'})

    def record_data(self, hours=1, **values):
        local = timezone.localtime(self.ago(hours=hours)).strftime('%Y-%m-%dT%H:%M')
        data = {'token': str(uuid.uuid4()), 'point': str(self.mid1.pk), 'measured_at': local, 'source': 'manual',
                'notes': '', **{code: '' for code in parameters.COLUMNS}}
        data.update(values)
        return data

    @property
    def url(self):
        return f'{reverse("farm:water_record")}?unit={self.t1.pk}'

    def oxygen_row(self):
        return WaterMeasurement.objects.filter(oxygen_mg_l__isnull=False).get()


class AlkalinityUnitsTests(OxygenBasisCase):
    def test_a_decimal_is_refused_with_the_units_it_may_be_in(self):
        """The fish scientist's finding 14: a laboratory's 2.0 mmol/L was refused for its decimal with no word of the unit."""
        form = self.client.get(self.url, headers={'X-Modal': '1'}).context['form']
        self.assertIn('In mmol/L (of H⁺) or meq/L: multiply by 50.', str(form.fields['alkalinity_mg_l'].help_text))
        refused = self.post(self.url, self.record_data(alkalinity_mg_l='2.0')).context['form'].errors['alkalinity_mg_l']
        self.assertEqual(refused, ['Whole numbers only. Total alkalinity, in whole mg/L as CaCO₃. In mmol/L (of H⁺) or meq/L: multiply by 50. '
                                   'In dKH: multiply by 17.85.'])
        with self.assertRaises(ValidationError) as caught:                                    # every door, the round's too
            services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='lab', values={'alkalinity_mg_l': D('2.5')})
        self.assertIn('multiply by 50', caught.exception.message_dict['alkalinity_mg_l'][0])


class StoredAsProvenanceTests(OxygenBasisCase):
    def test_the_form_offers_the_latest_values_in_the_help_and_leaves_the_fields_empty(self):
        self.sample(hours=2, temperature_c='9.5')
        form = self.client.get(self.url, headers={'X-Modal': '1'}).context['form']
        self.assertEqual((form['temperature_c'].value(), form['salinity_ppt'].value()), (None, None))
        self.assertNotIn('temperature_offered', form.fields)
        help_text = str(form.fields['temperature_c'].help_text)
        self.assertIn('9.5', help_text)
        self.assertIn('manual · 2', help_text)

    def test_an_oxygen_alone_is_stored_with_its_basis_and_no_measured_temperature(self):
        earlier = self.sample(hours=2, temperature_c='9.5')
        self.assertEqual(self.post(self.url, self.record_data(oxygen_mg_l='8')).status_code, 204)
        row = self.oxygen_row()
        self.assertEqual((row.temperature_c, row.salinity_ppt), (None, None))           # nothing measured
        self.assertEqual((row.oxygen_basis_temperature_c, row.oxygen_basis_temperature_source,
                          row.oxygen_basis_temperature_at), (D('9.5'), 'manual', earlier.measured_at))
        self.assertEqual((row.oxygen_basis_salinity_ppt, row.oxygen_basis_salinity_source,
                          row.oxygen_basis_salinity_at), (D('0.0'), 'fresh_water', None))
        percent = read.history([WaterMeasurement.objects.select_related(*read.POINT_RELATED).get(pk=row.pk)])[0]
        note = percent.readings['oxygen_saturation_pct'].note
        self.assertIn('Worked out from 9.5 °C, 0.0 ‰ and 1.000 atm.', note)
        self.assertIn('The temperature is manual', note)
        self.assertIsNotNone(percent.readings['oxygen_saturation_pct'].value)

    def test_a_typed_temperature_is_a_measurement_and_no_basis_is_stored(self):
        self.sample(hours=2, temperature_c='9.5')
        self.post(self.url, self.record_data(oxygen_mg_l='8', temperature_c='9.5'))
        row = self.oxygen_row()
        self.assertEqual((row.temperature_c, row.oxygen_basis_temperature_c, row.oxygen_basis_temperature_source),
                         (D('9.5'), None, ''))

    def test_p6_a_temperature_retyped_alone_is_stored(self):
        self.sample(hours=20, temperature_c='9.5')
        # the old form sent its offer back in a hidden field and dropped a value equal to it: no longer
        data = self.record_data(hours=0, temperature_c='9.5', temperature_offered='9.5', salinity_offered='0')
        self.assertEqual(self.post(self.url, data).status_code, 204)
        self.assertEqual(WaterMeasurement.objects.filter(temperature_c=D('9.5')).count(), 2)

    def test_p3_a_basis_never_becomes_the_units_latest_temperature(self):
        self.on(self.ras, self.value('temperature_c', 9.5, seconds=30))
        self.assertEqual(self.post(self.url, self.record_data(hours=0, oxygen_mg_l='8')).status_code, 204)
        self.assertEqual((self.oxygen_row().oxygen_basis_temperature_c,
                          self.oxygen_row().oxygen_basis_temperature_source,
                          self.oxygen_row().oxygen_basis_temperature_channel), (D('9.5'), 'system_sensor', 1))
        self.provider.now_values.clear()
        self.on(self.ras, self.value('temperature_c', 16.0, seconds=5))
        reading = self.latest().get('temperature_c')
        self.assertEqual((reading.value, reading.origin), (D('16.0'), read.Origin.SYSTEM_SENSOR))

    def test_p4_a_backdated_entry_takes_the_temperature_fresh_at_its_own_time(self):
        self.sample(hours=0, temperature_c='12.0')                  # measured after the oxygen below
        response = self.post(self.url, self.record_data(hours=48, oxygen_mg_l='8'))
        self.assertEqual(response.status_code, 422)                 # nothing fresh at that time: asked for
        self.assertIn('temperature_c', response.context['form'].errors)
        self.assertFalse(WaterMeasurement.objects.filter(oxygen_mg_l__isnull=False).exists())
        then = self.sample(hours=50, temperature_c='10.0')          # fresh at -48 h
        self.post(self.url, self.record_data(hours=48, oxygen_mg_l='8'))
        row = self.oxygen_row()
        self.assertEqual((row.temperature_c, row.oxygen_basis_temperature_c, row.oxygen_basis_temperature_at),
                         (None, D('10.0'), then.measured_at))
        self.assertEqual(temperature_for([self.t1], self.ago(hours=47))[self.t1.pk].value_c, D('10.0'))

    def test_p5_the_basis_is_the_chosen_points_never_the_offered_ones(self):
        outlet = point_of(self.t1, 'side_outlet')
        self.sample(hours=2, temperature_c='9.5')                   # the middle's: the form's offer
        self.sample(point=outlet, hours=2, temperature_c='11.0')
        self.post(self.url, self.record_data(point=str(outlet.pk), oxygen_mg_l='8'))
        row = self.oxygen_row()
        self.assertEqual((row.point_id, row.temperature_c, row.oxygen_basis_temperature_c), (outlet.pk, None, D('11.0')))

    def test_at_sea_an_oxygen_is_kept_without_a_salinity_and_what_is_not_known_is_said(self):
        """The vet's finding 16: the door refused it, and a keeper without a salinometer left the oxygen out. What was measured is kept, no
        salinity is taken for it, and its other unit is not worked out."""
        self.stock()
        for water_type in ('saltwater', 'brackish'):
            Tank.objects.filter(pk=self.t1.pk).update(water_type=water_type)
            for code, value, other in (('oxygen_mg_l', '8.1', 'O₂ (%)'), ('oxygen_saturation_pct', '95', 'O₂ (mg/L)')):
                with self.subTest(water_type, code=code):
                    with withdrawal_gate.opened('test fixture: the next case starts with no sample'), rewriting(WaterMeasurement):
                        WaterMeasurement.all_objects.all().delete()
                    offered = str(self.client.get(self.url).context['form'].fields['salinity_ppt'].help_text)
                    self.assertIn('none now: the oxygen’s other unit is then not known', offered)
                    response = self.client.post(self.url, self.record_data(temperature_c='9.5', **{code: value}), follow=True)
                    sample = WaterMeasurement.objects.get()
                    self.assertEqual((getattr(sample, code), sample.salinity_ppt, sample.oxygen_basis_salinity_ppt), (D(value), None, None))
                    said = [str(each) for each in response.context['messages']][0]
                    self.assertIn(f'{other} is not known at {sample.point}: there is no salinity to work it out with.', said)
                    water = read.unit_water([self.t1])[self.t1.pk]
                    self.assertEqual(water.get(code).value, D(value))
                    self.assertIsNone(water.get(parameters.SAME_QUANTITY[code]).value)
                    self.assertIn('Needs the salinity', water.get(parameters.SAME_QUANTITY[code]).note)

    def test_at_sea_a_low_oxygen_kept_without_a_salinity_is_critical(self):
        """What the refusal cost: 5.0 mg/L in a sea cage, judged in mg/L, and by a limit in % on every salinity the water can have."""
        Tank.objects.filter(pk=self.t1.pk).update(water_type='saltwater')
        self.stock()
        limit = self.limit('oxygen_mg_l', critical_low=6)
        self.assertEqual(self.post(self.url, self.record_data(temperature_c='9.5', oxygen_mg_l='5.0')).status_code, 204)
        self.assertEqual(self.unit_water().status, Status.CRITICAL)
        limit.delete()
        self.limit('oxygen_saturation_pct', critical_low=70)                                   # 5.0 mg/L at 9.5 °C: 44 % to 61 %
        self.assertEqual(self.unit_water().get('oxygen_mg_l').judged, Status.CRITICAL)

    def test_a_round_keeps_it_too_and_says_where(self):
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_type='saltwater')
        samples = services.record_round(
            self.user, measured_at=self.ago(hours=1), source='manual', require_basis=True,
            rows=[(self.mid1, {'oxygen_mg_l': D('8.0'), 'temperature_c': D('9.5')}, ''),
                  (self.mid2, {'oxygen_mg_l': D('8.0'), 'temperature_c': D('9.5'), 'salinity_ppt': D('33')}, '')])
        self.assertEqual(str(messages.oxygen_without_salinity(samples)),
                         f'O₂ (%) is not known at {self.mid1}: there is no salinity to work it out with. Enter a measured salinity: it is '
                         'used from its own time on.')
        self.assertIn(f'{self.mid1}, and 2 more: there is no salinity', messages.oxygen_without_salinity(samples[:1] * 7))

    @withdrawal_gate.opened('test fixture: water samples and points written straight in the database')
    def test_the_database_holds_a_basis_only_beside_an_oxygen_and_never_beside_its_own_value(self):
        sample = self.sample(hours=1, ph='7')
        with rewriting(WaterMeasurement):
            for values in ({'oxygen_basis_temperature_c': D('9'), 'oxygen_basis_temperature_source': 'manual'},
                           {'oxygen_mg_l': D('8'), 'temperature_c': D('9'), 'oxygen_basis_temperature_c': D('9'),
                            'oxygen_basis_temperature_source': 'manual'},
                           {'oxygen_mg_l': D('8'), 'oxygen_basis_temperature_c': D('9')}):
                with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                    WaterMeasurement.objects.filter(pk=sample.pk).update(**values)


class RoundTests(OxygenBasisCase):
    def test_a_round_stores_each_rows_basis_and_asks_where_there_is_none(self):
        self.sample(hours=2, temperature_c='9.5')
        url = f'{reverse("farm:water_round")}?site={self.bergen.pk}&columns=oxygen_mg_l'
        page = self.client.get(url)
        first = page.context['rows'][0]
        self.assertEqual((first.point, first['temperature_c'].value()), (self.mid1, None))
        self.assertIn('9.5', str(first.fields['temperature_c'].offered))
        self.assertNotContains(page, 'temperature_offered')
        local = timezone.localtime(self.ago(hours=1)).strftime('%Y-%m-%dT%H:%M')
        cells = lambda point, **values: {f'point-{point.pk}-{name}': value for name, value in values.items()}
        data = {'token': str(uuid.uuid4()), 'measured_at': local, 'source': 'manual',
                **cells(self.mid1, temperature_c='', oxygen_mg_l='8', salinity_ppt=''),
                **cells(self.mid2, temperature_c='', oxygen_mg_l='7', salinity_ppt=''),
                **cells(self.loop, temperature_c='', oxygen_mg_l='', salinity_ppt='')}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 422)                 # T-02 has no fresh temperature
        self.assertIn('temperature_c', response.context['rows'][1].errors)
        self.assertFalse(WaterMeasurement.objects.filter(oxygen_mg_l__isnull=False).exists())
        data.update(cells(self.mid2, temperature_c='10'))
        self.assertEqual(self.client.post(url, data).status_code, 302)
        stored = sorted(WaterMeasurement.objects.filter(oxygen_mg_l__isnull=False).values_list(
            'point__unit__code', 'temperature_c', 'oxygen_basis_temperature_c', 'oxygen_basis_salinity_ppt'))
        self.assertEqual(stored, [('T-01', None, D('9.5'), D('0.0')), ('T-02', D('10.0'), None, D('0.0'))])

    def test_the_round_reads_the_assumed_salinity_once_for_every_row(self):
        units = [self.t1, self.t2]
        for unit in units:
            self.sample(point=unit, hours=2, temperature_c='9.5')
        url = f'{reverse("farm:water_round")}?site={self.bergen.pk}&columns=oxygen_mg_l'
        with mock.patch.object(read.Context, '_served', wraps=read.Context._served) as served:
            self.client.get(url)
        self.assertLessEqual(served.call_count, 2)                    # the read, and the assumed salinity: once each


class ClockToleranceTests(SimpleTestCase):
    """A value measured after the sample's moment stands for the water then only within the clock tolerance (`fresh_at`,
    freshness.tolerance: one moment for two clocks, P4), and the tolerance is real time: a moment typed in the hour the
    clocks go back in Oslo (31.10.2027, 03:00 → 02:00) is never moved an hour on the wall (review 2 of core-fixes-2, L2)."""

    def test_a_value_measured_after_the_tolerance_is_not_taken_in_the_hour_the_clocks_go_back(self):
        moment = datetime(2027, 10, 31, 2, 58, tzinfo=ZoneInfo('Europe/Oslo'))     # its first pass: 00:58 UTC

        def measured(hour, minute):
            return SimpleNamespace(at=datetime(2027, 10, 31, hour, minute, tzinfo=UTC), fresh=lambda at: True)
        with mock.patch.object(freshness, 'tolerance', return_value=timedelta(minutes=5)):
            self.assertTrue(read.fresh_at(measured(1, 3), moment))                   # 5 minutes after: within
            self.assertFalse(read.fresh_at(measured(1, 4), moment))                  # 6 minutes after
            self.assertFalse(read.fresh_at(measured(1, 30), moment))     # 32 minutes (the wall said 03:03: 02:03 UTC)
