"""Chapters 2 and 3 of the behaviour catalogue's story (docs/behaviour/02-sites-systems-units.md,
03-equipment-maintenance.md), on top of chapters 0 and 1 (core.tests_e2e_story.Story): the farm's structure, its sites on
two clocks, production departments, systems, tanks, ponds and cages with the volumes the database works out, the sampling
points, the people of Production › Team with their Crew; then the equipment, its systems, a feeder's calibrations, parts,
and its planned service. Every step goes through the real pages; every number is worked out by hand beside it."""
from datetime import date, time, timedelta
from decimal import Decimal

from django.urls import reverse

from core.tests_e2e_story import LEAVER_PASSWORD, NOW, Story, flashed, form_on, perm_ids


def _saved(test, response):
    """Asserts a form was saved (the redirect after it); says the form's errors when it was not. A redirect to the
    sign-in page is no save: the session had ended, and what was sent is lost (7-G9)."""
    form = response.context['form'] if response.context and 'form' in response.context else None
    test.assertEqual(response.status_code, 302, form.errors if form is not None else response.content[:2000])
    test.assertFalse(response['Location'].startswith(reverse('login')),
                     'sent to the sign-in page: the session had ended (7-G9)')


def _site_card(response, code):
    """The row of the site with `code` on the new look's Sites list (its island's props)."""
    for row in response.context['props']['table']['rows']:
        if code in row['cells']['site']['sub']:
            return row['cells']
    raise AssertionError(f'No site {code} on the list.')


class FarmStory(Story):
    """The story through chapter 3: chapters 0 and 1 from core.tests_e2e_story, then the farm's structure and its
    equipment."""

    # =====================================================================================================================
    # Chapter 2: sites, production departments, systems, units, sampling points, the sites' clocks, Production › Team
    # =====================================================================================================================
    def chapter_02(self):
        t, f = self.test, self.facts
        admin, deputy, lead, lead_browser, north = f['admin'], f['deputy'], f['lead'], f['lead_browser'], f['north']
        from core.models import AuditLog
        from core.testing import delete_confirmed
        from farm.models import ProductionDepartment, SamplingPoint, Site, System, Tank
        from farm.tests.helpers import site_data
        from farm.tests.test_systems import system_data
        from farm.tests.test_tanks import unit_data
        from hr.models import Employee
        from hr.units import token

        # 2.1 A second site on another clock. The clock goes to 16:00 UTC first: 17:00 on 18.11 in Oslo (UTC+1), 01:00 on
        # 19.11 in Tokyo (UTC+9), so the two sites have two "today"s.
        self.travel(NOW + timedelta(hours=6, minutes=30))
        sea = site_data(name='Test Site Sea', code='tss', type='sea_cage', timezone='Asia/Tokyo')
        refused = admin.post(reverse('farm:site_create'), sea)
        errors = refused.context['form'].errors
        t.assertEqual((errors['latitude'], errors['longitude']),
                      (['Latitude is required for a sea cage.'], ['Longitude is required for a sea cage.']))
        t.assertEqual(admin.post(reverse('farm:site_create'), {**sea, 'latitude': '69.6', 'longitude': '18.9'})
                      .status_code, 302)
        sea_site = Site.objects.get(code='TSS')
        t.assertEqual(sea_site.timezone, 'Asia/Tokyo')
        # each card says the day the site was created on its own clock: North at 09:5x UTC, 10:5x in Oslo, on 18.11;
        # Sea at 16:00 UTC, 01:00 in Tokyo, on 19.11
        cards = admin.get(reverse('farm:site_list'), {'ui': 'next'})
        t.assertEqual(_site_card(cards, 'TSN')['created']['text'], 'Created 18.11.2026')
        t.assertEqual(_site_card(cards, 'TSS')['created']['text'], 'Created 19.11.2026')
        admin.get(reverse('farm:site_list'), {'ui': 'classic'})          # back to the classic look for the rest
        # a site with units is not deleted (checked again in 2.6 once it has units); the lead has no right to the page
        t.assertEqual(lead_browser.get(reverse('farm:site_create')).status_code, 403)

        # 2.2 Production departments. The manager is chosen by who administers HR: the owner (every right) sets it; a
        # person who may only edit production departments sees the field disabled, and what they post for it is ignored.
        def department(name, code, site, manager=''):
            return admin.post(reverse('farm:productiondepartment_create'), {
                'name': name, 'code': code, 'type': 'hatchery', 'site': site.pk, 'manager': manager, 'capacity': '',
                'notes': ''})
        t.assertEqual(department('Test Hall A', 'tha', north, lead.pk).status_code, 302)
        department('Test Cages', 'tcg', sea_site)
        hall, cages = ProductionDepartment.objects.get(code='THA'), ProductionDepartment.objects.get(code='TCG')
        t.assertEqual(hall.manager, lead)
        # the reader of chapter 0 is given two roles on the Roles and Users pages: an editor of production departments
        # (no HR right), and a production worker who reads the schedule with Crew
        for name, perms in (('Test facility editor', ('farm.change_productiondepartment',)),
                            ('Test production worker', ('hr.view_shiftassignment', 'hr.crew_shiftassignment'))):
            admin.post(reverse('core:group_create'), {'name': name, 'permissions': perm_ids(*perms)})
        from django.contrib.auth.models import Group
        reader = f['reader']
        edit_reader = reverse('core:user_edit', args=[reader.pk])
        data = form_on(admin.get(edit_reader), 'username')
        data['groups'] = [Group.objects.get(name='Test facility editor').pk, Group.objects.get(name='Test production '
                                                                                                    'worker').pk]
        t.assertEqual(admin.post(edit_reader, data).status_code, 302)
        reader_browser = self.sign_in('test.reader', LEAVER_PASSWORD)
        hall_edit = reverse('farm:productiondepartment_edit', args=[hall.pk])
        page = reader_browser.get(hall_edit)
        t.assertTrue(page.context['form'].fields['manager'].disabled)
        data = form_on(page, 'code')
        t.assertEqual((data['code'], data['manager']), ('THA', str(lead.pk)))
        # Change edits imply Read: 2 boxes ticked + Read on Production departments; the capacity is changed, the manager
        # forged in the POST is not taken
        saved = reader_browser.post(hall_edit, {**data, 'manager': reader.pk, 'capacity': '120'})
        t.assertEqual(saved.status_code, 302)
        hall.refresh_from_db()
        t.assertEqual((hall.capacity, hall.manager), (Decimal('120.00'), lead))
        t.assertEqual(reader_browser.get(reverse('farm:tank_list')).status_code, 403)      # no right on the units

        # 2.3 Systems. A new system starts with its loop point, logged as the person's.
        def system(**fields):
            return admin.post(reverse('farm:system_create'), system_data(**fields))
        t.assertEqual(system(site=north, name='Test Loop 1', code='tl1', type='ras',
                             production_department=str(hall.pk)).status_code, 302)
        loop = System.objects.get(code='TL1')
        t.assertEqual(list(SamplingPoint.objects.filter(system=loop).values_list('kind', 'name')), [('middle', 'Loop')])
        point = SamplingPoint.objects.get(system=loop)
        t.assertEqual(self.entries('sampling point', AuditLog.Action.CREATE, entity_id=str(point.pk)).get().user_id,
                      f['owner'].pk)
        system(site=north, name='Test Hatchery', code='ths', type='hatchery', water_flow='')
        system(site=sea_site, name='Test Cage Line', code='tcl', type='cage', production_department=str(cages.pk))
        hatchery, cage_line = System.objects.get(code='THS'), System.objects.get(code='TCL')
        # the hatchery's water flow is not stated: the list asks for it
        t.assertEqual(admin.get(reverse('farm:system_list')).context['flow_unstated'], [hatchery])
        wrong = system(site=north, name='Test Wrong', code='twr', type='ras', production_department=str(cages.pk))
        t.assertEqual(wrong.context['form'].errors['production_department'],
                      ['The production department belongs to another site.'])

        # 2.4 Units: what the database works out from the measures (farm/models/tank.py, water_surface).
        def unit(**fields):
            kind = fields.pop('kind', 'tank')
            department_ = fields.pop('department', hall)
            return admin.post(reverse('farm:tank_create'), unit_data(department_, kind, **fields))
        # A circular tank, d = 4 m: surface π·4²/4 = 12.566370614…; depth 1.5 m → volume 12.566370614 × 1.5 =
        # 18.849555921 → 18.850 m³; water depth 1.2 m → 15.079644737 → 15.080 m³; max biomass 15.080 × 50 kg/m³ =
        # 754.00 kg; freeboard 1.50 − 1.20 = 0.30 m.
        t.assertEqual(unit(name='Test tank 1', code='tt-01', diameter='4', depth='1.5', water_depth='1.2',
                           max_density_kg_m3='50', system=str(loop.pk)).status_code, 302)
        tank = Tank.objects.get(code='TT-01')
        t.assertEqual((tank.volume_m3, tank.water_volume_m3, tank.max_biomass_kg, tank.freeboard),
                      (Decimal('18.850'), Decimal('15.080'), Decimal('754.00'), Decimal('0.30')))
        # A D-ended tank, L = 10 m, W = 2 m: (10 − 2)·2 + π·2²/4 = 16 + 3.141592654 = 19.141592654 m²; depth 1 m →
        # 19.142 m³; no water depth, so the max biomass is read on the depth: 19.142 × 50 = 957.10 kg.
        unit(name='Test D tank', code='td-01', shape='d_end', diameter='', length='10', width='2', depth='1',
             max_density_kg_m3='50')
        d_tank = Tank.objects.get(code='TD-01')
        t.assertEqual((d_tank.volume_m3, d_tank.water_volume_m3, d_tank.max_biomass_kg),
                      (Decimal('19.142'), None, Decimal('957.10')))
        # A pond of 500 m², 1.2 m deep, water 1.0 m: volume 600.000 m³, water volume 500.000 m³, max biomass
        # 500.000 × 20 = 10 000.00 kg.
        unit(name='Test pond', code='tp-01', kind='pond', surface_area_m2='500', depth='1.2', water_depth='1.0',
             max_density_kg_m3='20')
        pond = Tank.objects.get(code='TP-01')
        t.assertEqual((pond.volume_m3, pond.water_volume_m3, pond.max_biomass_kg),
                      (Decimal('600.000'), Decimal('500.000'), Decimal('10000.00')))
        # A cage of 50 m across, net 20 m deep: π·50²/4 = 1963.495408494 m² × 20 = 39 269.908169872 → 39 269.908 m³;
        # max biomass 39 269.908 × 25 = 981 747.70 kg. On the sea site, in its department and its cage line.
        unit(name='Test cage', code='tc-01', kind='cage', department=cages, system=str(cage_line.pk))
        cage = Tank.objects.get(code='TC-01')
        t.assertEqual((cage.volume_m3, cage.max_biomass_kg), (Decimal('39269.908'), Decimal('981747.70')))
        # the edit form shows them as saved, in the reader's language: English for the owner, Turkish for the deputy
        tank_edit = reverse('farm:tank_edit', args=[tank.pk])
        shown = admin.get(tank_edit).context['form'].initial
        t.assertEqual((shown['volume_m3'], shown['water_volume_m3'], shown['freeboard'], shown['max_biomass_kg']),
                      ('18.850', '15.080', '0.30', '754'))
        shown = deputy.get(tank_edit).context['form'].initial
        t.assertEqual((shown['volume_m3'], shown['freeboard']), ('18,850', '0,30'))
        # every unit starts with its sampling points: a tank 4, a pond 3, a cage 1; with the two loops and the cage
        # line's: 4 + 4 + 3 + 1 + 3 = 15
        t.assertEqual(sorted(SamplingPoint.objects.filter(unit=tank).values_list('kind', flat=True)),
                      ['bottom_drain', 'inlet', 'middle', 'side_outlet'])
        t.assertEqual(SamplingPoint.objects.count(), 15)
        # a new unit does not start as active (it holds no fish): the form offers only the statuses a new unit starts in
        # (Tank.next_statuses), so it is its choice that refuses (the model's own rule, _check_status, is the backstop,
        # held by farm/tests/test_tanks.py); a unit is not put in another site's system (the model's rule)
        refused = unit(name='Test active', code='ta-01', status='active')
        t.assertEqual(refused.context['form'].errors['status'],
                      ['Select a valid choice. active is not one of the available choices.'])
        refused = unit(name='Test far', code='tf-01', department=cages, system=str(loop.pk))
        t.assertIn('system', refused.context['form'].errors)
        t.assertFalse(Tank.objects.filter(code__in=['TA-01', 'TF-01']).exists())
        # the status machine: preparing → inactive is a move it allows
        d_edit = reverse('farm:tank_edit', args=[d_tank.pk])
        data = form_on(admin.get(d_edit), 'code')
        t.assertEqual((data['status'], data['version']), ('preparing', '1'))
        t.assertEqual(admin.post(d_edit, {**data, 'status': 'inactive'}).status_code, 302)
        d_tank.refresh_from_db()
        t.assertEqual((d_tank.status, d_tank.version), ('inactive', 2))

        # 2.5 Sampling points: the shares of a unit's outlets add up to at most 100 %.
        def point_edit(point, **values):
            url = reverse('farm:samplingpoint_edit', args=[point.pk])
            return admin.post(url, {**form_on(admin.get(url), 'name'), **values})
        side = SamplingPoint.objects.get(unit=tank, kind='side_outlet')
        drain = SamplingPoint.objects.get(unit=tank, kind='bottom_drain')
        t.assertEqual(point_edit(side, flow_share_pct='90').status_code, 302)
        t.assertEqual(point_edit(drain, flow_share_pct='10').status_code, 302)       # 90 + 10 = 100: taken

        def new_point(browser, **values):
            return browser.post(reverse('farm:samplingpoint_create'), {
                'owner_type': 'unit', 'unit': str(tank.pk), 'name': 'Test overflow', 'kind': 'outlet',
                'is_active': 'on', 'description': '', 'flow_m3_h': '', 'flow_share_pct': '', 'depth_m': '', **values})
        # 90 + 10 + 0.5 = 100.5 %: refused, the number said as the list says shares (floatformat -2) in the reader's
        # language
        over = new_point(admin, flow_share_pct='0.5')
        t.assertEqual(over.context['form'].errors['flow_share_pct'],
                      ['The outlets of TT-01 would take 100.50 % of its outflow: at most 100.'])
        # read on the page as the deputy got it: the form's errors are lazy text, said again in the test's language
        # (English) once the request is over, while the number was written in his (Turkish) at the save
        over = new_point(deputy, flow_share_pct='0.5')
        t.assertContains(over, 'TT-01 çıkışları, çıkış akımının 100,50 % kadarını alırdı: en çok 100.')
        deputy.post(reverse('core:set_language'), {'language': 'nb', 'next': reverse('home')})
        over = new_point(deputy, flow_share_pct='0.5')
        t.assertContains(over, 'Utløpene på TT-01 ville tatt 100,50 % av utstrømmen: høyst 100.')
        deputy.post(reverse('core:set_language'), {'language': 'tr', 'next': reverse('home')})
        # a depth point deeper than the tank (1.50 m), a second middle point, a bottom drain on a cage: refused
        deep = new_point(admin, name='Test 2 m', kind='depth', depth_m='2')
        t.assertEqual(deep.context['form'].errors['depth_m'], ['TT-01 is 1.50 m deep: the point cannot be deeper.'])
        middle = new_point(admin, name='Test middle 2', kind='middle')
        t.assertIn('This owner already has an active middle point: it stands for its water.',
                   middle.context['form'].errors['kind'])
        # the cage's form offers only a cage's kinds (kinds_for), so its choice refuses the drain (the model's rule is the
        # backstop, held by farm/tests/test_water_points.py)
        drain_on_cage = new_point(admin, unit=str(cage.pk), name='Test drain', kind='bottom_drain')
        t.assertEqual(drain_on_cage.context['form'].errors['kind'],
                      ['Select a valid choice. bottom_drain is not one of the available choices.'])
        t.assertEqual(SamplingPoint.objects.count(), 15)                    # nothing refused was saved

        # 2.6 Delete and restore: an empty unit goes out of sight with its points and comes back with them; a site with
        # units is not deleted.
        delete_confirmed(admin, reverse('farm:tank_delete', args=[d_tank.pk]))
        d_tank = Tank.all_objects.get(pk=d_tank.pk)
        t.assertTrue(d_tank.is_deleted)
        t.assertEqual((SamplingPoint.objects.filter(unit=d_tank).count(),
                       SamplingPoint.all_objects.filter(unit=d_tank).count()), (0, 4))
        restored = admin.post(reverse('admin:farm_tank_changelist'),
                              {'action': 'restore', '_selected_action': [d_tank.pk]}, follow=True)
        t.assertIn('1 record restored.', flashed(restored))
        d_tank.refresh_from_db()
        t.assertEqual((d_tank.is_deleted, d_tank.version), (False, 4))      # created 1, inactive 2, deleted 3, back 4
        t.assertEqual(SamplingPoint.objects.filter(unit=d_tank).count(), 4)
        # North holds three units (TT-01, TD-01, TP-01; TC-01 is on Sea): the confirmation says so and the delete is refused
        site_delete = reverse('farm:site_delete', args=[north.pk])
        t.assertContains(admin.get(site_delete), '3 units still belong to it.')
        delete_confirmed(admin, site_delete)
        t.assertFalse(Site.all_objects.get(pk=north.pk).is_deleted)

        # 2.7 Production › Team: the people of a production department. The owner places an operator in Test Hall A and
        # gives the reader an employee row there; they are production people, listed under Production › Team, not in
        # Company › HR.
        def person(number, **fields):
            return admin.post(reverse('hr:production_employee_create'), {
                'employee_number': number, 'user': '', 'first_name': '', 'last_name': '', 'employment_type': 'staff',
                'joined_on': '2026-01-01', 'left_on': '', 'department': token(hall), 'title': 'Test operator',
                'from_day': '2026-01-01', **fields})
        t.assertEqual(person('E-1010', first_name='Test', last_name='Operator').status_code, 302)
        t.assertEqual(person('E-1011', user=reader.pk).status_code, 302)
        operator = Employee.objects.get(employee_number='E-1010')
        production = admin.get(reverse('hr:production_employee_list'))
        t.assertEqual(sorted(row.employee_number for row in production.context['objects']), ['E-1010', 'E-1011'])
        office = admin.get(reverse('hr:employee_list'))
        t.assertEqual(sorted(row.employee_number for row in office.context['objects']), ['E-1001', 'E-1002', 'E-1003'])
        # the lead manages Test Hall A: she plans the operator's Thursday there
        planned = lead_browser.post(reverse('hr:production_shiftassignment_create'), {
            'employee': operator.pk, 'day': '2026-11-19', 'shift': f['day_shift'].pk, 'note': 'Test note'})
        t.assertEqual(planned.status_code, 302)
        # the reader (a worker of Test Hall A with Crew) sees, under her own week, the operator's Thursday: his name,
        # the shift's code and times, nothing more (hr.read.CrewCell); the other days are empty
        week = reader_browser.get(reverse('hr:production_shiftassignment_list'), {'week': '2026-11-16'})
        crew = week.context['crew']
        t.assertEqual([(row.name, row.department) for row in crew.rows], [('Test Operator', 'Test Hall A')])
        cells = crew.rows[0].cells
        t.assertEqual([cell is not None for cell in cells], [False, False, False, True, False, False, False])
        t.assertEqual((cells[3].day, cells[3].shift_code, cells[3].starts_at, cells[3].ends_at),
                      (date(2026, 11, 19), 'TD', time(7), time(15)))
        # the Team overview line is for who leads production people: the lead (manager of Test Hall A), not the worker
        t.assertEqual(lead_browser.get(reverse('hr:production_overview')).status_code, 200)
        t.assertEqual(reader_browser.get(reverse('hr:production_overview')).status_code, 403)

        f.update(sea_site=sea_site, hall=hall, cages=cages, loop=loop, cage_line=cage_line, tank=tank, d_tank=d_tank,
                 pond=pond, cage=cage, reader_browser=reader_browser, operator=operator)

    # =====================================================================================================================
    # Chapter 3: equipment, its types and systems, a feeder's calibrations, parts, the planned service
    # =====================================================================================================================
    def chapter_03(self):
        t, f = self.test, self.facts
        admin, lead_browser, hall, loop = f['admin'], f['lead_browser'], f['hall'], f['loop']
        from core.models import AuditLog
        from core.testing import delete_confirmed
        from farm.models import Equipment, EquipmentType, FeederCalibration
        from farm.tests.helpers import rows_data
        from farm.tests.test_equipment import equipment_data
        from tasks.models import Task, TaskSeries
        from tasks.tests.test_series import series_data

        pump_type = EquipmentType.objects.get(code='pump-centrifugal')
        feeder_type = EquipmentType.objects.get(code='feeder-automatic')
        motor_type = EquipmentType.objects.get(code='pump-submersible')

        # 3.1 A pump of Test Hall A on Test Loop 1, primary, criticality 4, with its type's specifications. Every piece
        # serves at least one system (core/links.py: "Choose at least one.").
        made = admin.post(reverse('farm:equipment_create'), equipment_data(
            pump_type, hall, links=[(loop, True, 'main pump', 4)], specs={'flowRate': '120', 'head': '8'},
            name='Test main pump', code='tmp-1', serial_number='SN-0001'))
        t.assertEqual(made.status_code, 302)
        pump = Equipment.objects.get(code='TMP-1')
        t.assertEqual((pump.specifications['flowRate'], pump.specifications['head']), (120, 8))
        created = self.entries('equipment', AuditLog.Action.CREATE, entity_id=str(pump.pk)).get()
        t.assertEqual(created.changes['Systems'], [None, 'Test Loop 1 (TL1): primary, main pump, criticality 4'])
        # a negative flow is outside the type's bounds; a system of another site is not linked
        bad = admin.post(reverse('farm:equipment_create'), equipment_data(
            pump_type, hall, specs={'flowRate': '-1'}, name='Test bad pump', code='tbp-1'))
        t.assertIn('spec__pump-centrifugal__flowRate', bad.context['form'].errors)
        far = admin.post(reverse('farm:equipment_create'), equipment_data(
            pump_type, hall, links=[(f['cage_line'], True, '', 3)], specs={'flowRate': '10'}, name='Test far pump',
            code='tfp-1'))
        t.assertIn('systems', far.context['form'].errors)
        # the same serial number again: refused
        twice = admin.post(reverse('farm:equipment_create'), equipment_data(
            pump_type, hall, specs={'flowRate': '10'}, name='Test copy pump', code='tcp-1', serial_number='SN-0001'))
        t.assertEqual(twice.context['form'].errors['serial_number'], ['Other equipment already has this serial number.'])
        # rights: the lead has none on the equipment
        t.assertEqual(lead_browser.get(reverse('farm:equipment_create')).status_code, 403)

        # 3.2 A feeder and its calibrations: per feed size, the grams one shot dispenses and the silo.
        _saved(t, admin.post(reverse('farm:equipment_create'), equipment_data(
            feeder_type, hall, links=[(loop, True, 'feeding', 3)], specs={'capacity': '50', 'siloVolume': '200'},
            name='Test feeder', code='tfd-1')))
        feeder = Equipment.objects.get(code='TFD-1')
        calibrations = reverse('farm:equipment_calibrations', args=[feeder.pk])
        rows = [{'feed_size_mm': '3', 'label': 'Test starter', 'grams_per_dispensing': '25', 'silo_capacity_kg': '250',
                 'notes': ''},
                {'feed_size_mm': '4.5', 'label': 'Test grower', 'grams_per_dispensing': '40', 'silo_capacity_kg': '250',
                 'notes': ''}]
        _saved(t, admin.post(calibrations, rows_data('calibrations', rows, 0, feeder)))
        t.assertEqual(list(FeederCalibration.objects.filter(equipment=feeder).values_list(
            'feed_size_mm', 'grams_per_dispensing')), [(Decimal('3.00'), Decimal('25.00')), (Decimal('4.50'), Decimal('40.00'))])
        # a feeder with calibrations does not become a pump
        feeder.refresh_from_db()
        retyped = admin.post(reverse('farm:equipment_edit', args=[feeder.pk]), equipment_data(
            pump_type, hall, links=[(loop, True, 'feeding', 3)], specs={'flowRate': '10'}, name='Test feeder',
            code='TFD-1', version=str(feeder.version)))
        t.assertIn('equipment_type', retyped.context['form'].errors)

        # 3.3 Parts: a motor under the pump; the pump cannot be put under its own part.
        _saved(t, admin.post(reverse('farm:equipment_create'), equipment_data(
            motor_type, hall, links=[(loop, True, 'motor', 3)], specs={'flowRate': '10'}, name='Test pump motor',
            code='tpm-1', parent=str(pump.pk))))
        motor = Equipment.objects.get(code='TPM-1')
        t.assertEqual(motor.parent, pump)
        pump.refresh_from_db()
        looped = admin.post(reverse('farm:equipment_edit', args=[pump.pk]), equipment_data(
            pump_type, hall, links=[(loop, True, 'main pump', 4)], specs={'flowRate': '120', 'head': '8'},
            name='Test main pump', code='TMP-1', serial_number='SN-0001', parent=str(motor.pk),
            version=str(pump.version)))
        # the parent's choices leave out the pump's own parts, so the choice refuses (the model's nesting rule is the
        # backstop, held by farm/tests/test_equipment.py)
        t.assertEqual(looped.context['form'].errors['parent'],
                      ['Select a valid choice. That choice is not one of the available choices.'])

        # 3.4 Delete and restore: the pump takes its part along, and both come back together.
        delete_confirmed(admin, reverse('farm:equipment_delete', args=[pump.pk]))
        t.assertEqual(sorted(Equipment.all_objects.filter(pk__in=[pump.pk, motor.pk]).values_list('code', 'is_deleted')),
                      [('TMP-1', True), ('TPM-1', True)])
        restored = admin.post(reverse('admin:farm_equipment_changelist'),
                              {'action': 'restore', '_selected_action': [pump.pk]}, follow=True)
        t.assertIn('1 record restored.', flashed(restored))
        t.assertEqual(sorted(Equipment.objects.filter(pk__in=[pump.pk, motor.pk]).values_list('code', flat=True)),
                      ['TMP-1', 'TPM-1'])

        # 3.5 Maintenance: the pump's planned service is a recurring task placed on the pump, in the Maintenance
        # category. Every 7 days from Wednesday 18.11; the tasks are made 14 days ahead of the site's today (18.11 in
        # Oslo at 16:xx UTC): 18.11, 25.11 and 02.12 (the next, 09.12, is past 02.12).
        series = admin.post(reverse('tasks:taskseries_create'), series_data(
            pump, title='Test pump service', category='maintenance', frequency='daily', interval='7',
            starts_on='2026-11-18', assignees=[f['owner'].pk]))
        _saved(t, series)
        service = TaskSeries.objects.get(title='Test pump service')
        t.assertEqual(list(Task.objects.filter(series=service).order_by('due_date').values_list(
            'due_date', 'category', 'equipment')), [(date(2026, 11, 18), 'maintenance', pump.pk),
                                                    (date(2026, 11, 25), 'maintenance', pump.pk),
                                                    (date(2026, 12, 2), 'maintenance', pump.pk)])
        # the pump under maintenance and back: its status, logged each time
        # the pump's form as the page draws it (its systems' rows, the type's specifications, the hidden version), only
        # its status changed: what a person does
        for status in ('maintenance', 'operational'):
            url = reverse('farm:equipment_edit', args=[pump.pk])
            data = form_on(admin.get(url), 'code')
            t.assertEqual((data['code'], data['systems'], data['systems-primary'], data['spec__pump-centrifugal__flowRate']),
                          ('TMP-1', str(loop.pk), str(loop.pk), '120'))
            _saved(t, admin.post(url, {**data, 'status': status}))
        pump.refresh_from_db()
        t.assertEqual(pump.status, 'operational')
        statuses = [entry.changes.get('Status') for entry in
                    self.entries('equipment', AuditLog.Action.UPDATE, entity_id=str(pump.pk))]
        t.assertEqual(statuses, [[{'msgid': 'Operational'}, {'msgid': 'Maintenance'}],
                                 [{'msgid': 'Maintenance'}, {'msgid': 'Operational'}]])

        f.update(pump=pump, feeder=feeder, motor=motor, service=service)
