"""Chapters 9 and 10 of the behaviour catalogue's story (docs/behaviour/09-water-chemistry.md, 10-health.md), on top of
chapters 0 to 8 (farm.tests.story_ch06_08.FeedingStory): the water the fish are in (samples at a sampling point, a round,
a void and its correction, the values judged against the fish's limits, how long a value counts, the temperature a
ration is read at); then their health. Every step goes through the real pages; every number is worked out by hand beside
it."""
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse

from .story_ch02_03 import _saved
from .story_ch04_05 import _sent
from .story_ch06_08 import FeedingStory

UTC = dt_timezone.utc
D = Decimal


class WaterHealthStory(FeedingStory):
    """The story through chapter 10: chapters 0 to 8 (FeedingStory), then the water and the fish's health."""

    def board(self, unit):
        """The meal board's line of `unit` (its first batch's share) and the board, as the owner reads it."""
        response = self.facts['admin'].get(reverse('farm:meal_board'))
        row = next(row for row in response.context['rows'] if row['unit'] == unit)
        return response, row, row['lines'][0]['share']

    # =====================================================================================================================
    # Chapter 9: water chemistry: samples, a round, a void, the values judged, freshness, the ration's temperature
    # =====================================================================================================================
    def chapter_09(self):
        t, f = self.test, self.facts
        admin, tank, tt02, tt03 = f['admin'], f['tank'], f['tt02'], f['tt03']
        from core.models import AuditLog
        from farm.models import SamplingPoint, WaterMeasurement

        # Wednesday 09.12, 07:00 UTC (08:00 in Oslo). Nothing fed yet today; TT-02 fasts the whole day for its transport
        # on 10.12 (chapter 8).
        self.travel(datetime(2026, 12, 9, 7, 0, tzinfo=UTC))
        middle = SamplingPoint.objects.get(unit=tank, kind='middle')
        water = reverse('farm:water')

        # 9.1 Nothing measured yet. A unit that holds fish with no fresh oxygen is critical (owner decision of 2026-11-23):
        # TT-01, TT-02, TT-03 and the sea cage TC-01 with its lumpfish, four points. TT-01's ration is read at its
        # temperature profile, at its
        # estimate after chapter 8's one meal, (26 400 + 89.3) g ÷ 480 = 55.18604 g: 10 + (14 − 10) × (55.18604 − 50) ÷
        # (150 − 50) = 10.2074416 °C. TT-03's, with no profile and no water, at the species' optimum, a stand-in: 200 fish
        # at 75 g = 15 kg × 1.6 % (the 12 °C column) = 0.240 kg.
        page = admin.get(water)
        t.assertEqual((page.context['critical_count'], page.context['warning_count']), (4, 0))
        row = next(row for row in page.context['rows'] if row['point'] == middle)
        t.assertEqual((row['water'].point_status, row['water'].holds_fish), ('critical', True))
        t.assertIsNone(row['water'].silent_oxygen.reading)
        _response, _row, share = self.board(tank)
        t.assertEqual(share.end.temperature_said, 'at 10.2 °C, temperature profile Test salmon water')
        _response, _row, share = self.board(tt03)
        t.assertEqual((share.ration_kg, share.end.temperature_said), (D('0.24'), 'at 12.0 °C, species optimum'))

        # 9.2 Record water sample from TT-01's drawer: the dialog opens at its middle point, now on Oslo's clock. Refused
        # first, nothing written: no value at all; a temperature outside −3 to 40 °C; an oxygen with three decimals; an
        # hour ahead of now; 46 days back (the window is 45, chapter 1).
        record = f"{reverse('farm:water_record')}?unit={tank.pk}"
        page = admin.get(record)
        t.assertEqual(page.context['form']['point'].value(), str(middle.pk))
        sample = _sent(page, 'measured_at')
        t.assertEqual(sample['measured_at'][-5:], '08:00')

        def refused(**fields):
            response = admin.post(record, {**sample, **fields})
            t.assertEqual(response.status_code, 422)
            return response.context['form'].errors

        t.assertEqual(refused()['__all__'], ['Enter at least one value.'])
        t.assertIn('temperature_c', refused(temperature_c='41'))
        t.assertIn('oxygen_mg_l', refused(oxygen_mg_l='6.505'))
        t.assertEqual(refused(temperature_c='11', measured_at='2026-12-09 09:00')['measured_at'],
                      ['The time cannot be in the future.'])
        t.assertTrue(refused(temperature_c='11', measured_at='2026-10-24 08:00')['measured_at'][0].startswith(
            'Samples can be dated at most 45 days back.'))
        t.assertFalse(WaterMeasurement.objects.exists())
        # 11.0 °C and 6.50 mg/L of oxygen: taken. The oxygen needs a temperature and a salinity to be worked out in its
        # other unit: the temperature is the sample's own, the salinity fresh water's 0 (every unit of the loop is fresh
        # water, no salt added).
        _saved(t, admin.post(record, {**sample, 'temperature_c': '11.0', 'oxygen_mg_l': '6.50'}))
        first = WaterMeasurement.objects.get()
        t.assertEqual((first.point, first.temperature_c, first.oxygen_mg_l, first.source),
                      (middle, D('11.0'), D('6.50'), 'manual'))
        logged = self.entries('water sample', AuditLog.Action.CREATE, entity_id=str(first.pk)).get()
        t.assertEqual(logged.changes['Measured at'], [None, '2026-12-09T08:00:00+01:00'])
        t.assertEqual((logged.changes['Temperature (°C)'], logged.changes['Dissolved oxygen (mg/L O₂)']),
                      ([None, '11.0'], [None, '6.50']))

        # 9.3 Judged on read against the salmon's oxygen limits (chapter 4: critical below 5, warning below 7): 6.50 is a
        # warning, and TT-01 is no longer silent: three points critical, one warning. The ration now reads the measured temperature, not the profile's: at 55.18604 g the smooth table
        # reads the first band (below its middle, 75 g): SFR 1.2 + (1.6 − 1.2) × (11.0 − 8) ÷ (12 − 8) = 1.5 % a day;
        # biomass 26.4893 kg (the estimate), ration 26.4893 × 1.5 % = 0.3973395 kg, 4 meals of 0.099334875 kg.
        page = admin.get(water)
        t.assertEqual((page.context['critical_count'], page.context['warning_count']), (3, 1))
        row = next(row for row in page.context['rows'] if row['point'] == middle)
        t.assertEqual(row['water'].get('oxygen_mg_l').status, 'warning')
        _response, row, share = self.board(tank)
        t.assertEqual((share.ration_kg, share.next_meal_kg, share.end.temperature_said),
                      (D('0.3973395'), D('0.099334875'), 'at 11.0 °C, measured'))
        t.assertTrue(row['temperature'].fresh)
        t.assertContains(admin.get(reverse('farm:tank_water', args=[tank.pk]), follow=True), '6.50')

        # 9.4 The hall's morning round (temperature and oxygen, the middle point of each unit and the loop): TT-02 at
        # 10.5 °C and 7.20 mg/L, TT-03 at 10.8 °C and 4.80 mg/L; the other rows left empty are skipped. TT-03's 4.80 is
        # critical (below 5); TT-02's 7.20 is OK; TC-01 is still silent. Its ration now reads 10.8 °C, measured: 75 g is the first band's middle, SFR 1.2 + 0.4 ×
        # (10.8 − 8) ÷ 4 = 1.48 %, 15 kg × 1.48 % = 0.222 kg.
        round_url = f"{reverse('farm:water_round')}?site={f['north'].pk}&production_department={f['hall'].pk}"
        page = admin.get(round_url)
        rows = {row.point.owner: row.prefix for row in page.context['rows']}
        t.assertIn(tank, rows)
        sent = {**_sent(page, 'measured_at'),
                f'{rows[tt02]}-temperature_c': '10.5', f'{rows[tt02]}-oxygen_mg_l': '7.20',
                f'{rows[tt03]}-temperature_c': '10.8', f'{rows[tt03]}-oxygen_mg_l': '4.80'}
        _saved(t, admin.post(round_url, sent))
        t.assertEqual(WaterMeasurement.objects.count(), 3)
        page = admin.get(water)
        t.assertEqual((page.context['critical_count'], page.context['warning_count']), (2, 1))
        _response, _row, share = self.board(tt03)
        t.assertEqual((share.ration_kg, share.end.temperature_said), (D('0.222'), 'at 10.8 °C, measured'))

        # 9.5 TT-03's 4.80 was typed for 8.40: voided (a reason is asked first), and the value recorded again. A sample
        # is never edited. TT-03 is OK again; TC-01 stays critical, silent.
        wrong = WaterMeasurement.objects.get(point__unit=tt03)
        void = reverse('farm:water_void', args=[wrong.pk])
        t.assertIn('reason', admin.post(void, {'reason': ''}).context['form'].errors)
        _saved(t, admin.post(void, {'reason': 'Test: 8.40 typed as 4.80'}))
        t.assertTrue(WaterMeasurement.all_objects.get(pk=wrong.pk).is_deleted)
        t.assertEqual(self.entries('water sample', AuditLog.Action.VOID, entity_id=str(wrong.pk)).get().changes,
                      {'Reason for voiding': [None, 'Test: 8.40 typed as 4.80']})
        again = f"{reverse('farm:water_record')}?unit={tt03.pk}"
        _saved(t, admin.post(again, {**_sent(admin.get(again), 'measured_at'), 'temperature_c': '10.8',
                                     'oxygen_mg_l': '8.40'}))
        page = admin.get(water)
        t.assertEqual((page.context['critical_count'], page.context['warning_count']), (1, 1))

        # 9.6 Rights: the operator's role (chapter 7: Production units and Feeding records) does not reach the water.
        t.assertEqual(f['operator_browser'].get(water).status_code, 403)

        # 9.7 Friday 11.12, 07:00 UTC: nothing measured since. The temperature is fresh for 24 hours, so TT-01's 11.0 °C
        # is two days old; however old, it still gives the ration (owner amendment A11), and the board says so. Nothing
        # was fed at TT-01 since, so the estimate and the ration are those of 9.3.
        self.travel(datetime(2026, 12, 11, 7, 0, tzinfo=UTC))
        _response, row, share = self.board(tank)
        t.assertEqual((share.ration_kg, share.end.temperature_said), (D('0.3973395'), 'at 11.0 °C, measured'))
        t.assertFalse(row['temperature'].fresh)
        t.assertEqual(row['temperature'].warning, 'Based on the temperature from 09.12.2026 08:00 (2 days old)')

        f.update(middle=middle, first_sample=first)
