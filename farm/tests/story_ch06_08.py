"""Chapters 6 to 8 of the behaviour catalogue's story (docs/behaviour/06-protocols-profiles-fasting.md, 07-batches-stock.md,
08-feeding.md), on top of chapters 0 to 5 (farm.tests.story_ch04_05.StoreStory): the tables a ration is read from (a
feeding protocol and its table, a temperature profile, the fasting rules, where each applies); then the fish (stocking,
mortality, weighing, transfer, cull, grading, the book worked out on read, voids); then the feeding (records, the meal
board's ration, the estimate between weighings, the acknowledgement, the store's draw). Every step goes through the real
pages; every number is worked out by hand beside it."""
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse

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
        pass

    # =====================================================================================================================
    # Chapter 8: feeding
    # =====================================================================================================================
    def chapter_08(self):
        pass
