"""Chapters 4 and 5 of the behaviour catalogue's story (docs/behaviour/04-reference-data.md, 05-storage-inventory.md), on
top of chapters 0 to 3 (farm.tests.story_ch02_03.FarmStory): the reference lists the production side picks from (the
suppliers, the species and what the species catalogue fills in, the feeds with their analysis and the fish they suit, the
medicines with their withdrawal per species, the weight sources, the water limits per species and how long a water value
counts as fresh); then the store: its locations and reorder levels, two deliveries, a transfer to the other site, an
issue, a write-off, a return, a count with its variance, a void, and the figures the Storage overview works out. Every
step goes through the real pages; every number is worked out by hand beside it.

What the store's book draws from the feeding records (the days of cover, the feeding beyond the book, first expired first
out) needs fish and feedings: chapter 8 walks it. The store keeps feed only: there is no medicine stock to walk
(docs/behaviour/05-storage-inventory.md, 5-G1)."""
import uuid
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import NoReverseMatch, reverse

from core.tests_e2e_story import flashed, form_on, perm_ids

from .story_ch02_03 import FarmStory, _saved

UTC = dt_timezone.utc
D = Decimal


def _sent(response, field):
    """form_on without the rows of a list's template (`<template data-row-template>`, `__prefix__` in their names),
    which a browser does not send."""
    return {key: value for key, value in form_on(response, field).items() if '__prefix__' not in key}


class StoreStory(FarmStory):
    """The story through chapter 5: chapters 0 to 3 (FarmStory), then the reference data and the store."""

    # =====================================================================================================================
    # Chapter 4: reference data (suppliers, species, feeds, medicines, weight sources, water limits, water freshness)
    # =====================================================================================================================
    def chapter_04(self):
        t, f = self.test, self.facts
        admin, lead_browser, north = f['admin'], f['lead_browser'], f['north']
        from core import audit
        from core.models import AuditLog
        from core.testing import delete_confirmed
        from farm.models import Feed, Medicine, Species, Supplier, WaterFreshness, WaterLimit, WeightSource
        from farm.tests.helpers import contacts_data, rows_data
        from farm.tests.test_feeds import feed_data
        from farm.tests.test_health import medicine_data
        from farm.tests.test_species import species_data
        from farm.tests.test_suppliers import supplier_data
        from farm.water import freshness

        # The next morning: 08:00 UTC on Thursday 19.11 (09:00 in Oslo, 17:00 in Tokyo).
        self.travel(datetime(2026, 11, 19, 8, 0, tzinfo=UTC))
        self.signs_in_again()                      # the night was longer than the 8 hours a session waits (7-G9)

        # 4.1 Suppliers (Production › Setup › Purchasing). The organisation number is kept without its spaces; what it
        # supplies is kept in the categories' order; its own e-mail is private in the activity log (the log never holds
        # the address, only that one was set).
        _saved(t, admin.post(reverse('farm:supplier_create'), supplier_data(
            name='Test Feed Mill AS', code='tfm', organisation_number='923 456 783', supplies=['transport', 'feed'],
            email='test.orders@example.com', sites=[str(north.pk)])))
        mill = Supplier.objects.get(code='TFM')
        t.assertEqual((mill.organisation_number, mill.supplies, list(mill.sites.all())),
                      ('923456783', ['feed', 'transport'], [north]))
        made = self.entries('supplier', AuditLog.Action.CREATE, entity_id=str(mill.pk)).get()
        t.assertEqual(made.changes['Email'], [None, audit.private('test.orders@example.com')])
        t.assertNotIn('test.orders@example.com', str(made.changes))
        # its contact persons, a list of their own on the Contact tab: the log names the person, never the address
        _saved(t, admin.post(reverse('farm:supplier_contacts', args=[mill.pk]), contacts_data([
            {'name': 'Test Kari', 'role': 'Sales', 'email': 'test.kari@example.com', 'phone': '+47 000 00 000',
             'is_primary': True}], record=mill)))
        contacts = self.entries('supplier', AuditLog.Action.UPDATE, entity_id=str(mill.pk)).last().changes['Contacts']
        t.assertEqual((contacts[0], contacts[1][0][0]), (None, 'Test Kari (Sales, primary)'))
        t.assertNotIn('test.kari@example.com', str(contacts))
        _saved(t, admin.post(reverse('farm:supplier_create'), supplier_data(
            name='Test Vet Supply AS', code='tvs', supplies=['medicines'])))
        vet = Supplier.objects.get(code='TVS')
        # Two people on the vet's form: the owner opens it; the deputy blocks the vet on the same form as the page draws it
        # for her; the owner's save from the form opened before (version 1) is refused, nothing overwritten. As it is today
        # (4-G1), the blocked vet is still taken as a medicine's manufacturer (4.4): a supplier's status is a label there; a
        # delivery of it to the store is asked about (5.10).
        vet_edit = reverse('farm:supplier_edit', args=[vet.pk])
        opened = form_on(admin.get(vet_edit), 'organisation_number')
        _saved(t, f['deputy'].post(vet_edit, {**form_on(f['deputy'].get(vet_edit), 'organisation_number'),
                                              'status': 'blocked'}))
        stale = admin.post(vet_edit, {**opened, 'rating': '5'}, follow=True)
        t.assertIn('Someone else changed this supplier while you were editing it. The form now shows their version; make '
                   'your changes again.', ' '.join(flashed(stale)))
        vet.refresh_from_db()
        t.assertEqual((vet.status, vet.rating, vet.version), ('blocked', None, 2))
        # the same name in other letters, the same code, the same number written with spaces: refused, each on its field
        errors = admin.post(reverse('farm:supplier_create'), supplier_data(
            name='TEST FEED MILL as', code='tfm', organisation_number='923 456 783')).context['form'].errors
        t.assertEqual((errors['name'], errors['code'], errors['organisation_number']),
                      (['Another supplier already has this name.'], ['Another supplier already uses this code.'],
                       ['Another supplier already has this organisation number.']))
        t.assertEqual(lead_browser.get(reverse('farm:supplier_create')).status_code, 403)     # the lead: no right

        # 4.2 Species. A species the catalogue knows gets its empty fields filled in, and says which; a new production
        # species gets the size limit 2 (no check for a cleaner fish), and says so.
        made = admin.post(reverse('farm:species_create'), species_data(
            common_name='Atlantic salmon', scientific_name='salmo  SALAR', code='sal', freshwater=False), follow=True)
        salmon = Species.objects.get(code='SAL')
        t.assertEqual((salmon.scientific_name, salmon.local_name, salmon.family, salmon.freshwater, salmon.brackish,
                       salmon.saltwater, salmon.official_code, salmon.cleaner_fish_type, salmon.max_weight_ratio),
                      ('Salmo salar', 'Laks', 'Salmonidae', True, False, True, 'SAL', '', D('2')))
        said = flashed(made)
        t.assertIn('Filled in from the species catalogue: Local name: Laks; Family: Salmonidae; Water environment: Fresh '
                   'water, Sea water; Official code: SAL.', said)
        t.assertIn('The size limit was set to 2×, the default for a production species. Empty it on the Stocking tab if '
                   'this species needs no check.', said)
        made = admin.post(reverse('farm:species_create'), species_data(
            common_name='Lumpfish', scientific_name='Cyclopterus lumpus', code='lum', freshwater=False), follow=True)
        lumpfish = Species.objects.get(code='LUM')
        t.assertEqual((lumpfish.saltwater, lumpfish.official_code, lumpfish.cleaner_fish_type, lumpfish.max_weight_ratio),
                      (True, 'LUM', 'lumpfish', None))
        t.assertIn('No size check was set: a cleaner fish is topped up with fish of other sizes. Give it a limit on the '
                   'Stocking tab if this farm wants one.', flashed(made))
        # a species the catalogue does not know: nothing is filled in, and its official code stays empty
        _saved(t, admin.post(reverse('farm:species_create'), species_data()))       # Nile tilapia, Oreochromis niloticus
        tilapia = Species.objects.get(code='TLN')
        t.assertEqual((tilapia.official_code, tilapia.local_name, tilapia.max_weight_ratio), ('', '', D('2')))

        def species_errors(**fields):
            return admin.post(reverse('farm:species_create'), species_data(**fields)).context['form'].errors
        # refused, each by the model on its field: a genus only; the salmon's name in other letters; a catalogue
        # species with another official code than its verified one
        t.assertEqual(species_errors(common_name='Test wrasse', scientific_name='Labrus sp.', code='twr')['scientific_name'],
                      ['Write the genus and the species in Latin letters, e.g. Salmo salar; a subspecies may follow as a '
                       'third word.'])
        t.assertEqual(species_errors(common_name='Test salmon', scientific_name='SALMO salar', code='ts2')['scientific_name'],
                      ['Another species already has this scientific name.'])
        t.assertEqual(species_errors(common_name='Test brown trout', scientific_name='Salmo trutta', code='trs',
                                     official_code='sal')['official_code'],
                      ['The official code of Salmo trutta is TRS.'])
        # the salmon's two temperatures, on its form as the page draws it: both are logged (they change how withdrawals and
        # rations are worked out)
        edit = reverse('farm:species_edit', args=[salmon.pk])
        data = form_on(admin.get(edit), 'scientific_name')
        t.assertEqual((data['scientific_name'], data['code'], data['official_code']), ('Salmo salar', 'SAL', 'SAL'))
        _saved(t, admin.post(edit, {**data, 'withdrawal_temperature_c': '4', 'optimum_temperature_c': '12'}))
        salmon.refresh_from_db()
        t.assertEqual((salmon.withdrawal_temperature_c, salmon.optimum_temperature_c), (D('4.0'), D('12.0')))
        changed = self.entries('species', AuditLog.Action.UPDATE, entity_id=str(salmon.pk)).get().changes
        t.assertEqual(sorted(changed), ['Assumed water temperature for withdrawal (°C)',
                                        'Optimum temperature for rations (°C)'])
        t.assertEqual(lead_browser.get(reverse('farm:species_create')).status_code, 403)

        # 4.3 Feeds. The analysis as fed: protein 46 + fat 24 + NFE 12 + fibre 1 + ash 8 + moisture 8 = 99 ≤ 100;
        # phosphorus 1.2 ≤ ash 8; digestible 20 ≤ gross 23.5. The manufacturer is a supplier of feed.
        grower_data = feed_data(
            name='Test Grower 3 mm', code='tg-3', manufacturer=str(mill.pk), feed_type='grower', pellet_size_mm='3',
            buoyancy='floating', protein_pct='46', fat_pct='24', nfe_pct='12', fibre_pct='1', ash_pct='8',
            moisture_pct='8', phosphorus_pct='1.2', gross_energy_mj_kg='23.5', digestible_energy_mj_kg='20',
            price_per_kg='18.5', currency='nok')
        _saved(t, admin.post(reverse('farm:feed_create'), grower_data))
        grower = Feed.objects.get(code='TG-3')
        t.assertEqual((grower.manufacturer, grower.price_per_kg, grower.currency), (mill, D('18.50'), 'NOK'))
        # refused: protein 48 makes the parts 101 (said on the last part given, moisture); the vet is not a supplier of
        # feed, so the manufacturer's list does not offer it (the form's choice refuses it)
        refused = admin.post(reverse('farm:feed_create'), {**grower_data, 'name': 'Test Grower 4 mm', 'code': 'tg-4',
                                                           'protein_pct': '48', 'manufacturer': str(vet.pk)})
        errors = refused.context['form'].errors
        t.assertEqual((errors['moisture_pct'], errors['manufacturer']), (
            ['Protein, fat, carbohydrate, fibre, ash and moisture are parts of the feed as fed: together they cannot add up '
             'to more than 100 per cent.'],
            ['Select a valid choice. That choice is not one of the available choices.']))
        # the fish it suits, a list of its own (Suitable for): the bands meet without overlapping (5–50 g, 50–150 g)
        suits = reverse('farm:feed_suitability', args=[grower.pk])
        rows = [{'species': str(salmon.pk), 'growth_stage': 'fry', 'min_weight_g': '5', 'max_weight_g': '50', 'notes': ''},
                {'species': str(salmon.pk), 'growth_stage': 'smolt', 'min_weight_g': '50', 'max_weight_g': '150',
                 'notes': ''}]
        twice = admin.post(suits, rows_data('suitability', [rows[0], {**rows[1], 'growth_stage': 'fry'}], record=grower))
        t.assertIn('Two rows have the same species and life stage.', twice.context['suitability'].non_form_errors())
        _saved(t, admin.post(suits, rows_data('suitability', rows, record=grower)))
        t.assertEqual(self.entries('feed', AuditLog.Action.UPDATE, entity_id=str(grower.pk)).get().changes,
                      {'Suitable for': [None, 'Atlantic salmon (SAL): Fry, 5–50 g; Atlantic salmon (SAL): Smolt, 50–150 g']})
        # the mill keeps "Feed" while a feed names it, and is not deleted
        mill_edit = reverse('farm:supplier_edit', args=[mill.pk])
        data = form_on(admin.get(mill_edit), 'organisation_number')
        refused = admin.post(mill_edit, {**data, 'supplies': ['transport']})
        t.assertEqual(refused.context['form'].errors['supplies'],
                      ['1 feed is made by it: keep “Feed” ticked, or choose another manufacturer for it first.'])
        mill_delete = reverse('farm:supplier_delete', args=[mill.pk])
        t.assertContains(admin.get(mill_delete), '1 feed still belongs to it.')
        delete_confirmed(admin, mill_delete)
        t.assertFalse(Supplier.all_objects.get(pk=mill.pk).is_deleted)

        # 4.4 Medicines. A sea-lice medicine names its substance as the lice report has it; its withdrawal is a list per
        # species, the SPC's value with the farm's margin on top, rounded up.
        _saved(t, admin.post(reverse('farm:medicine_create'), medicine_data(
            name='Test Salmosan', marketing_authorisation='MT-TEST-1', strength_value='500',
            strength_unit='MILLIGRAM_PER_GRAM', manufacturer=str(vet.pk), prescription_only='on')))
        salmosan = Medicine.objects.get(name='Test Salmosan')
        t.assertEqual((salmosan.kind, salmosan.lice_report_code, salmosan.strength_value, salmosan.prescription_only,
                       salmosan.manufacturer.status), ('lice', 'AZAMETHIPHOS', D('500.000'), True, 'blocked'))

        def medicine_errors(**fields):
            return admin.post(reverse('farm:medicine_create'), medicine_data(**fields)).context['form'].errors
        # refused by the model, each on the field to change: a lice medicine without its report substance; another kind
        # with one; a strength without its unit
        t.assertEqual(medicine_errors(name='Test lice two', lice_report_code='')['lice_report_code'],
                      ['Choose the substance as the lice report names it.'])
        errors = medicine_errors(name='Test florfenicol', kind='antibacterial', administration='in_feed',
                                 active_substance='florfenicol', strength_value='5')
        t.assertEqual((errors['lice_report_code'], errors['strength_unit']),
                      (['Only a sea-lice medicine has a substance in the lice report.'],
                       ['A strength needs its unit, and a unit its strength.']))
        withdrawals = reverse('farm:medicine_withdrawals', args=[salmosan.pk])
        every = {'species': '', 'degree_days': '', 'days': '7', 'basis': 'label', 'safety_margin_pct': '', 'note': 'SPC 2026'}
        own = {'species': str(salmon.pk), 'degree_days': '150', 'days': '', 'basis': 'label', 'safety_margin_pct': '12.5', 'note': ''}
        twice = admin.post(withdrawals, rows_data('withdrawals', [own, {**every, 'species': str(salmon.pk)}],
                                                  record=salmosan))
        t.assertIn('Two rows are for the same species.', twice.context['withdrawals'].non_form_errors())
        _saved(t, admin.post(withdrawals, rows_data('withdrawals', [every, own], record=salmosan)))
        # 150 degree-days × (1 + 12.5 ÷ 100) = 168.75, rounded up: 169. The row for every species first.
        t.assertEqual(self.entries('medicine', AuditLog.Action.UPDATE, entity_id=str(salmosan.pk)).get().changes,
                      {'Withdrawal': [None, 'Every species: 7 days, from the product text (SPC 2026); Atlantic salmon: '
                                            '150 degree-days + 12.5 % safety margin = 169 degree-days, from the product '
                                            'text']})

        # 4.5 Weight sources. The platform's "Manual sample" is there (what a weighing that names none means) and kept;
        # a new one's code is chosen once.
        sources = admin.get(reverse('farm:weightsource_list'))
        t.assertEqual([(source.code, source.used) for source in sources.context['objects']], [('manual', 0)])
        manual = WeightSource.objects.get(code='manual')
        _saved(t, admin.post(reverse('farm:weightsource_create'),
                             {'name': 'Test biomass camera', 'code': 'test-camera', 'notes': ''}))
        camera = WeightSource.objects.get(code='test-camera')
        # `manual` again: refused by the code's unique constraint, which holds over deleted sources too, so Django checks it
        # and says it above the form (the live-only codes of the other lists are said on their field, core/crud.py)
        refused = admin.post(reverse('farm:weightsource_create'), {'name': 'Test copy', 'code': 'manual', 'notes': ''})
        t.assertEqual(refused.context['form'].non_field_errors(), ['Another weight source already has this code.'])
        t.assertEqual(WeightSource.objects.count(), 2)
        edit = reverse('farm:weightsource_edit', args=[camera.pk])
        page = admin.get(edit)
        t.assertTrue(page.context['form'].fields['code'].disabled)
        _saved(t, admin.post(edit, {**form_on(page, 'name'), 'name': 'Test biomass camera 2', 'code': 'test-other'}))
        camera.refresh_from_db()
        t.assertEqual((camera.name, camera.code), ('Test biomass camera 2', 'test-camera'))     # the code posted: ignored
        t.assertContains(admin.get(reverse('farm:weightsource_delete', args=[manual.pk])),
                         'It is the source of a weighing that names none: it is kept.')

        # 4.6 Water limits, per species and parameter: critical below 5 ≤ warning below 7 ≤ warning above 15 ≤ critical
        # above 20 mg/L of dissolved oxygen, for any water.
        def limit(**fields):
            return admin.post(reverse('farm:waterlimit_create'), {
                'species': str(salmon.pk), 'parameter': 'oxygen_mg_l', 'water_type': 'any', 'critical_low': '5',
                'warning_low': '7', 'warning_high': '15', 'critical_high': '20', 'reference': 'Test vet, November 2026',
                **fields})
        _saved(t, limit())
        oxygen = WaterLimit.objects.get(species=salmon, parameter='oxygen_mg_l')
        t.assertEqual((oxygen.critical_low, oxygen.warning_low, oxygen.warning_high, oxygen.critical_high),
                      (D(5), D(7), D(15), D(20)))
        # refused: the same species, parameter and water again; a critical bound above the warning one; a pH outside its
        # plausible range (2 to 12); a pH with three decimals (it keeps two)
        t.assertEqual(limit().context['form'].errors['stage'],
                      ['This species already has limits for this parameter, water type and life stage.'])
        t.assertEqual(limit(water_type='saltwater', critical_low='8').context['form'].errors['warning_low'],
                      ['The bounds go up: critical below ≤ warning below ≤ warning above ≤ critical above.'])
        ph = {'parameter': 'ph', 'warning_low': '', 'warning_high': '', 'critical_high': ''}
        t.assertEqual(limit(**ph, critical_low='13').context['form'].errors['critical_low'],
                      ['Between 2 and 12 for this parameter.'])
        t.assertEqual(limit(**ph, critical_low='6.125').context['form'].errors['critical_low'],
                      ['At most 2 decimals for this parameter.'])
        # a temperature keeps one decimal, said in the singular (4-G3, fixed red-first)
        warm_bounds = {'parameter': 'temperature_c', 'critical_low': '', 'warning_low': '', 'critical_high': ''}
        t.assertEqual(limit(**warm_bounds, warning_high='16.25').context['form'].errors['warning_high'],
                      ['At most 1 decimal for this parameter.'])
        # a species deleted takes its limits along, and its restore brings them back
        _saved(t, limit(species=str(tilapia.pk), parameter='temperature_c', critical_low='', warning_low='20',
                        warning_high='32', critical_high=''))
        warm = WaterLimit.objects.get(species=tilapia)
        delete_confirmed(admin, reverse('farm:species_delete', args=[tilapia.pk]))
        t.assertEqual((Species.all_objects.get(pk=tilapia.pk).is_deleted, WaterLimit.all_objects.get(pk=warm.pk).is_deleted),
                      (True, True))
        restored = admin.post(reverse('admin:farm_species_changelist'),
                              {'action': 'restore', '_selected_action': [tilapia.pk]}, follow=True)
        t.assertIn('1 record restored.', flashed(restored))
        t.assertEqual((Species.objects.filter(pk=tilapia.pk).exists(), WaterLimit.objects.filter(pk=warm.pk).exists()),
                      (True, True))

        # 4.7 Water value age limits: one row per water parameter, made by the platform (15 measured, NH₃-N and NH₄-N worked
        # out: 17), changed only. Dissolved oxygen counts as fresh for 24 hours until the farm says 12.
        listing = admin.get(reverse('farm:waterfreshness_list'))
        t.assertEqual(len(listing.context['objects']), 17)
        for name in ('farm:waterfreshness_create', 'farm:waterfreshness_delete'):
            with t.assertRaises(NoReverseMatch):                 # no page adds one or deletes one
                reverse(name, args=[] if name.endswith('create') else [manual.pk])
        fresh = WaterFreshness.objects.get(parameter='oxygen_mg_l')
        edit = reverse('farm:waterfreshness_edit', args=[fresh.pk])
        data = form_on(admin.get(edit), 'fresh_hours')
        t.assertEqual(data['fresh_hours'], '24')
        for hours in ('0', '8761'):        # from 1 hour to a year: the model's check, said above the form, not on the field
            refused = admin.post(edit, {**data, 'fresh_hours': hours})
            t.assertEqual(refused.context['form'].non_field_errors(), ['From 1 hour to a year (8760 hours).'])
        _saved(t, admin.post(edit, {**data, 'fresh_hours': '12'}))
        t.assertEqual(freshness.hours('oxygen_mg_l'), 12)            # read again after the save, not at a restart
        t.assertEqual(list(self.entries('water freshness', AuditLog.Action.UPDATE, entity_id=str(fresh.pk)).get().changes),
                      ['Fresh for (hours)'])

        f.update(mill=mill, vet=vet, salmon=salmon, lumpfish=lumpfish, tilapia=tilapia, grower=grower, salmosan=salmosan,
                 camera=camera)

    # =====================================================================================================================
    # Chapter 5: storage and inventory (feed only: the store keeps no medicine)
    # =====================================================================================================================
    def chapter_05(self):
        t, f = self.test, self.facts
        admin, lead_browser, reader_browser = f['admin'], f['lead_browser'], f['reader_browser']
        north, sea_site, feeder, mill, vet, grower = (f['north'], f['sea_site'], f['feeder'], f['mill'], f['vet'],
                                                      f['grower'])
        from django.contrib.auth.models import Group
        from core.models import AuditLog
        from farm.tests.helpers import rows_data
        from inventory import integrity, read
        from inventory.models import InventoryLot, InventoryOperation, StorageLocation
        from inventory.tests.helpers import location_data

        # Friday 20.11, 08:00 UTC: 09:00 in Oslo, 17:00 in Tokyo; the same day on both sites' clocks.
        self.travel(datetime(2026, 11, 20, 8, 0, tzinfo=UTC))
        self.signs_in_again()                      # a night again (7-G9)

        # 5.1 Storage locations (Company › Facility): a feed store and a silo on North, a store on the sea site. The silo
        # names the feeder it fills (TFD-1, a feeder of Test Hall A on North). Capacities: 5000 kg, 600 kg, 300 kg.
        create = reverse('inventory:storagelocation_create')
        _saved(t, admin.post(create, location_data(north, name='Test Feed Store', code='tfs-1', capacity='5000',
                                                   capacity_unit='kg')))
        _saved(t, admin.post(create, location_data(north, name='Test Silo 1', code='tsi-1', kind='silo',
                                                   feeder=str(feeder.pk), capacity='600', capacity_unit='kg')))
        _saved(t, admin.post(create, location_data(sea_site, name='Test Sea Store', code='tse-1', capacity='300',
                                                   capacity_unit='kg')))
        store, silo, sea_store = (StorageLocation.objects.get(code=code) for code in ('TFS-1', 'TSI-1', 'TSE-1'))
        t.assertEqual(silo.feeder, feeder)
        # refused by the model, on the fields to change: a warehouse that fills a feeder; a capacity without its unit
        errors = admin.post(create, location_data(north, name='Test Shed', code='tsh-1', feeder=str(feeder.pk),
                                                  capacity='100')).context['form'].errors
        t.assertEqual((errors['feeder'], errors['capacity_unit']),
                      (['Only a silo fills a feeder: clear the feeder, or make the location a silo.'],
                       ['A capacity needs its unit, and a unit its capacity.']))
        # a location stays on its site: the edit page draws the site disabled
        t.assertTrue(admin.get(reverse('inventory:storagelocation_edit', args=[store.pk])).context['form']
                     .fields['site'].disabled)
        # the feed store's reorder level of the grower: 1500 kg (a list of its own; logged on the location)
        _saved(t, admin.post(reverse('inventory:storagelocation_reorder', args=[store.pk]),
                             rows_data('reorder', [{'product': f'feed:{grower.pk}', 'level': '1500'}], record=store)))
        t.assertEqual(self.entries('storage location', AuditLog.Action.UPDATE, entity_id=str(store.pk)).get().changes,
                      {'Reorder levels': [None, 'Test Grower 3 mm (TG-3): 1500 kg']})

        # Who may: a store worker (Storage: Read and Create, no Delete) records; only who may delete voids. The reader of
        # chapter 0 gets the role on top of her two of chapter 2, on the Users page.
        admin.post(reverse('core:group_create'), {'name': 'Test store worker', 'permissions': perm_ids(
            'inventory.view_inventoryoperation', 'inventory.add_inventoryoperation')})
        edit_reader = reverse('core:user_edit', args=[f['reader'].pk])
        data = form_on(admin.get(edit_reader), 'username')
        held = data.get('groups', [])
        held = held if isinstance(held, list) else [held]
        _saved(t, admin.post(edit_reader, {**data, 'groups': [*held, Group.objects.get(name='Test store worker').pk]}))
        t.assertEqual(len(f['reader'].groups.all()), 3)
        t.assertEqual(lead_browser.get(reverse('inventory:storage')).status_code, 403)       # the lead: no Storage right

        # 5.2 Deliveries. Refused first, nothing written: feed from the vet (a supplier of medicines, on the list since the
        # store keeps medicines, but not of feed: each line is checked against what it supplies); a cost without its
        # currency; a day after North's today.
        def delivery(rows, browser=admin, **fields):
            data = {'token': str(uuid.uuid4()), 'supplier': str(mill.pk), 'date': '2026-11-20',
                    'reference': 'TFM-DN-1001', 'notes': '', **fields}
            data.update(rows_data('lines', rows))
            return browser.post(reverse('inventory:receive'), data, follow=True)

        def line(**fields):
            return {'product': f'feed:{grower.pk}', 'lot_number': 'L-2611', 'expiry_date': '2027-05-31',
                    'location': str(store.pk),
                    'quantity': '1500', 'unit_cost': '18.40', 'currency': 'NOK', **fields}
        t.assertEqual(delivery([line()], supplier=str(vet.pk)).context['form'].errors['supplier'],
                      ['Test Vet Supply AS (TVS) is not a supplier of feed (Purchasing › Suppliers).'])
        t.assertContains(delivery([line(currency='')]), 'A unit cost needs its currency, and a currency a unit cost.',
                         status_code=422)
        t.assertContains(delivery([line()], date='2026-11-21'), 'The date cannot be in the future.', status_code=422)
        t.assertFalse(InventoryOperation.objects.exists())
        # the first delivery: 1500 kg of lot L-2611 at 18.40 NOK into the feed store, 600 kg of L-2612 at 18.00 NOK into
        # the silo (L-2612 expires 20.12.2026: today + 30 days, the last day still "expiring", not yet "expired")
        made = delivery([line(), line(lot_number='L-2612', expiry_date='2026-12-20', location=str(silo.pk), quantity='600',
                                      unit_cost='18.00')])
        t.assertIn('Delivery from Test Feed Mill AS (TFM) recorded: 2 lines.', flashed(made))
        first = InventoryOperation.objects.get(reference='TFM-DN-1001')
        t.assertEqual(self.entries('inventory operation', AuditLog.Action.CREATE, entity_id=str(first.pk)).get()
                      .changes['Lines'],
                      [None, 'TFS-1 · Test Grower 3 mm (TG-3) · lot L-2611 (expires 2027-05-31): delivered +1500 kg at 18.4 '
                             'NOK; TSI-1 · Test Grower 3 mm (TG-3) · lot L-2612 (expires 2026-12-20): delivered +600 kg at '
                             '18 NOK'])
        # a known lot with another expiry: refused; the same lot with its own expiry is the lot again (500 kg at 19.00)
        t.assertContains(delivery([line(expiry_date='2027-06-30', quantity='500')], reference='TFM-DN-1002'),
                         'Lot L-2611 of Test Grower 3 mm (TG-3) is recorded with the expiry date 31.05.2027.',
                         status_code=422)
        delivery([line(quantity='500', unit_cost='19.00')], reference='TFM-DN-1002')
        l2611 = InventoryLot.objects.get(number='L-2611')
        l2612 = InventoryLot.objects.get(number='L-2612')
        t.assertEqual(l2611.lines.count(), 2)
        # the feed store holds 1500 + 500 = 2000 kg of L-2611; the silo 600 kg of L-2612

        # 5.3 A transfer of 400 kg of L-2611 to the sea site's store (another site, another clock: the day is checked on
        # both); the feed store keeps 2000 − 400 = 1600 kg. Moving it to where it is: refused.
        def departure(kind, location, lot, browser=admin, **fields):
            return browser.post(reverse(f'inventory:{kind}'), {
                'token': str(uuid.uuid4()), 'source': f'{location.pk}:{lot.pk}', 'date': '2026-11-20', 'quantity': '50',
                'notes': '', **fields}, follow=True)
        t.assertContains(departure('transfer', store, l2611, destination=str(store.pk), quantity='400'),
                         'Choose another location than the one it leaves.', status_code=422)
        moved = departure('transfer', store, l2611, destination=str(sea_store.pk), quantity='400')
        t.assertIn('Transfer recorded: 400 kg of Test Grower 3 mm (TG-3) from TFS-1.', flashed(moved))

        # 5.4 The store worker's issue: 50 kg of L-2611 taken for samples (1600 − 50 = 1550). "Other" needs its words.
        t.assertContains(departure('issue', store, l2611, browser=reader_browser, reason='other'),
                         'Say what it was: the reason is “other”.', status_code=422)
        issued = departure('issue', store, l2611, browser=reader_browser, reason='samples')
        t.assertIn('Issue recorded: 50 kg of Test Grower 3 mm (TG-3) from TFS-1.', flashed(issued))
        storage = reader_browser.get(reverse('inventory:storage'), {'tab': 'movements'})
        t.assertEqual((storage.context['can_record'], storage.context['can_void']), (True, False))
        issue = InventoryOperation.objects.get(kind='issue')
        t.assertEqual(reader_browser.get(reverse('inventory:void', args=[issue.pk])).status_code, 403)

        # 5.5 A write-off of the silo's lot: 700 kg is more than its 600 (refused, on the quantity); 100 kg damaged.
        t.assertContains(departure('write_off', silo, l2612, quantity='700', reason='damaged'),
                         'Only 600 kg of Test Grower 3 mm (TG-3), lot L-2612, are in TSI-1 on 20.11.2026.', status_code=422)
        departure('write_off', silo, l2612, quantity='100', reason='damaged')
        write_off = InventoryOperation.objects.get(kind='write_off')

        # 5.6 A return to the mill: 50 kg of L-2611 (1550 − 50 = 1500, exactly the reorder level: not low yet).
        departure('return', store, l2611, supplier=str(mill.pk), reference='TFM-RN-1')
        t.assertEqual(read.overview().low, [])

        # 5.7 Voids. The first delivery cannot go while the write-off needs its stock: without it, L-2612 was never in the
        # silo, and the write-off would take 100 kg from 0. The write-off is voided (entered on the wrong lot): the silo
        # holds its 600 kg again.
        void_first = admin.post(reverse('inventory:void', args=[first.pk]), {'reason': 'Test: typed twice'})
        t.assertContains(void_first, 'The write-off of 20.11.2026 from TSI-1 would be left without its stock: only 0 kg of '
                                     'Test Grower 3 mm (TG-3), lot L-2612, would be there. Void that operation first, or '
                                     'correct this one.', status_code=422)
        voided = admin.post(reverse('inventory:void', args=[write_off.pk]), {'reason': 'Test: the wrong lot'}, follow=True)
        t.assertIn('Write-off of 20.11.2026 voided.', flashed(voided))
        write_off.refresh_from_db()
        t.assertEqual((write_off.is_deleted, write_off.void_reason), (True, 'Test: the wrong lot'))

        # 5.8 At the end of the day (16:30 UTC: 17:30 in Oslo, 01:30 on 21.11 in Tokyo). A transfer dated 21.11 is today on
        # the sea site's clock and tomorrow on North's: refused.
        self.travel(datetime(2026, 11, 20, 16, 30, tzinfo=UTC))
        self.signs_in_again()                      # eight and a half hours since the morning's last page (7-G9)
        t.assertContains(departure('transfer', sea_store, l2611, destination=str(store.pk), date='2026-11-21'),
                         'The date cannot be in the future.', status_code=422)
        # The count of the feed store, read off its dialog: the book has 1500 kg of L-2611 there; 1470 kg are found, and a
        # lot the book never had there, L-2599 (expired yesterday), 20 kg.
        count_url = reverse('inventory:count')
        page = admin.get(count_url, {'location': store.pk})
        t.assertEqual([(lot.number, book) for _line, lot, book in page.context['pairs']], [('L-2611', D(1500))])
        data = _sent(page, 'location')
        t.assertEqual((data['location'], data['date'], data['lots-0-lot']), (str(store.pk), '20.11.2026', str(l2611.pk)))
        data.update({'lots-0-quantity': '1470', 'found-TOTAL_FORMS': '1', 'found-0-product': f'feed:{grower.pk}',
                     'found-0-lot_number': 'L-2599', 'found-0-expiry_date': '2026-11-19', 'found-0-quantity': '20'})
        counted = admin.post(count_url, data, follow=True)
        t.assertIn('Count of TFS-1 on 20.11.2026 recorded.', flashed(counted))
        count = InventoryOperation.objects.get(kind='count')
        # the variance, read: L-2599 0 → 20 (+20), L-2611 1500 → 1470 (−30)
        t.assertEqual([(lot.number, book, found, difference) for lot, book, found, difference in read.count_variances(count)],
                      [('L-2599', D(0), D(20), D(20)), ('L-2611', D(1500), D(1470), D(-30))])
        # 5-G3 (fixed on wip/core-fixes-3): what is entered after a count, dated its day, comes after it. A delivery into
        # the counted location entered after the count adds to what was counted: 10 kg of L-2620 recorded now bring the
        # feed store to 1470 + 20 + 10 = 1500 kg, and the count reads as it did (L-2620 was not in its book). Voided again
        # (entered for the story's evidence).
        # Entered on a day that has a count whose time was not given (counted now, no time said), it says on which side
        # of it it happened (the coordinator's call after REVIEW-3 of core-fixes-3): asked, with no default; after.
        asked = delivery([line(lot_number='L-2620', expiry_date='2027-06-30', quantity='10')], reference='TFM-DN-1003')
        t.assertContains(asked, 'Did this happen before or after it?', status_code=422)
        late = delivery([line(lot_number='L-2620', expiry_date='2027-06-30', quantity='10')], reference='TFM-DN-1003',
                        side='after')
        t.assertIn('Delivery from Test Feed Mill AS (TFM) recorded: 1 line.', flashed(late))

        def held_in(location):
            return sum((row.quantity for row in read.buckets() if row.location == location), D(0))
        t.assertEqual(held_in(store), D(1500))
        t.assertEqual([(lot.number, difference) for lot, _book, _found, difference in read.count_variances(count)],
                      [('L-2599', D(20)), ('L-2611', D(-30))])
        late_delivery = InventoryOperation.objects.get(reference='TFM-DN-1003')
        admin.post(reverse('inventory:void', args=[late_delivery.pk]), {'reason': 'Test: evidence for the story'})
        t.assertTrue(InventoryLot.all_objects.get(number='L-2620').is_deleted)    # a lot left without live lines goes too
        t.assertEqual(held_in(store), D(1490))
        # A transfer out of the feed store entered after the count moves what was counted: 400 kg of L-2611 to the sea
        # store leave the feed store at 1490 − 400 = 1090 kg and bring the sea store to 400 + 400 = 800 kg; the count's
        # L-2611 still reads 1500 → 1470 (−30; before the fix the count undid the 400 kg at the source and they were made:
        # +370). Voided again. And the expired lot the count found is written off the same day, its 20 kg the Stock tab
        # offers (before the fix: "Only 0 kg"); voided again.
        departure('transfer', store, l2611, destination=str(sea_store.pk), quantity='400', side='after')
        t.assertEqual((held_in(store), held_in(sea_store)), (D(1090), D(800)))
        t.assertEqual([(lot.number, difference) for lot, _book, _found, difference in read.count_variances(count)],
                      [('L-2599', D(20)), ('L-2611', D(-30))])
        late_transfer = InventoryOperation.objects.filter(kind='transfer').latest('created_at')
        admin.post(reverse('inventory:void', args=[late_transfer.pk]), {'reason': 'Test: evidence for the story'})
        t.assertEqual((held_in(store), held_in(sea_store)), (D(1490), D(400)))
        l2599 = InventoryLot.objects.get(number='L-2599')
        t.assertIn('Write-off recorded: 20 kg of Test Grower 3 mm (TG-3) from TFS-1.',
                   flashed(departure('write_off', store, l2599, quantity='20', reason='expired', side='after')))
        t.assertEqual(held_in(store), D(1470))
        expired_write_off = InventoryOperation.objects.filter(kind='write_off').latest('created_at')
        admin.post(reverse('inventory:void', args=[expired_write_off.pk]), {'reason': 'Test: evidence for the story'})
        t.assertEqual(held_in(store), D(1490))

        # 5.9 The overview, worked by hand at the end of 20.11:
        # - on hand: North = the feed store 1470 + 20 + the silo 600 = 2090 kg; the sea site 400 kg;
        # - low: the feed store's grower, 1490 < its level 1500; over: the sea store, 400 > 300 (the silo's 600 is not over
        #   its 600); expiring: L-2612 (20.12 ≤ 20.11 + 30 days); expired: L-2599 (19.11 < 20.11);
        # - value: L-2611 cost (1500 × 18.40 + 500 × 19.00) ÷ 2000 = 37100 ÷ 2000 = 18.55 NOK a kg; North 1470 × 18.55 =
        #   27268.50, + 600 × 18.00 = 10800 → 38068.50 NOK (L-2599 has no cost: a count does not say one); the sea site
        #   400 × 18.55 = 7420.00 NOK; no feeding yet, so no days of cover.
        summary = admin.get(reverse('inventory:storage')).context['summary']
        t.assertEqual([(row.site.code, row.on_hand, row.cover_days) for row in summary.site_items],
                      [('TSN', D(2090), None), ('TSS', D(400), None)])
        t.assertEqual([(location.code, quantity, level) for location, _item, quantity, level in summary.low],
                      [('TFS-1', D(1490), D(1500))])
        t.assertEqual([(location.code, quantity, capacity) for location, quantity, capacity in summary.over],
                      [('TSE-1', D(400), D(300))])
        t.assertEqual(([row.lot.number for row in summary.expiring], [row.lot.number for row in summary.expired]),
                      (['L-2612'], ['L-2599']))
        t.assertEqual({site.code: money for site, money in summary.values.items()},
                      {'TSN': {'NOK': D('38068.50')}, 'TSS': {'NOK': D('7420.00')}})
        # the grower's book at North for 20.11: in 1500 + 600 + 500 = 2600; out 400 + 50 + 50 = 500 (the write-off voided);
        # the count's variance −30 + 20 = −10; closing 2600 − 500 − 10 = 2090
        item = l2611.item
        book = admin.get(reverse('inventory:item', args=[item.pk]), {'site': north.pk}).context['days']
        t.assertEqual([(day.day, day.arrived, day.left, day.variance, day.closing) for day in book],
                      [(date(2026, 11, 20), D(2600), D(500), D(-10), D(2090))])
        # L-2611's trace: two deliveries, the transfer out and in, the issue, the return and the count; then the voided
        # late transfer's two lines, shown as voided
        trace = admin.get(reverse('inventory:lot', args=[l2611.pk])).context['lines']
        t.assertEqual([(line.operation.kind, line.location.code, line.quantity, line.operation.is_deleted)
                       for line in trace], [
            ('receipt', 'TFS-1', D(1500), False), ('receipt', 'TFS-1', D(500), False), ('transfer', 'TFS-1', D(-400), False),
            ('transfer', 'TSE-1', D(400), False), ('issue', 'TFS-1', D(-50), False), ('return', 'TFS-1', D(-50), False),
            ('count', 'TFS-1', D(1470), False), ('transfer', 'TFS-1', D(-400), True), ('transfer', 'TSE-1', D(400), True)])
        # a location that holds stock is not deleted (nor its site)
        t.assertContains(admin.get(reverse('inventory:storagelocation_delete', args=[store.pk])),
                         'It holds stock: move it to another location or write it off first.')
        t.assertEqual(integrity.problems(), [])

        # 5.10 Medicines in the store (gap 5-G1, the owner's decision of 2026-12-06; plan/medicine-stock/SPEC.md, slice
        # 1). A medicine cabinet on North; chapter 4's Test Salmosan delivered by the vet supply (a supplier of
        # medicines), counted in kg, said at its first delivery. Refused first, nothing written: the first delivery
        # without saying what it is counted in; a lot without its expiry (a medicine's lot needs its number and its
        # expiry).
        salmosan = f['salmosan']
        _saved(t, admin.post(create, location_data(north, name='Test Medicine Cabinet', code='tmc-1',
                                                   kind='medicine_cabinet')))
        cabinet = StorageLocation.objects.get(code='TMC-1')

        def medicine_line(**fields):
            return {'product': f'medicine:{salmosan.pk}', 'lot_number': 'S-2611', 'expiry_date': '2027-05-31',
                    'location': str(cabinet.pk), 'quantity': '2.000', 'unit': 'kg', 'unit_cost': '', 'currency': '',
                    **fields}
        t.assertContains(delivery([medicine_line(unit='')], supplier=str(vet.pk), reference='TVS-DN-1'),
                         'Say what Test Salmosan is counted in: kg or L.', status_code=422)
        t.assertContains(delivery([medicine_line(expiry_date='')], supplier=str(vet.pk), reference='TVS-DN-1'),
                         'A lot of medicines and vaccines needs its number and its expiry date.', status_code=422)
        t.assertFalse(InventoryOperation.objects.filter(reference='TVS-DN-1').exists())
        # 2.000 kg of S-2611 (expires 31.05.2027) and 0.500 kg of S-2599 (expires 10.12.2026: within the 30 days the
        # overview warns of, 20.11 + 30 = 20.12); no cost, so the values above stand. The vet is blocked since chapter 4:
        # asked, nothing written; ticked, recorded with the tick, critical in the log (5-G2).
        rows = [medicine_line(), medicine_line(lot_number='S-2599', expiry_date='2026-12-10', quantity='0.500', unit='')]
        t.assertContains(delivery(rows, supplier=str(vet.pk), reference='TVS-DN-1'),
                         'Test Vet Supply AS (TVS) is marked “Blocked” (Purchasing › Suppliers).', status_code=422)
        t.assertFalse(InventoryOperation.objects.filter(reference='TVS-DN-1').exists())
        made = delivery(rows, supplier=str(vet.pk), reference='TVS-DN-1', supplier_ack='on')
        t.assertIn('Delivery from Test Vet Supply AS (TVS) recorded: 2 lines.', flashed(made))
        from_vet = InventoryOperation.objects.get(reference='TVS-DN-1')
        t.assertEqual((from_vet.supplier_ack, from_vet.expired_ack, from_vet.no_lot_ack), (True, False, False))
        t.assertEqual(self.entries('inventory operation', AuditLog.Action.CREATE, entity_id=str(from_vet.pk)).get().severity,
                      AuditLog.Severity.CRITICAL)
        s2611, s2599 = (InventoryLot.objects.get(number=number) for number in ('S-2611', 'S-2599'))
        t.assertEqual((s2611.item.medicine, s2611.item.unit, s2611.item.category), (salmosan, 'kg', 'medicines'))
        # A medicine never leaves by an issue nor a return to the supplier (a medicine given to fish leaves with its
        # treatment): the dialogs do not offer its lots, and a post of one is refused. Written off, it says who
        # received it.
        offered = admin.get(reverse('inventory:issue')).context['form'].fields['source'].buckets
        t.assertNotIn(f'{cabinet.pk}:{s2599.pk}', offered)
        t.assertEqual(departure('issue', cabinet, s2599, reason='samples', side='after').status_code, 422)
        t.assertContains(departure('write_off', cabinet, s2599, quantity='0.100', reason='returned_to_pharmacy',
                                   side='after'),
                         'Say who received it, with their document number.', status_code=422)
        t.assertEqual(InventoryOperation.objects.filter(kind__in=('issue', 'write_off'), lines__location=cabinet)
                      .count(), 0)
        # the overview: S-2599 expiring beside L-2612 (TMC-1 before TSI-1); North's medicine its own row, in kg
        summary = admin.get(reverse('inventory:storage')).context['summary']
        t.assertEqual([row.lot.number for row in summary.expiring], ['S-2599', 'L-2612'])
        t.assertEqual([(row.site.code, str(row.item), row.on_hand) for row in summary.site_items],
                      [('TSN', 'Test Grower 3 mm (TG-3)', D(2090)), ('TSN', 'Test Salmosan', D('2.5')),
                       ('TSS', 'Test Grower 3 mm (TG-3)', D(400))])
        # the cabinet counted, read off its dialog: the book has 0.5 kg of S-2599 and 2 kg of S-2611; both found
        page = admin.get(count_url, {'location': cabinet.pk})
        t.assertEqual([(lot.number, book) for _line, lot, book in page.context['pairs']],
                      [('S-2599', D('0.5')), ('S-2611', D(2))])
        data = _sent(page, 'location')
        data.update({'lots-0-quantity': '0.500', 'lots-1-quantity': '2.000'})
        t.assertIn('Count of TMC-1 on 20.11.2026 recorded.', flashed(admin.post(count_url, data, follow=True)))
        medicine_count = InventoryOperation.objects.get(kind='count', location=cabinet)
        t.assertEqual([(lot.number, difference) for lot, _book, _found, difference in read.count_variances(medicine_count)],
                      [('S-2599', D(0)), ('S-2611', D(0))])
        t.assertEqual(integrity.problems(), [])

        f.update(store=store, silo=silo, sea_store=sea_store, l2611=l2611, l2612=l2612, cabinet=cabinet,
                 s2611=s2611, s2599=s2599)
