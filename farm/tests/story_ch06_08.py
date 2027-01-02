"""Chapters 6 to 8 of the behaviour catalogue's story (docs/behaviour/06-protocols-profiles-fasting.md, 07-batches-stock.md,
08-feeding.md), on top of chapters 0 to 5 (farm.tests.story_ch04_05.StoreStory): the tables a ration is read from (a
feeding protocol and its table, a temperature profile, the fasting rules, where each applies); then the fish (stocking,
mortality, weighing, transfer, cull, grading, the book worked out on read, voids); then the feeding (records, the meal
board's ration, the estimate between weighings, the acknowledgement, the store's draw). Every step goes through the real
pages; every number is worked out by hand beside it."""
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse

from core.tests_e2e_story import form_on

from .story_ch02_03 import _saved
from .story_ch04_05 import StoreStory, _sent

UTC = dt_timezone.utc
D = Decimal


class FeedingStory(StoreStory):
    """The story through chapter 8: chapters 0 to 5 (StoreStory), then the feeding tables, the fish and their feeding."""

    # =====================================================================================================================
    # Chapter 6: feeding protocols and their tables, temperature profiles, fasting (handling) rules, assignments
    # =====================================================================================================================
    def chapter_06(self):
        t, f = self.test, self.facts
        admin, lead_browser, salmon, grower, tank = f['admin'], f['lead_browser'], f['salmon'], f['grower'], f['tank']
        from core.models import AuditLog
        from farm.models import FeedingProtocol, HandlingRule, ProtocolAssignment, TemperatureProfile
        from farm.tests.helpers import rows_data
        from farm.tests.test_protocols import table_data

        # Saturday 21.11, 08:00 UTC (09:00 in Oslo).
        self.travel(datetime(2026, 11, 21, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)

        # 6.1 A feeding protocol, made as a draft on its form as the page draws it: Atlantic salmon, expected FCR 1.10, 5 %
        # of the feed uneaten; a new protocol is smooth between its bands (FCR, uneaten share, SFR).
        create = reverse('farm:feedingprotocol_create')
        data = _sent(admin.get(create), 'name')
        t.assertEqual(data['status'], 'draft')                    # a new protocol is offered Draft only
        _saved(t, admin.post(create, {**data, 'name': 'Test grow-out', 'species': str(salmon.pk), 'expected_fcr': '1.10',
                                      'uneaten_pct': '5'}))
        protocol = FeedingProtocol.objects.get(name='Test grow-out')
        t.assertEqual((protocol.status, protocol.expected_fcr, protocol.uneaten_pct, protocol.fcr_between,
                       protocol.uneaten_between, protocol.sfr_between),
                      ('draft', D('1.10'), D('5.0'), 'smooth', 'smooth', 'smooth'))
        edit = reverse('farm:feedingprotocol_edit', args=[protocol.pk])
        # active needs a table first
        refused = admin.post(edit, {**_sent(admin.get(edit), 'name'), 'status': 'active'})
        t.assertEqual(refused.context['form'].errors['status'],
                      ['Fill in its feeding table first: a protocol without one cannot be active.'])
        # The table: two temperature columns, 8 and 12 °C; two bands that meet at 100 g. Refused first: one column (the
        # SFR is read between two, never outside them); bands that do not meet.
        table = reverse('farm:feedingprotocol_table', args=[protocol.pk])
        band_1 = {'min_weight_g': '50', 'max_weight_g': '100', 'feed': str(grower.pk), 'meals_per_day': '4',
                  'expected_fcr': '1.00', 'sfr_80': '1.2', 'sfr_120': '1.6'}
        band_2 = {'min_weight_g': '100', 'max_weight_g': '200', 'feed': str(grower.pk), 'meals_per_day': '3',
                  'expected_fcr': '', 'sfr_80': '1.0', 'sfr_120': '1.4'}
        one = admin.post(table, table_data(protocol.version, '12', [{**band_1, 'sfr_80': ''}]))
        t.assertEqual(one.context['table_form'].errors['temperatures'],
                      ['Give at least two temperature columns: the SFR is read between them, never outside them.'])
        gap = admin.post(table, table_data(protocol.version, '8 12', [band_1, {**band_2, 'min_weight_g': '110'}]))
        t.assertEqual(gap.context['bands'].non_form_errors(),
                      ['The bands must meet: one starts at 110 g, the band before it ends at 100 g.'])
        # the same refusal in the deputy's Turkish writes a weight with a decimal as the pages' band ranges do, 62,50 (6-G7)
        turkish = f['deputy'].post(table, table_data(protocol.version, '8 12', [{**band_1, 'max_weight_g': '62.5'},
                                                                               {**band_2, 'min_weight_g': '70'}]))
        t.assertContains(turkish, 'biri 70 g’dan başlıyor, ondan önceki 62,50 g’da bitiyor.', status_code=422)
        t.assertFalse(protocol.bands.exists())
        _saved(t, admin.post(table, table_data(protocol.version, '8 12', [band_1, band_2])))
        t.assertEqual([(band.min_weight_g, band.max_weight_g, band.meals_per_day, band.expected_fcr,
                        [(rate.temperature_c, rate.sfr_pct) for rate in band.rates.all()])
                       for band in protocol.bands.order_by('min_weight_g')],
                      [(D(50), D(100), 4, D('1.00'), [(D('8.0'), D('1.200')), (D('12.0'), D('1.600'))]),
                       (D(100), D(200), 3, None, [(D('8.0'), D('1.000')), (D('12.0'), D('1.400'))])])
        # the table is one change of the protocol in the log, a line a band (the band's own FCR when it has one)
        t.assertEqual(self.entries('feeding protocol', AuditLog.Action.UPDATE, entity_id=str(protocol.pk)).get()
                      .changes['Feeding table'],
                      [None, '50–100 g: TG-3, 4 meals, FCR 1; 8 °C 1.2 %, 12 °C 1.6 %\n'
                             '100–200 g: TG-3, 3 meals; 8 °C 1 %, 12 °C 1.4 %'])
        _saved(t, admin.post(edit, {**_sent(admin.get(edit), 'name'), 'status': 'active'}))
        protocol.refresh_from_db()
        t.assertEqual(protocol.status, 'active')
        # Duplicate: a draft copy with the whole table
        admin.post(reverse('farm:feedingprotocol_duplicate', args=[protocol.pk]))
        copy = FeedingProtocol.objects.get(name='Test grow-out (copy)')
        t.assertEqual((copy.status, copy.bands.count()), ('draft', 2))
        t.assertEqual(lead_browser.get(create).status_code, 403)          # the lead: no right on the protocols

        # 6.2 A temperature profile: the water over the fish's weight, 50 g → 10 °C and 150 g → 14 °C, smooth between.
        _saved(t, admin.post(reverse('farm:temperatureprofile_create'), {
            **_sent(admin.get(reverse('farm:temperatureprofile_create')), 'name'), 'name': 'Test salmon water',
            'species': str(salmon.pk)}))
        profile = TemperatureProfile.objects.get(name='Test salmon water')
        _saved(t, admin.post(reverse('farm:temperatureprofile_points', args=[profile.pk]), rows_data('points', [
            {'weight_g': '50', 'temperature_c': '10'}, {'weight_g': '150', 'temperature_c': '14'}], record=profile)))
        profile_edit = reverse('farm:temperatureprofile_edit', args=[profile.pk])
        _saved(t, admin.post(profile_edit, {**_sent(admin.get(profile_edit), 'name'), 'status': 'active'}))
        profile.refresh_from_db()
        t.assertEqual((profile.status, profile.temperature_between,
                       [(point.weight_g, point.temperature_c) for point in profile.points.order_by('weight_g')]),
                      ('active', 'smooth', [(D(50), D('10.0')), (D(150), D('14.0'))]))

        # 6.3 Fasting rules (Setup › Reference data › Handling rules). The platform's four, for every species, to be
        # checked with the farm's vet: harvest 72 h, transport, grading and treatment 24 h. The farm's own for salmon:
        # a harvest after 2 days (48 h); a fast of 31 days is refused (720 h at most).
        t.assertEqual(sorted(HandlingRule.objects.filter(species__isnull=True).values_list('kind', 'min_fasting_hours')),
                      [('grading', 24), ('harvest', 72), ('transport', 24), ('treatment', 24)])
        rule = {'kind': 'harvest', 'species': str(salmon.pk), 'fasting_amount': '2', 'fasting_unit': 'days',
                'min_fasting_degree_days': '', 'note': 'Test vet, November 2026'}
        long = admin.post(reverse('farm:handlingrule_create'), {**rule, 'fasting_amount': '31'})
        t.assertEqual(long.context['form'].errors['fasting_amount'], ['At most 720 hours (30 days).'])
        _saved(t, admin.post(reverse('farm:handlingrule_create'), rule))
        t.assertEqual(HandlingRule.objects.get(kind='harvest', species=salmon).min_fasting_hours, 48)
        twice = admin.post(reverse('farm:handlingrule_create'), {**rule, 'fasting_amount': '60', 'fasting_unit': 'hours'})
        t.assertEqual(twice.context['form'].errors['species'], ['There is already a rule for this handling and species.'])
        # and a transport of salmon after 36 hours (not whole days: kept as hours), longer than the platform's 24 h
        _saved(t, admin.post(reverse('farm:handlingrule_create'), {**rule, 'kind': 'transport', 'fasting_amount': '36',
                                                                    'fasting_unit': 'hours'}))
        t.assertEqual(HandlingRule.objects.get(kind='transport', species=salmon).min_fasting_hours, 36)

        # 6.4 Where each applies: the protocol and the profile to TT-01 from today (a unit's row, before it holds fish).
        for create_name, subject, chosen in (('farm:protocolassignment_create', 'protocol', protocol),
                                             ('farm:temperatureprofileassignment_create', 'profile', profile)):
            page = admin.get(reverse(create_name))
            t.assertNotIn(str(copy.pk), page.content.decode())     # only an active table is offered (the copy is a draft)
            _saved(t, admin.post(reverse(create_name), {**_sent(page, 'valid_from'), subject: str(chosen.pk),
                                                        'units': [str(tank.pk)], 'valid_from': '2026-11-21'}))
        row = ProtocolAssignment.objects.get(unit=tank)
        t.assertEqual((row.protocol, row.batch, row.valid_from, row.valid_until), (protocol, None, date(2026, 11, 21), None))
        # an assigned protocol is fixed: its FCR cannot change (Duplicate it), and retiring it is refused while a row runs
        page = admin.get(edit)
        t.assertTrue(all(page.context['form'].fields[name].disabled for name in ('species', 'expected_fcr', 'uneaten_pct')))
        retired = admin.post(edit, {**_sent(page, 'name'), 'status': 'retired'})
        t.assertEqual(retired.context['form'].errors['status'],
                      ['It is assigned for today or later: end those assignments first.'])

        f.update(protocol=protocol, protocol_copy=copy, profile=profile)

    # =====================================================================================================================
    # Chapter 7: batches and the stock book
    # =====================================================================================================================
    def chapter_07(self):
        t, f = self.test, self.facts
        admin, reader_browser, hall, loop, tank, salmon, tilapia, lumpfish, cage = (
            f['admin'], f['reader_browser'], f['hall'], f['loop'], f['tank'], f['salmon'], f['tilapia'], f['lumpfish'],
            f['cage'])
        from django.contrib.auth.models import Group
        from core.tests_e2e_story import perm_ids
        from farm.models import Batch, StockOperation, Tank
        from farm.stock import read
        from farm.tests.test_tanks import unit_data

        def dialog(unit, kind, browser=admin, rows=(), **fields):
            """A stock dialog of `unit` read off its page (the token, the batch, today's date), changed and sent."""
            data = _sent(browser.get(reverse(f'farm:stock_{kind}', args=[unit.pk])), 'token')
            if rows:
                data = {key: value for key, value in data.items() if not key.startswith('rows-')}
                data.update({'rows-TOTAL_FORMS': str(len(rows)), 'rows-INITIAL_FORMS': '0', 'rows-MIN_NUM_FORMS': '1',
                             'rows-MAX_NUM_FORMS': '12'})
                for index, row in enumerate(rows):
                    data.update({f'rows-{index}-{key}': value for key, value in row.items()})
            return browser.post(reverse(f'farm:stock_{kind}', args=[unit.pk]), {**data, **fields})

        def book(*units):
            """{unit code: (fish, kg, average g)} as the Production units page reads them (farm.stock.read.stock_of)."""
            found = read.stock_of(list(units))
            return {unit.code: (found[unit.pk].count, found[unit.pk].biomass_kg, found[unit.pk].avg_weight_g)
                    for unit in units if unit.pk in found}

        # 7.0 Two more units of Test Hall A on Test Loop 1, preparing. TT-02 is small: d = 1 m, π·1²/4 = 0.785398 m²;
        # water 1.0 m → 0.785 m³; 20 kg/m³ → max biomass 15.70 kg. TT-03: d = 2 m, π = 3.141593 m², water 1.2 m → 3.770
        # m³; 50 kg/m³ → 188.50 kg.
        for code, diameter, water, density in (('tt-02', '1', '1.0', '20'), ('tt-03', '2', '1.2', '50')):
            _saved(t, admin.post(reverse('farm:tank_create'), unit_data(
                hall, name=f'Test tank {code[-1]}', code=code, diameter=diameter, depth='1.5', water_depth=water,
                max_density_kg_m3=density, system=str(loop.pk))))
        tt02, tt03 = Tank.objects.get(code='TT-02'), Tank.objects.get(code='TT-03')
        t.assertEqual((tt02.water_volume_m3, tt02.max_biomass_kg, tt03.water_volume_m3, tt03.max_biomass_kg),
                      (D('0.785'), D('15.70'), D('3.770'), D('188.50')))
        # An operator role for the reader (Production units and Feeding records: Read and Create, no Delete).
        admin.post(reverse('core:group_create'), {'name': 'Test operator', 'permissions': perm_ids(
            'farm.view_stockoperation', 'farm.add_stockoperation', 'farm.view_feedingrecord', 'farm.add_feedingrecord')})
        edit_reader = reverse('core:user_edit', args=[f['reader'].pk])
        data = form_on(admin.get(edit_reader), 'username')
        held = data.get('groups', [])
        _saved(t, admin.post(edit_reader, {**data, 'groups': [*(held if isinstance(held, list) else [held]),
                                                              Group.objects.get(name='Test operator').pk]}))

        # 7.1 Monday 23.11 (D0), 08:00 UTC: a new batch of 1000 salmon at 50 g into TT-01, from the own hatchery.
        self.travel(datetime(2026, 11, 23, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        new_batch = reverse('farm:stock_input')

        def stocking(unit, browser=admin, **fields):
            data = _sent(browser.get(new_batch, {'unit': unit.pk}), 'token')
            return browser.post(new_batch, {**data, 'species': str(salmon.pk), 'input_stage': 'fingerlings',
                                            'count': '1000', 'avg_weight_g': '50', 'origin': 'own_hatchery',
                                            'medicine_before': 'none',
                                            'units-0-unit': str(unit.pk), 'units-0-count': '1000', **fields})
        # refused first: a discontinued species (the form offers active and experimental ones only: the promise of
        # chapter 4); a day 60 days back (the window is 45 days, chapter 1)
        tilapia_edit = reverse('farm:species_edit', args=[tilapia.pk])
        _saved(t, admin.post(tilapia_edit, {**form_on(admin.get(tilapia_edit), 'scientific_name'),
                                            'status': 'discontinued'}))
        t.assertIn('species', stocking(tank, species=str(tilapia.pk)).context['form'].errors)
        old = stocking(tank, input_date='2026-09-24')
        t.assertContains(old, 'Operations can be dated at most 45 days back.', status_code=422)
        _saved(t, stocking(tank, input_date='2026-11-23'))
        batch = Batch.objects.get()
        tank.refresh_from_db()
        t.assertEqual((batch.code, batch.species, tank.status), ('B-2026-001', salmon, 'active'))   # preparing → active
        t.assertEqual(book(tank), {'TT-01': (1000, D(50), D(50))})

        # 7.2 Thursday 26.11 (D3): the operator records 20 dead (disease), no weight: they leave at the share's own
        # average, 980 × 50 g = 49.000 kg, average 50 g. The operator may not void.
        self.travel(datetime(2026, 11, 26, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        _saved(t, dialog(tank, 'mortality', browser=reader_browser, count='20', cause='disease'))
        t.assertEqual(book(tank), {'TT-01': (980, D(49), D(50))})
        mortality = StockOperation.objects.get(kind='mortality')
        t.assertEqual(reader_browser.get(reverse('farm:stock_void', args=[mortality.pk])).status_code, 403)

        # 7.3 Thursday 03.12 (D10): a weighing, 50 fish weighing 3.000 kg together: 3.000 × 1000 ÷ 50 = 60.0000 g; from
        # that day the share is 980 × 60 g = 58.800 kg. The farm has two weight sources (chapter 4), so the dialog asks.
        self.travel(datetime(2026, 12, 3, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        page = admin.get(reverse('farm:stock_weighing', args=[tank.pk]))
        t.assertIn('weight_source', page.context['form'].fields)
        _saved(t, dialog(tank, 'weighing', sample_count='50', sample_weight_kg='3.000', avg_weight_g=''))
        t.assertEqual(book(tank), {'TT-01': (980, D('58.8'), D(60))})

        # 7.4 Friday 04.12 (D11): 300 fish to TT-02. They leave at the source's 60 g: 300 × 60 = 18.000 kg, and arrive with
        # exactly those grams; TT-01 keeps 680 × 60 = 40.800 kg. TT-02 would hold 18.000 kg against its 15.70: asked first.
        self.travel(datetime(2026, 12, 4, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        move = [{'unit': str(tt02.pk), 'count': '300'}]
        asked = dialog(tank, 'transfer', rows=move, reason='density')
        t.assertIn('over_capacity_ack', asked.context['form'].errors)
        t.assertTrue(asked.context['form'].errors['over_capacity_ack'][0].startswith('TT-02 would hold 18 kg on 04.12.2026'))
        _saved(t, dialog(tank, 'transfer', rows=move, reason='density', over_capacity_ack='on'))
        transfer = StockOperation.objects.get(kind='transfer')
        t.assertTrue(transfer.over_capacity_ack)
        t.assertEqual(book(tank, tt02), {'TT-01': (680, D('40.8'), D(60)), 'TT-02': (300, D(18), D(60))})

        # 7.5 Saturday 05.12 (D12): 10 culled in TT-02 for their small size: 290 × 60 = 17.400 kg.
        self.travel(datetime(2026, 12, 5, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        _saved(t, dialog(tt02, 'cull', count='10', reason='small_size', method='blow_bled'))
        t.assertEqual(book(tt02), {'TT-02': (290, D('17.4'), D(60))})

        # 7.6 Monday 07.12 (D14): a grading of TT-01: 200 fish of 75 g to TT-03 (200 × 75 = 15.000 kg); the 480 that stay
        # are weighed at 55 g, which sets TT-01 to 480 × 55 = 26.400 kg (a grading weighs the whole lot, it does not
        # conserve the grams). Without the remainder's weight: refused.
        self.travel(datetime(2026, 12, 7, 8, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        classes = [{'unit': str(tt03.pk), 'count': '200', 'avg_weight_g': '75', 'size_class': 'Large'}]
        unweighed = dialog(tank, 'grading', rows=classes, remainder_avg_weight_g='')
        t.assertContains(unweighed, '480 fish stay in TT-01: weigh them too.', status_code=422)
        _saved(t, dialog(tank, 'grading', rows=classes, remainder_avg_weight_g='55'))
        tt03.refresh_from_db()
        t.assertEqual(book(tank, tt02, tt03), {'TT-01': (480, D('26.4'), D(55)), 'TT-02': (290, D('17.4'), D(60)),
                                               'TT-03': (200, D(15), D(75))})
        t.assertEqual(tt03.status, 'active')
        # The batch: 480 + 290 + 200 = 970 = 1000 − 20 − 10 fish; 26.4 + 17.4 + 15.0 = 58.8 kg.
        # TT-01: density 26.400 ÷ 15.080 = 1.7507 kg/m³; capacity 100 × 26.400 ÷ 754 = 3.501 %; survival over its stay
        # 100 × (1 − 20 ÷ 1000) = 98 %. TT-02: 100 % over its stay (a cull is no death), losses 10; the batch's own since
        # its stocking (7-G2), the same in both: 100 × (1 − 20 ÷ 1000) = 98 %. TT-02's drawer says both, each named.
        stock = read.stock_of([tank, tt02])
        t.assertEqual((round(stock[tank.pk].density, 4), round(stock[tank.pk].capacity, 2), stock[tank.pk].survival,
                       stock[tt02.pk].survival, stock[tt02.pk].losses),
                      (D('1.7507'), D('3.50'), D(98), D(100), 10))
        t.assertEqual((stock[tank.pk].one_batch.batch_survival, stock[tt02.pk].one_batch.batch_survival), (D(98), D(98)))
        drawer = admin.get(reverse('farm:production_units'), {'unit': tt02.pk, 'ui': 'classic'})
        t.assertContains(drawer, 'Survival here')
        t.assertContains(drawer, '<dd>98.0 %</dd>', html=True)
        # TT-02's fish were moved there after the weighing of 03.12: their average is that weighing's (7-G3)
        t.assertContains(drawer, 'weighed 03.12.2026')

        # 7.7 Refusals by the whole timeline: 1000 dead in TT-02 (it holds 290); a weighing of TT-03 dated 05.12, before
        # its fish came on 07.12; a new batch of 120 g into TT-01 beside its 55 g fish (120 ÷ 55 = 2.18, above the
        # salmon's limit of 2: chapter 4) is asked first.
        many = dialog(tt02, 'mortality', count='1000', cause='disease')
        t.assertContains(many, 'Only 290 fish of B-2026-001 are in TT-02 on 07.12.2026.', status_code=422)
        early = dialog(tt03, 'weighing', date='2026-12-05', sample_count='', sample_weight_kg='', avg_weight_g='70')
        t.assertContains(early, 'No fish of B-2026-001 are in TT-03 on 05.12.2026 to weigh.', status_code=422)
        mixed = stocking(tank, avg_weight_g='120', input_date='2026-12-07')
        t.assertIn('size_mix_ack', mixed.context['form'].errors)
        t.assertEqual(Batch.objects.count(), 1)

        # 7.8 Voids. The transfer cannot go while the cull needs its fish in TT-02; the cull is voided (the wrong unit):
        # TT-02 holds its 300 fish again, 18.000 kg.
        refused = admin.post(reverse('farm:stock_void', args=[transfer.pk]), {'reason': 'Test: typed twice'})
        t.assertContains(refused, 'The cull of 05.12.2026 in TT-02 would be left without its fish: only 0 fish of '
                                  'B-2026-001 would be there that day. Void that operation first, or correct this one.',
                         status_code=422)
        cull = StockOperation.objects.get(kind='cull')
        # The 10 fish it brings back leave TT-02 at 18 kg, above its 15.70: a void asks what an arrival asks of the fish it
        # brings back (7-G10), however over the unit was without it (290 × 60 g = 17.4 kg), at the cull's own day.
        void = reverse('farm:stock_void', args=[cull.pk])
        asked = admin.post(void, {'reason': 'Test: the wrong unit'})
        t.assertEqual(asked.status_code, 422)
        t.assertTrue(asked.context['form'].errors['over_capacity_ack'][0].startswith('TT-02 would hold 18 kg on 05.12.2026'))
        t.assertTrue(StockOperation.objects.filter(pk=cull.pk).exists())
        _saved(t, admin.post(void, {'reason': 'Test: the wrong unit', 'over_capacity_ack': 'on'}))
        t.assertFalse(StockOperation.objects.filter(pk=cull.pk).exists())
        t.assertEqual(book(tt02), {'TT-02': (300, D(18), D(60))})

        # 7.9 Two clocks: at 16:30 UTC on 07.12 it is 08.12 in Tokyo. Lumpfish (a cleaner fish, farmed) stocked into the
        # sea cage TC-01 dated 08.12 are taken (the cage's site is on 08.12); the same day is the future for North's
        # TT-03.
        self.travel(datetime(2026, 12, 7, 16, 30, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)
        _saved(t, stocking(cage, species=str(lumpfish.pk), provenance='farmed', count='500', avg_weight_g='30',
                           input_date='2026-12-08', **{'units-0-count': '500'}))
        t.assertEqual(Batch.objects.get(species=lumpfish).input_date, date(2026, 12, 8))
        future = stocking(tt03, input_date='2026-12-08')
        t.assertContains(future, 'The date cannot be in the future.', status_code=422)

        f.update(batch=batch, tt02=tt02, tt03=tt03, operator_browser=reader_browser)

    # =====================================================================================================================
    # Chapter 8: feeding
    # =====================================================================================================================
    def chapter_08(self):
        t, f = self.test, self.facts
        admin, operator, tank, tt02, tt03, batch, protocol = (f['admin'], f['operator_browser'], f['tank'], f['tt02'],
                                                             f['tt03'], f['batch'], f['protocol'])
        from farm.models import FeedingRecord, ProtocolAssignment
        from inventory import read as store_read
        from inventory.models import InventoryLot

        def board(unit):
            """The meal board's line of `unit` (its first batch's share) and the board."""
            response = admin.get(reverse('farm:meal_board'))
            row = next(row for row in response.context['rows'] if row['unit'] == unit)
            return response, row, row['lines'][0]['share']

        # Tuesday 08.12, 07:00 UTC (08:00 in Oslo).
        self.travel(datetime(2026, 12, 8, 7, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (7-G9)

        # 8.1 The protocol for the whole batch B-2026-001 from today: the batch's fish in TT-02 and TT-03 are fed by it, those
        # in TT-01 by TT-01's own row (the most specific row wins: the batch in the unit, else the unit's, else the
        # batch's).
        create = reverse('farm:protocolassignment_create')
        _saved(t, admin.post(create, {**_sent(admin.get(create), 'valid_from'), 'protocol': str(protocol.pk),
                                      'batch': str(batch.pk), 'valid_from': '2026-12-08'}))
        t.assertEqual(ProtocolAssignment.objects.filter(batch=batch, unit__isnull=True).count(), 1)

        # 8.2 TT-01's ration. The estimate starts at the grading's remainder, 55 g (480 fish, 26.4 kg). No water is
        # measured, so the temperature profile in force is read at that weight: 10 + (14 − 10) × (55 − 50) ÷ (150 − 50) =
        # 10.2 °C. 55 g is below the first band's middle (75 g), so the smooth table reads that band: SFR 1.2 + (1.6 − 1.2)
        # × (10.2 − 8) ÷ (12 − 8) = 1.42 % a day. Ration 26.4 kg × 1.42 % = 0.37488 kg, 4 meals of 0.09372 kg.
        _response, _row, share = board(tank)
        t.assertEqual((share.end_g, share.ration_kg, share.next_meal_kg, share.end.protocol, share.end.scope),
                      (D(55), D('0.37488'), D('0.09372'), protocol, 'unit'))
        # TT-02's, by the batch's row: 300 fish at 60 g = 18 kg; no profile there and no water, so the species' optimum
        # temperature (12 °C, chapter 4), a stand-in: SFR 1.6 % (the 12 °C column), 0.288 kg, 4 meals of 0.072 kg.
        _response, _row, share = board(tt02)
        t.assertEqual((share.ration_kg, share.next_meal_kg, share.end.scope), (D('0.288'), D('0.072'), 'batch'))

        # 8.3 The operator records TT-01's next meal from the board: the dialog is filled with it (0.094 kg, rounded to the
        # gram), one meal, the band's feed. Credited in full (under the day's ration), it grows the fish by 0.094 × (1 −
        # 5 % uneaten) ÷ FCR 1.00 = 0.0893 kg: the estimate is (26 400 + 89.3) g ÷ 480 = 55.18604 g.
        _response, row, _share = board(tank)
        page = operator.get(row['record_url'])
        t.assertEqual((page.context['form'].initial['amount_kg'], page.context['form'].initial['meals']), (D('0.094'), 1))
        _saved(t, operator.post(row['record_url'], _sent(page, 'amount_kg')))
        record = FeedingRecord.objects.get(unit=tank)
        t.assertEqual((record.amount_kg, record.meals, record.feed, record.date), (D('0.094'), 1, f['grower'],
                                                                                  date(2026, 12, 8)))
        _response, _row, share = board(tank)
        t.assertEqual(share.end_g, (D(26400) + D('89.3')) / 480)

        # 8.4 3 kg more on TT-01 today is above 10 % of its fish a day: 3.094 kg against the 26.4 kg estimated at the start of
        # the day (8-G2: the estimate, not the book; here the same, the grading's remainder of yesterday, nothing fed since
        # until today), 11.7 %: asked first, not saved.
        high = admin.post(row['record_url'], {**_sent(admin.get(row['record_url']), 'amount_kg'), 'amount_kg': '3',
                                              'meals': ''})
        t.assertIn('is 11.7 % of the 26.4 kg estimated in TT-01 at the start of that day',
                   high.context['form'].errors['high_rate_ack'][0])
        t.assertEqual(FeedingRecord.objects.filter(unit=tank).count(), 1)

        # 8.5 The store draws the feeding from North's lots, the earliest expiry first among those not expired: L-2612 in
        # the silo (20.12.2026), not the expired L-2599 nor L-2611 (2027). North holds 2090 − 0.094 = 2089.906 kg; fed this
        # week 0.094 kg, its first feeding there today; days of cover 2089.906 ÷ (0.094 ÷ 1) = 22 233.0.
        north_tg3 = next(row for row in store_read.overview().site_items if row.site == f['north'])
        t.assertEqual((north_tg3.on_hand, north_tg3.fed_week, round(north_tg3.cover_days, 1)),
                      (D('2089.906'), D('0.094'), D('22233.0')))
        _lines, fed = store_read.lot_trace(InventoryLot.objects.get(number='L-2612'))
        t.assertEqual([(day, location.code, kilos) for day, location, kilos in fed],
                      [(date(2026, 12, 8), 'TSI-1', D('0.094'))])

        # 8.6 A fast that starts inside a day (the owner's decision of 2026-12-06): a transport of TT-02's fish to TT-03
        # planned on Thursday 10.12, under the salmon's 36 h transport rule (chapter 6), starts its fast at 10.12 00:00 −
        # 36 h = 08.12 12:00. Today is fed until then: 12 of its 24 hours, half the ration, 0.288 ÷ 2 = 0.144 kg.
        plan = reverse('farm:handlingplanitem_create')
        _saved(t, admin.post(plan, {**_sent(admin.get(plan), 'date'), 'kind': 'transport', 'date': '2026-12-10',
                                    'unit': str(tt02.pk), 'batch': str(batch.pk), 'destination_unit': str(tt03.pk)}))
        response, _row, share = board(tt02)
        t.assertEqual(share.ration_kg, D('0.144'))
        t.assertContains(response, 'Feed until 12:00')
        # Record meal on TT-02 fills in the next meal, 0.144 ÷ 4 meals = 0.036 kg, timed now (08:00 on North's clock). The
        # fast is counted from the last meal, so a feeding of this day without its time is refused and nothing is kept;
        # timed 08:00, before the 12:00 start, it is taken.
        _response, row, _share = board(tt02)
        page = admin.get(row['record_url'])
        t.assertEqual((page.context['form'].initial['amount_kg'], page.context['form'].initial['time'].isoformat()),
                      (D('0.036'), '08:00:00'))
        untimed = admin.post(row['record_url'], {**_sent(page, 'amount_kg'), 'time': ''})
        t.assertEqual(untimed.status_code, 422)
        t.assertEqual(untimed.context['form'].errors['time'],
                      ['Record the time of the last meal: feeding must stop at 12:00.'])
        t.assertFalse(FeedingRecord.objects.filter(unit=tt02).exists())
        _saved(t, admin.post(row['record_url'], _sent(page, 'amount_kg')))
        t.assertEqual([(fed.amount_kg, fed.time.isoformat()) for fed in FeedingRecord.objects.filter(unit=tt02)],
                      [(D('0.036'), '08:00:00')])

        f.update(feeding=record)
