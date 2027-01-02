"""Chapters 9 and 10 of the behaviour catalogue's story (docs/behaviour/09-water-chemistry.md, 10-health.md), on top of
chapters 0 to 8 (farm.tests.story_ch06_08.FeedingStory): the water the fish are in (samples at a sampling point, a round,
a void and its correction, the values judged against the fish's limits, how long a value counts, the temperature a
ration is read at); then their health. Every step goes through the real pages; every number is worked out by hand beside
it."""
from datetime import date, datetime, timezone as dt_timezone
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
        from farm.water.views import history_url

        # Wednesday 09.12, 07:00 UTC (08:00 in Oslo). Nothing fed yet today; TT-02 fasts the whole day for its transport
        # on 10.12 (chapter 8).
        self.travel(datetime(2026, 12, 9, 7, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        middle = SamplingPoint.objects.get(unit=tank, kind='middle')
        water = reverse('farm:water')

        # 9.1 Nothing measured yet. A unit that holds fish with no fresh oxygen is critical (owner decision of 2026-11-23):
        # TT-01, TT-02, TT-03 and the sea cage TC-01 with its lumpfish, four points. TT-01's ration is read at its
        # temperature profile, at its estimate after chapter 8's one meal, (26 400 + 89.3) g ÷ 480 = 55.18604 g: 10 + (14 −
        # 10) × (55.18604 − 50) ÷ (150 − 50) = 10.2074416 °C. TT-03's, with no profile and no water, at the species'
        # optimum, a stand-in: 200 fish at 75 g = 15 kg × 1.6 % (the 12 °C column) = 0.240 kg.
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
        # Tank › Water is the new look's page; in the classic look its address leads to the unit's history on Water
        # chemistry, which shows the 6.50
        moved = admin.get(reverse('farm:tank_water', args=[tank.pk]))
        t.assertEqual((moved.status_code, moved['Location']), (302, history_url(tank)))
        t.assertContains(admin.get(moved['Location']), '6.50')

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

        # 9.7 Friday 11.12, 07:01 UTC: nothing measured since. The temperature is fresh for 24 hours, so TT-01's 11.0 °C
        # is two days and a minute old (REVIEW-2 NIT 1: past the limit whatever the clock does, never on it; the limit
        # itself is pinned in test_stale_temperature); past the platform's 48 hours it no longer gives the ration while a
        # temperature profile is in force for the fish (8-G10, core-fixes-5: owner amendment A11 narrowed), so TT-01's
        # ration is its profile's again, 10.2 °C at its estimate of 9.3 (nothing was fed since), and the board says why;
        # the Water column still shows the 11.0 °C measured, two days old.
        self.travel(datetime(2026, 12, 11, 7, 1, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        _response, row, share = self.board(tank)
        t.assertEqual((round(share.ration_kg, 7), share.end.temperature_said), (D('0.3763452'), (
            'at 10.2 °C, temperature profile Test salmon water; the measured 11.0 °C of 09.12.2026 08:00 is older than '
            '48 h')))
        t.assertFalse(row['temperature'].fresh)
        t.assertEqual(row['temperature'].warning, 'Based on the temperature from 09.12.2026 08:00 (2 days old)')
        # The oxygen is two days old too, past its 12 hours (and the worked-out %'s 24): every unit with fish is critical
        # again, TT-01, TT-02 and TT-03 with the age of their last oxygen, TC-01 never measured.
        page = admin.get(water)
        t.assertEqual(page.context['critical_count'], 4)
        row = next(row for row in page.context['rows'] if row['point'] == middle)
        t.assertEqual([str(said).replace(' ', ' ') for said in row['water'].why_silent],
                      ['Dissolved oxygen (mg/L O₂): no recent data, 2 days old'])

        f.update(middle=middle, first_sample=first)

    # =====================================================================================================================
    # Chapter 10: health: an event, a treatment and its withdrawal, medicated feed, a sea-lice count
    # =====================================================================================================================
    def chapter_10(self):
        t, f = self.test, self.facts
        admin, deputy, tank, tt03, salmosan = f['admin'], f['deputy'], f['tank'], f['tt03'], f['salmosan']
        from core.models import AuditLog
        from core.tests_e2e_story import flashed, form_on
        from farm.models import Feed, FeedingRecord, HealthEvent, LiceCount, Medicine, MedicineWithdrawal, Treatment
        from farm.templatetags.health import held_until
        from farm.tests.helpers import rows_data
        from farm.tests.test_feeds import feed_data
        from farm.tests.test_health import event_data, medicine_data

        # Still Friday 11.12, 07:01 UTC (08:01 in Oslo), after chapter 9.
        # 10.1 A health event: lice seen on TT-01's fish. Dated tomorrow it is refused; today it is taken. Two people on
        # its form: the deputy adds a recommendation; the owner's save from the form opened before is refused, nothing
        # overwritten.
        create = reverse('farm:healthevent_create')
        event = event_data(f['north'], units=[str(tank.pk)], kind='observation', signs=['reduced_appetite'],
                           findings='Test: lice seen on the fish')
        refused = admin.post(create, {**event, 'date': '2026-12-12'})
        t.assertEqual(refused.context['form'].errors['date'], ['The date cannot be in the future.'])
        _saved(t, admin.post(create, {**event, 'date': '2026-12-11'}))
        observed = HealthEvent.objects.get()
        t.assertEqual((list(observed.units.all()), observed.signs), ([tank], ['reduced_appetite']))
        edit = reverse('farm:healthevent_edit', args=[observed.pk])
        opened = form_on(admin.get(edit), 'findings')
        _saved(t, deputy.post(edit, {**form_on(deputy.get(edit), 'findings'), 'recommendations': 'Test: count them'}))
        observed.refresh_from_db()
        t.assertEqual((observed.recommendations, observed.version), ('Test: count them', 2))
        stale = admin.post(edit, {**opened, 'outcome': 'Test: none'}, follow=True)
        t.assertIn('Someone else changed this health event while you were editing it. The form now shows their version; '
                   'make your changes again.', ' '.join(flashed(stale)))
        observed.refresh_from_db()
        t.assertEqual((observed.recommendations, observed.outcome), ('Test: count them', ''))

        # 10.2 TT-01 is fed its next meal from the board at 08:00: its ration at the profile's 10.2 °C (9.7),
        # 0.3763452 ÷ 4 = 0.0940863, 0.094 kg to the gram.
        _response, row, _share = self.board(tank)
        page = f['operator_browser'].get(row['record_url'])
        _saved(t, f['operator_browser'].post(row['record_url'], _sent(page, 'amount_kg')))
        t.assertEqual(FeedingRecord.objects.filter(unit=tank, date=date(2026, 12, 11)).get().amount_kg, D('0.094'))

        # 10.3 A bath with the salmon's lice medicine (chapter 4: prescription only, 150 degree-days + 12.5 % = 169 for
        # salmon) in TT-01 today, answering the event. Refused first: as medicated feed ("given as bath"). Then the fast
        # before a treatment (24 hours, the seeded rule): fed this morning, no fast at all: asked, and taken once the box
        # carries what was shown. The medicine is prescription only and nobody says who prescribed it, nor the number: asked
        # beside the fast (4-G2), gone past with the same box, and the treatment is marked until it is completed.
        record = f"{reverse('farm:treatment_record')}?unit={tank.pk}"
        page = admin.get(record)
        bath = {**_sent(page, 'start_date'), 'units': [str(tank.pk)], 'method': 'bath', 'medicine': str(salmosan.pk),
                'reason': 'sea_lice', 'bath_minutes': '30', 'health_event': str(observed.pk), 'medicine_source': 'store'}
        t.assertEqual((bath['start_date'], bath['end_date']), ('11.12.2026', '11.12.2026'))
        refused = admin.post(record, {**bath, 'method': 'in_feed'})
        t.assertEqual(refused.context['form'].errors['method'], ['Test Salmosan is given as bath.'])
        asked = admin.post(record, bath)
        t.assertEqual(asked.status_code, 422)
        t.assertEqual(asked.context['form'].errors['handling_ack'], ['Tick the box to go on despite these warnings.'])
        warning = asked.context['form'].handling.messages()[0]
        t.assertTrue(warning.startswith('Fed on the day of the handling itself'), warning)
        t.assertEqual(asked.context['form'].handling.messages()[1:], [
            'Test Salmosan is prescription only, and who prescribed it is not said: the treatment is saved and marked until '
            'it is completed.',
            'Test Salmosan is prescription only, and the prescription’s number is not said: the treatment is saved and '
            'marked until it is completed.',
            'Test Salmosan is prescription only, and the withdrawal on the prescription is not said: only the product’s is counted, '
            'which may be shorter. The treatment is saved and marked until it is completed.'])
        _saved(t, admin.post(record, {**bath, 'handling_ack': asked.context['form'].handling.fingerprint}))
        treatment = Treatment.objects.get()
        t.assertEqual((treatment.medicine, treatment.prescribed_by, treatment.prescription_ref, treatment.vet,
                       treatment.health_event), (salmosan, '', '', None, observed))
        logged = self.entries('treatment', AuditLog.Action.CREATE, entity_id=str(treatment.pk)).get()
        t.assertEqual(logged.severity, 'critical')
        t.assertIn('Handling warnings acknowledged', logged.changes)
        t.assertIn('Paperwork warnings acknowledged', logged.changes)

        # 10.3b Its medicine is from the farm's store (plan/medicine-stock/SPEC.md 4.2): the save went on to Take from the
        # store. Chapter 5's S-2599 expired on 10.12.2026 and is never given; 0.4 kg of S-2611 is taken from TMC-1 on the
        # course's day, and the Treatments list says so (the amount used is what was taken, never typed).
        from inventory.models import InventoryLot, StorageLocation
        cabinet = StorageLocation.objects.get(code='TMC-1')
        s2611, s2599 = (InventoryLot.objects.get(number=number) for number in ('S-2611', 'S-2599'))
        take = reverse('inventory:take', args=[treatment.pk])
        token = str(admin.get(take).context['form'].fields['token'].initial)
        sent = {'token': token, 'date': '2026-12-11', 'quantity': '0.4', 'at': '', 'side': ''}
        refused = admin.post(take, {**sent, 'source': f'{cabinet.pk}:{s2599.pk}'})
        t.assertEqual(refused.context['form'].errors['source'], [
            'Lot S-2599 of Test Salmosan expired on 10.12.2026: an expired medicine is never given. Write it off.'])
        _saved(t, admin.post(take, {**sent, 'source': f'{cabinet.pk}:{s2611.pk}'}))
        said = next(row for row in admin.get(reverse('farm:treatments')).context['rows']
                    if row['treatment'] == treatment)['source']
        t.assertEqual(said, '0.4 kg from the store: lot S-2611 (TMC-1, 11.12.2026)')

        # 10.4 Its withdrawal, worked out on read. It holds the fish it reached: B-2026-001's lot in TT-01, not its fish
        # in TT-02 and TT-03, which left before the course. 169 degree-days from 12.12, the day after its last day. No day
        # ahead is measured, so each is projected at the mean of the batch's measured days: 09.12 alone, the lowest of
        # its three units that day (TT-02's 10.5 °C: a batch in several units takes the coldest). 16 days give 168.0, the
        # 17th 178.5 ≥ 169: reached on 28.12, so harvest from about 29.12.2026.
        listed = admin.get(reverse('farm:treatments'))
        (part,) = next(row for row in listed.context['rows'] if row['treatment'] == treatment)['batches']
        t.assertEqual((part.batch, part.held, part.where), (f['batch'], True, ('TT-01',)))
        t.assertEqual((part.withdrawal.until, held_until(part.withdrawal)),
                      (date(2026, 12, 29), 'until about 28.12.2026 (harvest from about 29.12.2026)'))

        # 10.5 Medicated feed (8-G3). An antibacterial given in feed, withdrawal 10 days for every species, and a
        # medicated feed. Saturday 12.12: TT-03 is fed 0.050 kg of it with no in-feed treatment recorded: taken, with a
        # warning, and TT-03's fish are held with an end unknown.
        self.travel(datetime(2026, 12, 12, 7, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        _saved(t, admin.post(reverse('farm:medicine_create'), medicine_data(
            name='Test Florfenicol', kind='antibacterial', administration='in_feed', active_substance='florfenicol',
            lice_report_code='')))
        florfenicol = Medicine.objects.get(name='Test Florfenicol')
        _saved(t, admin.post(reverse('farm:medicine_withdrawals', args=[florfenicol.pk]), rows_data('withdrawals', [
            {'species': '', 'degree_days': '', 'days': '10', 'basis': 'label', 'safety_margin_pct': '', 'note': ''}], record=florfenicol)))
        _saved(t, admin.post(reverse('farm:feed_create'), feed_data(
            name='Test Medicated 3 mm', code='tm-3', manufacturer=str(f['mill'].pk), feed_type='medicated')))
        medicated = Feed.objects.get(code='TM-3')
        fed = reverse('farm:feeding_record', args=[tt03.pk])
        warned = admin.post(fed, {**_sent(admin.get(fed), 'amount_kg'), 'feed': str(medicated.pk), 'amount_kg': '0.050',
                                  'meals': '1', 'time': '08:00'}, follow=True)
        t.assertIn('No in-feed treatment covers this day: record it under Health › Treatments, or the fish’s withdrawal '
                   'stays unknown.', flashed(warned))
        t.assertTrue(FeedingRecord.objects.filter(unit=tt03, feed=medicated).exists())

        # 10.6 The in-feed treatment that covers it, today in TT-03: its 10 days give an end, harvest from 12.12 + 10 + 1
        # = 23.12.2026, earlier than "unknown": fish held today would be freed sooner, so the withdrawal guard asks first,
        # and the treatment is taken once its box carries what was shown. No fast is asked: medicated feed is the
        # feeding itself.
        record = f"{reverse('farm:treatment_record')}?unit={tt03.pk}"
        in_feed = {**_sent(admin.get(record), 'start_date'), 'units': [str(tt03.pk)], 'method': 'in_feed',
                   'medicine': str(florfenicol.pk), 'reason': 'bacterial', 'medicine_source': 'medicated_feed',
                   'amount_value': '0.05', 'amount_unit': 'KILO', 'prescribed_by': 'Test Vet', 'prescription_ref': 'RX-2',
                   'withdrawal_degree_days': '0'}           # the vet wrote none of their own: the product's counts
        asked = admin.post(record, in_feed)
        t.assertEqual(asked.status_code, 422)
        change = asked.context['form'].withdrawal_change
        (said,) = change.messages()
        t.assertTrue(said.startswith('B-2026-001 in TT-03 is held (') and said.endswith(
            'after this change its withdrawal would end earlier, the fish may go to food from 23.12.2026 instead of an '
            'unknown end.'), said)
        _saved(t, admin.post(record, {**in_feed, 'withdrawal_ack': change.fingerprint}))
        course = Treatment.objects.get(medicine=florfenicol)
        listed = admin.get(reverse('farm:treatments'))
        (part,) = next(row for row in listed.context['rows'] if row['treatment'] == course)['batches']
        t.assertEqual((part.batch, part.held, part.where), (f['batch'], True, ('TT-03',)))
        t.assertEqual((part.withdrawal.until, held_until(part.withdrawal)),
                      (date(2026, 12, 23), 'until 22.12.2026 (harvest from 23.12.2026)'))

        # 10.6b The antibacterial's withdrawal shortened to 8 days (a change of a medicine already given, chapter 4): the
        # course in TT-03 would end on 12.12 + 8 + 1 = 21.12 instead of 23.12, fish held today freed sooner, so the rows
        # are refused until the box carries what was shown; saved, the change is logged as critical.
        rows = reverse('farm:medicine_withdrawals', args=[florfenicol.pk])
        row = {'id': str(MedicineWithdrawal.objects.get(medicine=florfenicol).pk), 'species': '', 'degree_days': '',
               'days': '8', 'basis': 'label', 'safety_margin_pct': '', 'note': ''}
        asked = admin.post(rows, rows_data('withdrawals', [row], initial=1, record=florfenicol))
        t.assertEqual(asked.status_code, 422)
        (said,) = asked.context['withdrawal_change'].messages()
        t.assertTrue(said.endswith('the fish may go to food from 21.12.2026 instead of 23.12.2026.'), said)
        _saved(t, admin.post(rows, {**rows_data('withdrawals', [row], initial=1, record=florfenicol),
                                    'withdrawal_ack': asked.context['withdrawal_change'].fingerprint}))
        t.assertEqual(self.entries('medicine', AuditLog.Action.UPDATE, entity_id=str(florfenicol.pk)).last().severity,
                      'critical')
        listed = admin.get(reverse('farm:treatments'))
        (part,) = next(row for row in listed.context['rows'] if row['treatment'] == course)['batches']
        t.assertEqual(held_until(part.withdrawal), 'until 20.12.2026 (harvest from 21.12.2026)')

        # 10.7 A sea-lice count in TT-01: 20 fish, 3 adult females, 5 mobile, 8 attached. A second count of the same unit
        # and day is refused: a correction is a void and a new count. TT-01 is a freshwater tank on a land site, where
        # sea lice do not live: the count (and 10.3's bath) stand in until salmon are at sea; nothing refuses them, and
        # each says so (10-G5).
        lice = f"{reverse('farm:lice_record')}?unit={tank.pk}"
        count = {'unit': str(tank.pk), 'date': '2026-12-12', 'fish_counted': '20', 'adult_females': '3', 'mobile': '5',
                 'attached': '8'}
        _saved(t, admin.post(lice, {**_sent(admin.get(lice), 'date'), **count}))
        # a new form (its own key): the same form sent twice would be the one count, not a second
        t.assertEqual(admin.post(lice, {**_sent(admin.get(lice), 'date'), **count}).context['form'].errors['date'],
                      ['TT-01 already has a count on 12.12.2026: void it first to correct it.'])
        t.assertEqual(LiceCount.objects.get().adult_females, 3)
        # TT-01's averages per fish: 3 ÷ 20 = 0.15 adult females, 5 ÷ 20 = 0.25 mobile, 8 ÷ 20 = 0.4 attached. North is on
        # land, so they are no weekly average judged by the sea's limit; the page names it, and lists the count.
        page = admin.get(reverse('farm:lice_counts'))
        [row] = page.context['rows']
        t.assertEqual([row['count'].per_fish(stage) for stage in ('adult_females', 'mobile', 'attached')],
                      [D('0.15'), D('0.25'), D('0.4')])
        t.assertEqual((page.context['weeks'], page.context['on_land']), ([], f['north'].name))

        # 10.8 Rights: the operator's role reaches neither the treatments nor the counts.
        for name in ('farm:treatments', 'farm:lice_counts'):
            t.assertEqual(f['operator_browser'].get(reverse(name)).status_code, 403)

        # 10.9 Tuesday 15.12: nothing measured since 09.12. The bath's degree-days now count three past days, 12 to 14.12,
        # at the salmon's assumed water temperature, 4 °C (capped by the coldest day measured before the gap, 10.5 °C: 4
        # stays): 12. The 157 left are projected at 10.5 °C from today: 14 days give 147, the 15th 157.5, reached on
        # 29.12, so the end slips a day: harvest from about 30.12.2026.
        self.travel(datetime(2026, 12, 15, 7, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)

        def bath_end():
            listed = admin.get(reverse('farm:treatments'))
            (part,) = next(row for row in listed.context['rows'] if row['treatment'] == treatment)['batches']
            return held_until(part.withdrawal)

        t.assertEqual(bath_end(), 'until about 29.12.2026 (harvest from about 30.12.2026)')
        # 10.10 The salmon's assumed temperature set to 30 °C: taken for any species from 0 to 40 (4-G7), but a past day
        # counts at most at the cap, 10.5 °C: 3 × 10.5 = 31.5, 137.5 left, 14 days at 10.5 (147), reached on 28.12, harvest
        # from about 29.12 instead of 30.12. Fish held today would go sooner, so the species' form asks first.
        salmon_edit = reverse('farm:species_edit', args=[f['salmon'].pk])
        species = {**form_on(admin.get(salmon_edit), 'scientific_name'), 'withdrawal_temperature_c': '30'}
        asked = admin.post(salmon_edit, species)
        t.assertEqual(asked.status_code, 422)
        (said,) = asked.context['withdrawal_change'].messages()
        t.assertTrue(said.endswith('the fish may go to food from 29.12.2026 instead of 30.12.2026.'), said)
        _saved(t, admin.post(salmon_edit, {**species, 'withdrawal_ack': asked.context['withdrawal_change'].fingerprint}))
        t.assertEqual(bath_end(), 'until about 28.12.2026 (harvest from about 29.12.2026)')

        f.update(event=observed, bath=treatment, florfenicol=florfenicol, medicated=medicated)
