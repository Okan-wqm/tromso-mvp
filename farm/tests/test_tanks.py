"""Tanks, ponds & cages: the units fish are held in, checked through the pages against the stored rows."""
from datetime import date
from decimal import Decimal
from itertools import product
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from core import access, database, dbgrid, navigation, softdelete
from core.audit import message
from core.models import AuditLog, PlatformSettings, Profile

from .. import withdrawal_gate as gate
from ..forms.tank import TankForm
from ..models import ProductionDepartment, SamplingPoint, Site, StockMovement, System, Tank
from ..models.tank import NEEDS_FISH, STARTING_STATUSES, TRANSITIONS
from ..stock import services
from .helpers import always_in, leave_without_site, role, stock_fish
from core.testing import delete_confirmed

Status = Tank.Status
UNIT_MANAGER = (
    'view_tank', 'add_tank', 'change_tank', 'delete_tank', 'view_site', 'delete_site', 'view_productiondepartment',
    'delete_productiondepartment', 'view_system', 'change_system', 'delete_system', 'view_auditlog',
)
# What each kind's part of the dialog posts by default.
KIND_DATA = {
    'tank': {'shape': 'circular', 'material': 'fiberglass', 'diameter': '2', 'depth': '1.5', 'water_depth': '',
             'max_density_kg_m3': '60'},
    'pond': {'pond_type': 'earthen', 'water_source': '', 'surface_area_m2': '1000', 'depth': '1.5', 'max_depth': '',
             'water_depth': '', 'liner_type': '', 'max_density_kg_m3': '3'},
    'cage': {'cage_type': 'floating', 'shape': 'circular', 'diameter': '50', 'depth': '20', 'net_material': '',
             'mesh_size_mm': '', 'frame_type': '', 'max_density_kg_m3': '25'},
}
# What each kind needs when made directly.
KIND_FIELDS = {
    'tank': {'shape': 'circular', 'material': 'fiberglass', 'diameter': Decimal('2'), 'depth': Decimal('1.5'),
             'max_density_kg_m3': Decimal('60')},
    'pond': {'pond_type': 'earthen', 'surface_area_m2': Decimal('1000'), 'depth': Decimal('1.5'),
             'max_density_kg_m3': Decimal('2')},
    'cage': {'cage_type': 'floating', 'shape': 'circular', 'diameter': Decimal('50'), 'depth': Decimal('20'),
             'max_density_kg_m3': Decimal('20')},
}


def unit_data(department, kind='tank', **overrides):
    """What the unit dialog posts."""
    data = {
        'name': 'Start tank 1', 'code': 't-01', 'kind': kind, 'status': 'preparing', 'status_reason': '',
        'water_type': 'freshwater', 'regulatory_unit_id': '', 'production_department': str(department.pk),
        'system': '', 'installation_date': '', 'description': '', 'notes': '',
        **KIND_DATA[kind],
    }
    data.update(overrides)
    return data


class TankTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('ali', 'ali@example.com', 'eski-sifre-123')
        self.user.groups.add(role('Unit manager', *UNIT_MANAGER))
        self.client.force_login(self.user)
        self.bergen = Site.objects.create(name='Bergen', code='BG')
        self.tromso = Site.objects.create(name='Tromso', code='TR')
        self.hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        self.hall_b = ProductionDepartment.objects.create(site=self.bergen, name='Hall B', code='HB')
        self.sea = ProductionDepartment.objects.create(site=self.tromso, name='Sea', code='SE')
        self.ras = System.objects.create(site=self.bergen, name='RAS 1', code='R1')
        self.ras_a = System.objects.create(site=self.bergen, name='RAS A', code='RA', production_department=self.hall)
        self.cage_line = System.objects.create(site=self.tromso, name='Cage line', code='CL')

    def make(self, kind='tank', name='Tank', code='T1', department=None, **fields):
        values = {'water_type': 'freshwater', **KIND_FIELDS[kind], **fields}
        return Tank.objects.create(name=name, code=code, kind=kind, production_department=department or self.hall,
                                   **values)

    def post(self, data, unit=None):
        url = reverse('farm:tank_edit', args=[unit.pk]) if unit else reverse('farm:tank_create')
        return self.client.post(url, data)

    def errors(self, data, unit=None):
        response = self.post(data, unit)
        self.assertEqual(response.status_code, 200, 'the form was expected to be refused')
        return response.context['form'].errors

    def draft(self, data, unit=None):
        url = reverse('farm:tank_edit', args=[unit.pk]) if unit else reverse('farm:tank_create')
        return self.client.post(url, data).context['form']


class TankRoundTripTests(TankTestCase):
    def test_a_tank_create_read_edit_delete(self):
        # Create
        self.post(unit_data(self.hall, system=str(self.ras_a.pk), status='fallow', status_reason='Rested',
                            water_type='saltwater', regulatory_unit_id='K-17', water_depth='1.2',
                            installation_date='2026-03-01', description='Start feeding', notes='Check the outlet'))
        tank = Tank.objects.get()
        self.assertEqual(
            (tank.name, tank.code, tank.kind, tank.status, tank.status_reason, tank.water_type, tank.regulatory_unit_id,
             tank.production_department, tank.system, tank.shape, tank.material, tank.diameter, tank.length, tank.width,
             tank.depth, tank.water_depth, tank.max_density_kg_m3, tank.installation_date, tank.description, tank.notes,
             tank.created_by, tank.version),
            ('Start tank 1', 'T-01', 'tank', 'fallow', 'Rested', 'saltwater', 'K-17', self.hall, self.ras_a, 'circular',
             'fiberglass', Decimal('2.00'), None, None, Decimal('1.50'), Decimal('1.20'), Decimal('60.00'),
             date(2026, 3, 1), 'Start feeding', 'Check the outlet', self.user, 1))
        self.assertEqual((tank.volume_m3, tank.water_volume_m3, tank.max_biomass_kg),
                         (Decimal('4.712'), Decimal('3.770'), Decimal('226.20')))
        self.assertIsNotNone(tank.status_changed_at)

        # Read: listed, and the edit form is filled from the database
        response = self.client.get(reverse('farm:tank_list'))
        self.assertEqual([unit.pk for unit in response.context['objects']], [tank.pk])
        self.assertContains(response, 'Start tank 1')
        self.assertContains(response, '<span class="badge badge-fallow">Fallow</span>', html=True)
        form = self.client.get(reverse('farm:tank_edit', args=[tank.pk])).context['form']
        self.assertEqual((form['kind'].value(), form['shape'].value(), form['diameter'].value(),
                          form['water_depth'].value(), form['system'].value(), form['volume_m3'].value(),
                          form['freeboard'].value(), form['max_biomass_kg'].value()),
                         ('tank', 'circular', Decimal('2.00'), Decimal('1.20'), self.ras_a.pk, '4.712', '0.30', '226.20'))

        # Edit: another shape, its measures, and a status it can move to
        self.post(unit_data(self.hall, name='Start tank 1b', code='t-01', shape='rectangular', diameter='',
                            length='4', width='2', depth='1', water_depth='', status='preparing',
                            max_density_kg_m3='50', water_type='saltwater', version='1'), tank)
        tank.refresh_from_db()
        self.assertEqual((tank.name, tank.shape, tank.diameter, tank.length, tank.width, tank.depth, tank.water_depth,
                          tank.status, tank.version, tank.updated_by),
                         ('Start tank 1b', 'rectangular', None, Decimal('4.00'), Decimal('2.00'), Decimal('1.00'), None,
                          'preparing', 2, self.user))
        self.assertEqual((tank.volume_m3, tank.water_volume_m3, tank.max_biomass_kg),
                         (Decimal('8.000'), None, Decimal('400.00')))

        # Delete: hidden, kept for a restore
        delete_confirmed(self.client, reverse('farm:tank_delete', args=[tank.pk]))
        self.assertFalse(Tank.objects.exists())
        self.assertTrue(Tank.all_objects.get().is_deleted)

    def test_a_pond_create_read_edit_delete(self):
        self.post(unit_data(self.hall, 'pond', name='Pond 4', code='p-4', pond_type='lined', liner_type='hdpe',
                            liner_thickness_mm='1.5', water_source='river', surface_area_m2='2500', depth='1.8',
                            max_depth='2.5', water_depth='1.6', max_density_kg_m3='3'))
        pond = Tank.objects.get()
        self.assertEqual(
            (pond.kind, pond.pond_type, pond.liner_type, pond.liner_thickness_mm, pond.water_source,
             pond.surface_area_m2, pond.depth, pond.max_depth, pond.water_depth, pond.shape, pond.material,
             pond.diameter),
            ('pond', 'lined', 'hdpe', Decimal('1.50'), 'river', Decimal('2500.00'), Decimal('1.80'), Decimal('2.50'),
             Decimal('1.60'), '', '', None))
        self.assertEqual((pond.volume_m3, pond.water_volume_m3, pond.max_biomass_kg),
                         (Decimal('4500.000'), Decimal('4000.000'), Decimal('12000.00')))
        form = self.client.get(reverse('farm:tank_edit', args=[pond.pk])).context['form']
        self.assertEqual((form['surface_area_m2'].value(), form['liner_type'].value()), (Decimal('2500.00'), 'hdpe'))
        self.assertNotIn('diameter', form.fields)

        # An earthen pond has no membrane: the liner is cleared with the type, and so is the thickness
        self.post(unit_data(self.hall, 'pond', name='Pond 4', code='p-4', pond_type='earthen', liner_type='clay',
                            surface_area_m2='2500', depth='1.8', max_density_kg_m3='3', version='1'), pond)
        pond.refresh_from_db()
        self.assertEqual((pond.pond_type, pond.liner_type, pond.liner_thickness_mm, pond.water_source,
                          pond.max_depth, pond.water_volume_m3),
                         ('earthen', 'clay', None, '', None, None))
        delete_confirmed(self.client, reverse('farm:tank_delete', args=[pond.pk]))
        self.assertTrue(Tank.all_objects.get().is_deleted)

    def test_a_cage_create_read_edit_delete(self):
        self.post(unit_data(self.sea, 'cage', name='Merd 3', code='m-3', system=str(self.cage_line.pk),
                            water_type='saltwater', cage_type='submersible', shape='square', length='20',
                            depth='15', max_submersion_depth='25', net_material='nylon', mesh_size_mm='22.5',
                            frame_type='steel', max_density_kg_m3='25'))
        cage = Tank.objects.get()
        self.assertEqual(
            (cage.kind, cage.cage_type, cage.shape, cage.length, cage.width, cage.depth, cage.max_submersion_depth,
             cage.net_material, cage.mesh_size_mm, cage.frame_type, cage.water_depth, cage.system),
            ('cage', 'submersible', 'square', Decimal('20.00'), Decimal('20.00'), Decimal('15.00'), Decimal('25.00'),
             'nylon', Decimal('22.5'), 'steel', None, self.cage_line))
        self.assertEqual((cage.volume_m3, cage.water_volume_m3, cage.max_biomass_kg),
                         (Decimal('6000.000'), None, Decimal('150000.00')))
        form = self.client.get(reverse('farm:tank_edit', args=[cage.pk])).context['form']
        self.assertEqual((form['length'].label, form['depth'].label), ('Side (m)', 'Net depth (m)'))
        self.assertNotIn('width', form.fields)
        self.assertNotIn('water_depth', form.fields)

        # A floating cage is not lowered: its submersion depth goes
        self.post(unit_data(self.sea, 'cage', name='Merd 3', code='m-3', water_type='saltwater', cage_type='floating',
                            shape='circular', diameter='50.93', depth='30', max_density_kg_m3='25', version='1'), cage)
        cage.refresh_from_db()
        self.assertEqual((cage.cage_type, cage.shape, cage.diameter, cage.length, cage.width,
                          cage.max_submersion_depth, cage.net_material, cage.system),
                         ('floating', 'circular', Decimal('50.93'), None, None, None, '', None))
        delete_confirmed(self.client, reverse('farm:tank_delete', args=[cage.pk]))
        self.assertTrue(Tank.all_objects.get().is_deleted)

    def test_every_optional_field_can_be_cleared(self):
        tank = self.make(system=self.ras, status_reason='x', regulatory_unit_id='K-1', water_depth=Decimal('1'),
                         installation_date=date(2026, 1, 1), description='d', notes='n')
        self.post(unit_data(self.hall, name='Tank', code='T1', version='1'), tank)
        tank.refresh_from_db()
        self.assertEqual((tank.system, tank.status_reason, tank.regulatory_unit_id, tank.water_depth,
                          tank.water_volume_m3, tank.installation_date, tank.description, tank.notes),
                         (None, '', '', None, None, None, '', ''))
        pond = self.make('pond', name='Pond', code='P1', water_source='well', max_depth=Decimal('2'),
                         liner_type='clay', water_depth=Decimal('1'))
        self.post(unit_data(self.hall, 'pond', name='Pond', code='P1', version='1'), pond)
        pond.refresh_from_db()
        self.assertEqual((pond.water_source, pond.max_depth, pond.liner_type, pond.water_depth), ('', None, '', None))
        cage = self.make('cage', name='Cage', code='C1', net_material='nylon', mesh_size_mm=Decimal('10'),
                         frame_type='hdpe')
        self.post(unit_data(self.hall, 'cage', name='Cage', code='C1', version='1'), cage)
        cage.refresh_from_db()
        self.assertEqual((cage.net_material, cage.mesh_size_mm, cage.frame_type), ('', None, ''))

    def test_the_form_opens_in_the_dialog_with_its_tabs(self):
        response = self.client.get(reverse('farm:tank_create'), headers={'X-Modal': '1'})
        self.assertContains(response, 'class="modal-head"')
        for tab in ('general', 'location', 'dimensions', 'capacity', 'details'):
            self.assertContains(response, f'data-tab="{tab}"')
        self.assertContains(response, 'Choose the kind first: its dimensions are asked here.')
        self.assertNotContains(response, 'name="volume_m3"')


class VolumeTests(TankTestCase):
    """The database works the volumes out from the measures (Tank.water_surface)."""

    def test_each_shape_with_known_numbers(self):
        cases = [
            # π·(2/2)²·1.5; water π·1²·1.2
            ('tank', {'shape': 'circular', 'diameter': 2, 'depth': '1.5', 'water_depth': '1.2'}, '4.712', '3.770'),
            ('tank', {'shape': 'rectangular', 'diameter': None, 'length': 4, 'width': 2, 'depth': 1}, '8.000', None),
            ('tank', {'shape': 'square', 'diameter': None, 'length': 3, 'depth': 2}, '18.000', None),
            # an ellipse with axes 4 and 2: π·2·1·1
            ('tank', {'shape': 'oval', 'diameter': None, 'length': 4, 'width': 2, 'depth': 1}, '6.283', None),
            ('tank', {'shape': 'raceway', 'diameter': None, 'length': 30, 'width': 3, 'depth': 1}, '90.000', None),
            # (10 − 2)·2 + π·(2/2)², times 1
            ('tank', {'shape': 'd_end', 'diameter': None, 'length': 10, 'width': 2, 'depth': 1}, '19.142', None),
            # entered; the water volume in proportion to the depth
            ('tank', {'shape': 'other', 'diameter': None, 'stated_volume_m3': '12.5', 'depth': '2.5',
                      'water_depth': 2}, '12.500', '10.000'),
            ('pond', {'surface_area_m2': 1000, 'depth': '1.5', 'water_depth': '1.2'}, '1500.000', '1200.000'),
            # a 160 m ring is 50.93 m across: π·25.465²·20
            ('cage', {'diameter': '50.93', 'depth': 20}, '40744.335', None),
            ('cage', {'shape': 'square', 'diameter': None, 'length': 20, 'depth': 15}, '6000.000', None),
        ]
        for index, (kind, fields, volume, water) in enumerate(cases):
            with self.subTest(kind=kind, fields=fields):
                unit = self.make(kind, code=f'U{index}', **{
                    name: value if name == 'shape' or value is None else Decimal(str(value))
                    for name, value in fields.items()})
                unit.refresh_from_db()
                self.assertEqual(unit.volume_m3, Decimal(volume))
                self.assertEqual(unit.water_volume_m3, None if water is None else Decimal(water))

    def test_the_max_biomass_is_the_effective_volume_at_the_max_density(self):
        tank = self.make(max_density_kg_m3=Decimal('60'))
        self.assertEqual(tank.max_biomass_kg, Decimal('282.72'))    # 4.712 m³ · 60
        tank.water_depth = Decimal('1.2')
        tank.save()
        self.assertEqual(tank.max_biomass_kg, Decimal('226.20'))    # 3.770 m³ · 60
        tank.max_density_kg_m3 = Decimal('80')
        tank.save()
        self.assertEqual(Tank.objects.get().max_biomass_kg, Decimal('301.60'))

    def test_clearing_the_water_depth_clears_the_water_volume(self):
        tank = self.make(water_depth=Decimal('1'))
        self.assertEqual(tank.water_volume_m3, Decimal('3.142'))
        self.post(unit_data(self.hall, name='Tank', code='T1', water_depth='', version='1'), tank)
        tank.refresh_from_db()
        self.assertEqual((tank.water_depth, tank.water_volume_m3, tank.max_biomass_kg), (None, None, Decimal('282.72')))

    def test_a_derived_value_cannot_be_written(self):
        tank = self.make()
        with self.assertRaises(ProgrammingError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('UPDATE tanks SET volume_m3 = 1 WHERE id = %s', [tank.pk])
        # Whatever writes the measures, the database recalculates.
        Tank.objects.filter(pk=tank.pk).update(depth=Decimal('3'))
        self.assertEqual(Tank.objects.get().volume_m3, Decimal('9.425'))

    def test_only_a_shape_of_its_own_has_its_volume_entered(self):
        form = self.draft({'_draft': 'shape', 'kind': 'tank', 'shape': 'other'})
        self.assertTrue(form.fields['stated_volume_m3'].required)
        self.assertEqual(form.fields['stated_volume_m3'].label, 'Volume (m³)')
        self.assertNotIn('stated_volume_m3', self.draft({'_draft': 'shape', 'kind': 'tank', 'shape': 'oval'}).fields)
        errors = self.errors(unit_data(self.hall, shape='other', diameter=''))
        self.assertEqual(errors['stated_volume_m3'], ['This field is required.'])

    def test_the_freeboard_is_shown_not_stored(self):
        tank = self.make(depth=Decimal('2'), water_depth=Decimal('1.75'))
        self.assertEqual(tank.freeboard, Decimal('0.25'))
        self.assertNotIn('freeboard', [field.name for field in Tank._meta.concrete_fields])


class OwnStaleEditTests(TankTestCase):
    """A resend of the person's own edit of an empty unit of shape Other that changes only its stated volume (the
    volumes the database works out from it still hold the old one on the unsaved record): a change that was not
    saved, never "already saved" (review D6-2)."""

    def test_a_stated_volume_changed_alone_is_a_change_not_saved(self):
        unit = self.make(code='T1', name='Tank')
        first = unit_data(self.hall, name='Tank', code='T1', shape='other', diameter='', stated_volume_m3='120',
                          depth='2.5', version='1')
        saved = self.post(first, unit)
        self.assertEqual(saved.status_code, 302, saved.context and saved.context['form'].errors)
        self.client.get(saved['Location'])                   # its flash read
        again = self.post({**first, 'stated_volume_m3': '125'}, unit)
        said = [(message.level_tag, str(message)) for message in get_messages(again.wsgi_request)]
        self.assertEqual(said[0][0], 'warning', said)
        self.assertTrue(said[0][1].startswith('Your earlier save of this'), said)
        unit.refresh_from_db()
        self.assertEqual(unit.stated_volume_m3, Decimal('120'))


class MeasureValidationTests(TankTestCase):
    def test_name_code_kind_water_type_department_and_density_are_required(self):
        errors = self.errors({**unit_data(self.hall, name='', code='', water_type='', production_department='',
                                          max_density_kg_m3=''), 'kind': ''})
        self.assertEqual(set(errors), {'name', 'code', 'kind', 'water_type', 'production_department',
                                       'max_density_kg_m3'})
        errors = self.errors(unit_data(self.hall, shape='', material='', depth=''))
        self.assertEqual(set(errors), {'shape', 'material', 'depth'})
        errors = self.errors(unit_data(self.hall, 'pond', pond_type='', surface_area_m2=''))
        self.assertEqual(set(errors), {'pond_type', 'surface_area_m2'})
        errors = self.errors(unit_data(self.hall, 'cage', cage_type='', shape='', depth=''))
        self.assertEqual(set(errors), {'cage_type', 'shape', 'depth'})

    def test_each_shape_needs_its_measures(self):
        for shape, missing in [('circular', {'diameter'}), ('rectangular', {'length', 'width'}),
                               ('square', {'length'}), ('d_end', {'length', 'width'})]:
            with self.subTest(shape=shape):
                errors = self.errors(unit_data(self.hall, shape=shape, diameter='', length='', width=''))
                self.assertEqual(set(errors), missing)

    def test_the_water_cannot_stand_above_the_depth(self):
        errors = self.errors(unit_data(self.hall, depth='1.5', water_depth='1.6'))
        self.assertEqual(errors['water_depth'], ['The water cannot stand higher than the depth.'])
        errors = self.errors(unit_data(self.hall, depth='1.5', water_depth='0'))
        self.assertEqual(errors['water_depth'], ['Leave the water depth empty, or give one above 0.'])
        self.post(unit_data(self.hall, depth='1.5', water_depth='1.5'))
        self.assertEqual(Tank.objects.get().water_depth, Decimal('1.50'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(code='T2', water_depth=Decimal('2'))

    def test_a_ponds_deepest_point_is_not_above_its_average_depth(self):
        errors = self.errors(unit_data(self.hall, 'pond', depth='1.5', max_depth='1.2'))
        self.assertEqual(errors['max_depth'], ['The deepest point cannot be shallower than the average depth.'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make('pond', max_depth=Decimal('1'))

    def test_an_oval_and_a_d_ended_tank_are_longer_than_wide(self):
        for shape in ('oval', 'd_end'):
            with self.subTest(shape=shape):
                errors = self.errors(unit_data(self.hall, shape=shape, diameter='', length='2', width='3'))
                self.assertEqual(errors['width'], ['The width cannot be more than the length.'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tank.objects.filter(pk=self.make(shape='d_end', diameter=None, length=Decimal('5'),
                                             width=Decimal('2')).pk).update(width=Decimal('6'))

    def test_a_squares_width_is_its_side(self):
        self.post(unit_data(self.hall, shape='square', diameter='', length='3', width='99'))
        tank = Tank.objects.get()
        self.assertEqual((tank.length, tank.width), (Decimal('3.00'), Decimal('3.00')))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tank.objects.filter(pk=tank.pk).update(width=Decimal('4'))

    def test_bounds_follow_the_kind(self):
        # A net is far deeper than a tank: 40 m is a cage's depth, not a tank's.
        self.assertIn('depth', self.errors(unit_data(self.hall, depth='21')))
        self.post(unit_data(self.sea, 'cage', depth='40', water_type='saltwater', max_density_kg_m3='25'))
        self.assertEqual(Tank.objects.get().depth, Decimal('40.00'))
        self.assertIn('depth', self.errors(unit_data(self.sea, 'cage', code='c-2', depth='101')))
        self.assertIn('diameter', self.errors(unit_data(self.hall, diameter='51')))
        self.assertIn('max_density_kg_m3', self.errors(unit_data(self.hall, max_density_kg_m3='501')))
        self.assertIn('max_density_kg_m3', self.errors(unit_data(self.hall, 'pond', max_density_kg_m3='51')))
        self.assertIn('max_density_kg_m3', self.errors(unit_data(self.hall, 'cage', max_density_kg_m3='301')))
        self.assertIn('max_density_kg_m3', self.errors(unit_data(self.hall, max_density_kg_m3='0')))
        form = self.draft({'_draft': 'kind', 'kind': 'cage'})
        self.assertIn('From 1 to 100.', str(form.fields['depth'].help_text))
        # The database holds the same bounds.
        for fields in ({'depth': Decimal('25')}, {'max_density_kg_m3': Decimal('600')}):
            with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                self.make(code='X', **fields)

    def test_a_square_side_has_the_bounds_of_both_sides(self):
        errors = self.errors(unit_data(self.hall, shape='square', diameter='', length='60'))
        self.assertEqual(errors['length'], ['Ensure this value is less than or equal to 50.'])

    def test_liners(self):
        errors = self.errors(unit_data(self.hall, 'pond', pond_type='lined', liner_type=''))
        self.assertEqual(errors['liner_type'], ['This field is required.'])
        errors = self.errors(unit_data(self.hall, 'pond', pond_type='earthen', liner_type='hdpe'))
        self.assertIn('Select a valid choice', errors['liner_type'][0])
        errors = self.errors(unit_data(self.hall, 'pond', pond_type='lined', liner_type='hdpe', liner_thickness_mm='12'))
        self.assertEqual(errors['liner_thickness_mm'], ['This liner is 0.2 to 5 mm thick.'])
        self.post(unit_data(self.hall, 'pond', pond_type='lined', liner_type='concrete', liner_thickness_mm='120'))
        self.assertEqual(Tank.objects.get().liner_thickness_mm, Decimal('120.00'))
        for fields in ({'pond_type': 'earthen', 'liner_type': 'hdpe'}, {'pond_type': 'lined', 'liner_type': ''},
                       {'pond_type': 'lined', 'liner_type': 'pvc', 'liner_thickness_mm': Decimal('30')}):
            with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                Tank.objects.filter(pk=Tank.objects.get().pk).update(**fields)

    def test_fields_another_kind_has_stay_empty_in_the_database(self):
        tank = self.make()
        for fields in ({'surface_area_m2': 5}, {'cage_type': 'floating'}, {'material': ''}, {'shape': 'oval'},
                       {'max_submersion_depth': 3}, {'kind': 'pond'}):
            with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                Tank.objects.filter(pk=tank.pk).update(**fields)

    def test_the_model_tidies_what_its_kind_does_not_use(self):
        tank = self.make(surface_area_m2=Decimal('9'), cage_type='floating', length=Decimal('4'))
        self.assertEqual((tank.surface_area_m2, tank.cage_type, tank.length), (None, '', None))


class ShallowerTests(TankTestCase):
    """FAC-7 through the unit's page, for each kind: each has other depths (a pond its deepest point, a cage how deep it is
    lowered), and the stored ones are read for every one of them."""

    # kind -> what is posted: (as made, shallower, how deep the point is that is then too deep)
    DEPTHS = {'tank': ({'depth': '3'}, {'depth': '2'}, '2.5'),
              'pond': ({'depth': '1.5', 'max_depth': '3'}, {'depth': '1.5', 'max_depth': '2'}, '2.5'),
              'cage': ({'cage_type': 'submersible', 'depth': '20', 'max_submersion_depth': '30'},
                       {'cage_type': 'submersible', 'depth': '20', 'max_submersion_depth': '10'}, '25')}

    def test_a_unit_of_each_kind_is_made_shallower_unless_an_active_point_is_deeper(self):
        for number, (kind, (made, shallower, below)) in enumerate(self.DEPTHS.items(), 1):
            with self.subTest(kind=kind):
                department = self.sea if kind == 'cage' else self.hall
                data = unit_data(department, kind, name=f'Unit {number}', code=f'U-{number}', **made)
                self.post(data)
                unit = Tank.objects.get(code=f'U-{number}')
                point = SamplingPoint.objects.create(unit=unit, name='Deep', kind='depth', depth_m=Decimal(below))
                errors = self.errors({**data, **shallower, 'version': '1'}, unit)
                self.assertEqual(list(errors), ['depth'])
                self.assertIn('Its sampling points are deeper: Deep (', errors['depth'][0])
                point.soft_delete(self.user)
                self.post({**data, **shallower, 'version': '1'}, unit)
                unit.refresh_from_db()
                deepest = max(Decimal(value) for name, value in shallower.items() if 'depth' in name)
                self.assertEqual((unit.version, unit.deepest()), (2, deepest))


class DraftTests(TankTestCase):
    """The kind, the shape, the pond type and the cage type render the form again (TabbedForm.refresh_on)."""

    def test_they_ask_for_a_new_form(self):
        html = self.client.get(reverse('farm:tank_create')).content.decode()
        self.assertIn('name="kind" data-refresh="_draft"', html)
        self.assertEqual(html.count('data-refresh="_draft"'), 1)      # the others come with a kind
        response = self.client.post(reverse('farm:tank_create'), {'_draft': 'kind', 'kind': 'cage'})
        self.assertEqual(response.content.decode().count('data-refresh="_draft"'), 3)    # kind, cage type, shape

    def test_each_kind_shows_its_own_fields(self):
        expected = {
            'tank': ['shape', 'material', 'depth', 'water_depth'],
            'pond': ['pond_type', 'water_source', 'surface_area_m2', 'depth', 'max_depth', 'water_depth', 'liner_type'],
            'cage': ['cage_type', 'shape', 'depth', 'net_material', 'mesh_size_mm', 'frame_type'],
        }
        for kind, names in expected.items():
            with self.subTest(kind=kind):
                form = self.draft({'_draft': 'kind', 'kind': kind})
                (tab,) = [tab for tab in form.tab_list() if tab['key'] == 'dimensions']
                self.assertEqual([field.name for fieldset in tab['fieldsets'] for field in fieldset['fields']], names)
        cage = self.draft({'_draft': 'cage_type', 'kind': 'cage', 'cage_type': 'submersible', 'shape': 'circular'})
        self.assertIn('max_submersion_depth', cage.fields)
        self.assertEqual([value for value, _ in cage.fields['shape'].choices], ['', 'circular', 'square'])
        lined = self.draft({'_draft': 'pond_type', 'kind': 'pond', 'pond_type': 'lined'})
        self.assertEqual([value for value, _ in lined.fields['liner_type'].choices], ['', 'hdpe', 'pvc', 'epdm', 'concrete'])
        self.assertIn('liner_thickness_mm', lined.fields)

    def test_the_form_comes_back_on_the_tab_of_the_field_that_changed(self):
        response = self.client.post(reverse('farm:tank_create'), {'_draft': 'shape', 'kind': 'tank', 'shape': 'oval',
                                                                  'name': 'Oval 1', 'length': '4'})
        self.assertEqual(response.context['open_tab'], 'dimensions')
        self.assertContains(response, 'data-open="dimensions"')
        form = response.context['form']
        self.assertEqual((form['name'].value(), form['length'].value(), form['length'].label),
                         ('Oval 1', '4', 'Long axis (m)'))
        self.assertNotContains(response, 'errorlist')
        self.assertFalse(Tank.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_a_kind_cannot_be_changed_on_an_existing_unit(self):
        tank = self.make()
        self.post({**unit_data(self.hall, name='Tank', code='T1', version='1'), 'kind': 'pond', 'surface_area_m2': '100'},
                  tank)
        tank.refresh_from_db()
        # nothing the form may change changed: nothing written, no version stepped (core.crud, review R8-1)
        self.assertEqual((tank.kind, tank.diameter, tank.surface_area_m2, tank.version), ('tank', Decimal('2.00'), None, 1))


class LocationTests(TankTestCase):
    def test_the_system_must_be_live(self):
        self.ras.soft_delete(self.user)
        self.assertIn('system', self.errors(unit_data(self.hall, system=str(self.ras.pk))))
        tank = self.make()
        tank.system = System.all_objects.get(pk=self.ras.pk)
        with self.assertRaisesMessage(ValidationError, 'This system is deleted.'):
            tank.full_clean()

    def test_the_system_must_be_on_the_departments_site(self):
        errors = self.errors(unit_data(self.hall, system=str(self.cage_line.pk)))
        self.assertEqual(errors['system'], ['The system is on another site than the production department.'])

    def test_a_system_of_a_production_department_takes_only_its_units(self):
        errors = self.errors(unit_data(self.hall_b, system=str(self.ras_a.pk)))
        self.assertEqual(errors['system'], ['The system belongs to another production department: Hall A (HA).'])
        self.post(unit_data(self.hall_b, system=str(self.ras.pk)))
        self.assertEqual(Tank.objects.get().system, self.ras)

    def test_a_department_without_a_site_takes_no_unit_until_it_is_on_one(self):
        # Only a department a deleted site left without one before that was refused (F-212).
        unit = self.make(department=self.hall_b)
        orphan = leave_without_site(self.hall_b)
        self.assertNotIn(orphan, self.client.get(reverse('farm:tank_create')).context['form']
                         .fields['production_department'].queryset)
        self.assertIn('production_department', self.errors(unit_data(orphan, code='t-02')))
        offered = self.client.get(reverse('farm:tank_edit', args=[unit.pk])).context['form'].fields['production_department']
        self.assertIn(orphan, offered.queryset)
        self.assertEqual(offered.label_from_instance(orphan), 'Hall B (no site)')
        errors = self.errors(unit_data(orphan, system=str(self.ras.pk), version='1'), unit)
        self.assertEqual(errors['production_department'],
                         ['This production department is not on any site; choose one that is.'])
        self.assertNotIn('system', errors)
        self.post(unit_data(self.hall, code='T1', version='1'), unit)
        unit.refresh_from_db()
        self.assertEqual(unit.production_department, self.hall)

    def test_the_systems_offered_know_their_departments(self):
        form = self.client.get(reverse('farm:tank_create')).context['form']
        html = form['system'].as_widget()
        self.assertIn('data-depends-on="production_department"', html)
        self.assertIn(f'value="{self.ras_a.pk}" data-group="{self.hall.pk}"', html)
        self.assertIn(f'data-group="{" ".join(sorted([str(self.hall.pk), str(self.hall_b.pk)]))}"', html)
        labels = form['production_department'].as_widget()
        self.assertIn('Bergen · Hall A', labels)
        self.assertNotIn('(no site)', labels)

    def test_a_system_cannot_move_to_another_department_while_units_of_another_are_in_it(self):
        self.make(system=self.ras, department=self.hall_b)
        response = self.client.post(reverse('farm:system_edit', args=[self.ras.pk]), {
            'name': 'RAS 1', 'code': 'R1', 'type': 'other', 'status': 'operational', 'site': str(self.bergen.pk),
            'production_department': str(self.hall.pk), 'parent': '', 'description': '', 'total_volume_m3': '',
            'max_biomass_kg': '', 'version': '1'})
        self.assertEqual(response.context['form'].errors['production_department'],
                         ['Units of another production department are in it: Tank (T1). Take them out of the system '
                          'first.'])


class UniquenessTests(TankTestCase):
    def test_the_code_is_unique_among_live_units(self):
        old = self.make(code='T-01')
        self.assertEqual(self.errors(unit_data(self.hall))['code'], ['Another unit already uses this code.'])
        old.soft_delete(self.user)
        self.post(unit_data(self.hall))
        self.assertEqual(Tank.objects.get().code, 'T-01')

    def test_a_regulatory_unit_id_is_unique_among_the_live_units_of_a_site_when_given(self):
        # The number is the locality's (merd 1 on two sites is two units, OUR-07).
        self.make(code='A', regulatory_unit_id='K-7')
        self.make(code='B')
        message = ['Another unit of the site already has this regulatory unit ID.']
        self.assertEqual(self.errors(unit_data(self.hall, regulatory_unit_id='K-7'))['regulatory_unit_id'], message)
        # Another production department of the same site: the same site, refused by clean().
        self.assertEqual(self.errors(unit_data(self.hall_b, regulatory_unit_id='K-7'))['regulatory_unit_id'], message)
        self.post(unit_data(self.hall))
        self.assertEqual(Tank.objects.filter(regulatory_unit_id='').count(), 2)
        # Another site may use the number.
        self.post(unit_data(self.sea, code='S-1', regulatory_unit_id='K-7'))
        self.assertEqual(Tank.objects.filter(regulatory_unit_id='K-7').count(), 2)
        # The database holds it per production department, all a constraint can see.
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(code='C', regulatory_unit_id='K-7')

    def test_a_department_moving_site_keeps_its_units_numbers_unique(self):
        self.make(code='A', regulatory_unit_id='K-7')
        cage = self.make(code='S1', department=self.sea, regulatory_unit_id='K-7')
        self.sea.site = self.bergen
        with self.assertRaises(ValidationError) as caught:
            self.sea.full_clean()
        self.assertEqual(caught.exception.message_dict['site'], ['The site has units numbered K-7 already.'])
        cage.regulatory_unit_id = 'K-8'
        cage.save()
        self.sea.full_clean()


class StatusTests(TankTestCase):
    def test_every_transition_of_the_source_and_no_other(self):
        allowed = {(old, new) for old, targets in TRANSITIONS.items() for new in targets}
        for index, (old, new) in enumerate(product(Status.values, Status.values)):
            if old == new:
                continue
            with self.subTest(old=old, new=new):
                unit = self.make(code=f'S{index}', status=old)
                unit.status = new
                # Fish where the new status needs them (active, harvesting), none where it needs none.
                with mock.patch.object(Tank, 'has_stock', return_value=new in NEEDS_FISH):
                    if (old, new) in allowed:
                        unit.full_clean()
                    else:
                        with self.assertRaisesMessage(ValidationError, 'A unit cannot go from'):
                            unit.full_clean()

    def test_a_unit_harvested_in_part_goes_back_to_active_and_an_empty_one_does_not(self):
        """D-4 of the facility audit: Harvesting led only to Cleaning, which needs an empty unit, so a unit harvested in part,
        or one set to Harvesting by a wrong click, had no way back while its fish were in it."""
        unit = self.make(status='harvesting')
        for fish, offered in ((True, ['harvesting', 'active']), (False, ['harvesting', 'cleaning'])):
            with self.subTest(fish=fish), mock.patch.object(Tank, 'has_stock', return_value=fish):
                form = self.client.get(reverse('farm:tank_edit', args=[unit.pk])).context['form']
                self.assertEqual([value for value, _ in form.fields['status'].choices], offered)

    def test_a_new_unit_starts_in_a_starting_status(self):
        self.assertEqual(list(STARTING_STATUSES), ['preparing', 'fallow', 'maintenance', 'inactive'])
        form = self.client.get(reverse('farm:tank_create')).context['form']
        self.assertEqual([value for value, _ in form.fields['status'].choices], list(STARTING_STATUSES))
        for status in Status.values:
            with self.subTest(status=status):
                unit = Tank(name='N', code=f'N-{status}', kind='tank', water_type='freshwater',
                            production_department=self.hall, status=status, **KIND_FIELDS['tank'])
                if status in STARTING_STATUSES:
                    unit.full_clean()
                else:
                    with self.assertRaisesMessage(ValidationError, 'A new unit starts as one of'):
                        unit.full_clean()

    def test_the_form_offers_the_current_status_and_where_it_can_go(self):
        unit = self.make(status='active')
        form = self.client.get(reverse('farm:tank_edit', args=[unit.pk])).context['form']
        # Harvesting needs fish in the unit, so it is not offered while it has none.
        self.assertEqual([value for value, _ in form.fields['status'].choices],
                         ['active', 'maintenance', 'quarantine', 'fallow'])
        errors = self.errors(unit_data(self.hall, name='Tank', code='T1', status='preparing', version='1'), unit)
        self.assertIn('status', errors)
        unit.refresh_from_db()
        self.assertEqual(unit.status, 'active')

    def test_a_status_change_is_stamped_and_takes_its_own_reason(self):
        unit = self.make(status='active', status_reason='Stocked')
        first = unit.status_changed_at
        self.assertIsNotNone(first)
        self.post(unit_data(self.hall, name='Renamed', code='T1', status='active', status_reason='Stocked',
                            version='1'), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.status_changed_at, unit.status_reason), (first, 'Stocked'))
        # The reason left as it was belonged to the old status.
        self.post(unit_data(self.hall, name='Renamed', code='T1', status='maintenance', status_reason='Stocked',
                            version='2'), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.status, unit.status_reason), ('maintenance', ''))
        self.assertGreater(unit.status_changed_at, first)
        self.post(unit_data(self.hall, name='Renamed', code='T1', status='preparing', status_reason='Pump fixed',
                            version='3'), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.status, unit.status_reason), ('preparing', 'Pump fixed'))
        self.assertContains(self.client.get(reverse('farm:tank_edit', args=[unit.pk])), 'Status since')


class StockGuardTests(TankTestCase):
    """Every rule that depends on fish asks Tank.has_stock(), which reads the stock ledger."""

    def stock(self, unit, count=100):
        return stock_fish(self.user, unit, count, '50', days_ago=2)

    def test_a_unit_holds_fish_while_its_lines_add_up_to_more_than_none(self):
        unit = self.make(status='preparing')
        self.assertFalse(unit.has_stock())
        batch = self.stock(unit)
        self.assertTrue(unit.has_stock())
        services.record_mortality(self.user, unit=unit, batch=batch, day=services.local_today(unit), count=100,
                                  cause='unknown')
        self.assertFalse(unit.has_stock())

    def test_the_statuses_that_need_fish_and_those_that_need_none(self):
        unit = self.make(status='preparing')
        unit.status = Status.ACTIVE
        with self.assertRaisesMessage(ValidationError, 'A unit becomes active when fish are stocked in it'):
            unit.full_clean()
        self.stock(unit)
        unit = Tank.objects.get(pk=unit.pk)
        self.assertEqual(unit.status, 'active')     # stocking made it active
        self.assertEqual(unit.next_statuses(), ['active', 'harvesting', 'maintenance', 'quarantine'])
        unit.status = Status.HARVESTING
        unit.full_clean()
        empty = self.make(code='T2', status='maintenance')
        self.assertEqual(empty.next_statuses(), ['maintenance', 'preparing', 'inactive'])
        legacy = self.make(code='T4', status='active')    # active without fish: saved before the stock existed
        self.assertEqual(legacy.next_statuses(), ['active', 'maintenance', 'quarantine', 'fallow'])
        legacy.status = Status.HARVESTING
        with self.assertRaisesMessage(ValidationError, 'A unit can be harvested only while fish are in it.'):
            legacy.full_clean()
        stocked = self.make(code='T3', status='preparing')
        self.stock(stocked)
        Tank.objects.filter(pk=stocked.pk).update(status='maintenance')
        stocked = Tank.objects.get(pk=stocked.pk)
        self.assertEqual(stocked.next_statuses(), ['maintenance', 'active'])
        stocked.status = Status.INACTIVE
        with self.assertRaisesMessage(ValidationError, 'cannot be made inactive'):
            stocked.full_clean()

    def test_a_unit_in_maintenance_with_fish_goes_back_to_active(self):
        # F-166: maintenance with fish in the unit had no way out but moving every fish away.
        unit = self.make(status='preparing')
        self.stock(unit)
        self.post(unit_data(self.hall, code='T1', status='maintenance', status_reason='Pump service', version='2'), unit)
        unit.refresh_from_db()
        self.assertEqual(unit.status, 'maintenance')
        self.post(unit_data(self.hall, code='T1', status='active', status_reason='Pump fixed', version='3'), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.status, unit.status_reason), ('active', 'Pump fixed'))
        empty = self.make(code='T2', status='maintenance')
        empty.status = Status.ACTIVE
        with self.assertRaisesMessage(ValidationError, 'A unit becomes active when fish are stocked in it'):
            empty.full_clean()

    def test_a_unit_with_fish_cannot_be_deleted_nor_its_department(self):
        unit = self.make()
        self.stock(unit)
        page = self.client.get(reverse('farm:tank_delete', args=[unit.pk]))
        self.assertContains(page, 'It holds fish: move or harvest them first.')
        delete_confirmed(self.client, reverse('farm:tank_delete', args=[unit.pk]))
        delete_confirmed(self.client, reverse('farm:productiondepartment_delete', args=[self.hall.pk]))
        self.assertTrue(Tank.objects.filter(pk=unit.pk).exists())
        self.assertTrue(ProductionDepartment.objects.filter(pk=self.hall.pk).exists())

    def test_the_size_of_a_unit_with_fish_cannot_change(self):
        unit = self.make()
        self.stock(unit)
        unit = Tank.objects.get(pk=unit.pk)
        form = self.client.get(reverse('farm:tank_edit', args=[unit.pk])).context['form']
        self.assertTrue(all(form.fields[name].disabled for name in ('shape', 'diameter', 'depth', 'water_depth')))
        self.assertFalse(form.fields['material'].disabled)
        self.post(unit_data(self.hall, name='Tank', code='T1', diameter='3', depth='2', material='concrete',
                            status='active', version=str(unit.version)), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.diameter, unit.depth, unit.material), (Decimal('2.00'), Decimal('1.50'), 'concrete'))
        unit.depth = Decimal('2')
        with self.assertRaisesMessage(ValidationError, 'its size cannot change'):
            unit.full_clean()


class TankDeletePlanTests(TankTestCase):
    def log(self):
        return sorted(AuditLog.objects.values_list('action', 'entity_type', 'entity_label'))

    def test_deleting_a_production_department_deletes_its_units(self):
        self.make()
        self.make('pond', name='Pond', code='P1')
        page = self.client.get(reverse('farm:productiondepartment_delete', args=[self.hall.pk]))
        self.assertContains(page, 'Units deleted with it')
        delete_confirmed(self.client, reverse('farm:productiondepartment_delete', args=[self.hall.pk]))
        self.assertFalse(Tank.objects.exists())
        # Its system RAS A leaves it (core.softdelete), as before units existed.
        self.assertEqual(self.log(), [('delete', 'production department', 'Hall A (HA)'), ('delete', 'unit', 'Pond (P1)'),
                                      ('delete', 'unit', 'Tank (T1)'), ('update', 'system', 'RAS A (RA)')])

    def test_deleting_a_system_takes_its_units_out_of_it(self):
        unit = self.make(system=self.ras)
        page = self.client.get(reverse('farm:system_delete', args=[self.ras.pk]))
        self.assertContains(page, 'Units that lose their system')
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        unit.refresh_from_db()
        self.assertEqual((unit.is_deleted, unit.system, unit.version), (False, None, 2))
        entry = AuditLog.objects.get(entity_type='unit')
        self.assertEqual((entry.action, entry.changes), ('update', {'System': ['RAS 1 (R1)', None]}))

    def test_a_system_whose_units_hold_fish_is_not_deleted(self):
        # Behaviour catalogue 2-G9: the delete took the units with fish out of the loop, and the loop's point and probes
        # (the water of a unit without a sample of its own) out of sight. Neither the units nor the fish are named: the
        # plan is read as the system, and a unit of a sealed experiment is not told about (core.softdelete._hide).
        unit = self.make(system=self.ras)
        empty = self.make(name='Tank 2', code='T2', system=self.ras)
        stock_fish(self.user, unit, 100, '50', days_ago=2)
        holds_fish = {
            'en': 'Units in it hold fish: move or harvest them first, or take those units out of the system.',
            'nb': 'Enheter i det har fisk: flytt eller høst fisken først, eller ta disse enhetene ut av systemet.',
            'tr': 'İçindeki birimlerde balık var: önce balıkları taşıyın veya hasat edin ya da bu birimleri sistemden '
                  'çıkarın.',
        }
        for language, reason in holds_fish.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(softdelete.plan_delete(self.ras).blockers, [reason])
        self.assertContains(self.client.get(reverse('farm:system_delete', args=[self.ras.pk])), holds_fish['en'])
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        self.assertFalse(System.all_objects.get(pk=self.ras.pk).is_deleted)
        self.assertEqual([Tank.objects.get(pk=each.pk).system for each in (unit, empty)], [self.ras, self.ras])
        # a loop nested in it whose unit holds fish holds it the same (its delete would take the nested loop along)
        nested = System.objects.create(site=self.bergen, name='RAS 1 sump', code='R1S', parent=self.ras)
        Tank.objects.filter(pk=unit.pk).update(system=nested)
        lived = ('Fish on the farm lived in units of this system before those were moved out of it: the water of that time '
                 'is read from it. Set its status to Offline instead.')
        self.assertEqual(softdelete.plan_delete(self.ras).blockers, [lived, holds_fish['en']])
        # moved out, their water of the days before is read from it still (FAC-1); with fish that never were in it, it can go
        Tank.objects.filter(pk=unit.pk).update(system=None)
        self.assertEqual(softdelete.plan_delete(self.ras).blockers, [lived])       # the nested one's too, said once
        always_in(None, unit)
        self.assertTrue(softdelete.plan_delete(self.ras).can_delete)

    def test_restoring_a_system_puts_back_the_units_its_delete_took_out(self):
        # Behaviour catalogue 2-G9: the delete clears an empty unit's system (SET_NULL); the restore of that delete puts
        # it back, logged as a change of the unit, as the delete's clearing was.
        unit = self.make(system=self.ras)
        other = self.make(name='Tank 2', code='T2', system=self.ras)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        self.assertEqual([Tank.objects.get(pk=each.pk).system for each in (unit, other)], [None, None])
        notes = softdelete.restore(System.all_objects.get(pk=self.ras.pk), self.user)
        self.assertEqual(notes, [])
        for each in (unit, other):
            each.refresh_from_db()
            self.assertEqual((each.system, each.version), (self.ras, 3))
        entries = AuditLog.objects.filter(entity_type='unit', entity_id=str(unit.pk)).order_by('created_at')
        self.assertEqual([(entry.action, entry.changes) for entry in entries],
                         [('update', {'System': ['RAS 1 (R1)', None]}), ('update', {'System': [None, 'RAS 1 (R1)']})])
        # restored once, the delete's links are used up: deleted and restored again on its own, it puts nothing back
        Tank.objects.filter(pk__in=[unit.pk, other.pk]).update(system=None)
        System.objects.get(pk=self.ras.pk).soft_delete(self.user)
        self.assertEqual(softdelete.restore(System.all_objects.get(pk=self.ras.pk), self.user), [])
        self.assertEqual([Tank.objects.get(pk=each.pk).system for each in (unit, other)], [None, None])

    def test_a_unit_changed_since_the_delete_is_left_as_it_is_and_the_restore_says_so(self):
        # Behaviour catalogue 2-G9: what happened to a unit after the delete is kept (a later change wins), never undone
        # silently: the restore says what it did not put back, and why.
        moved = self.make(system=self.ras)
        deleted = self.make(name='Tank 2', code='T2', system=self.ras)
        elsewhere = self.make(name='Tank 3', code='T3', system=self.ras)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        Tank.objects.filter(pk=moved.pk).update(system=self.ras_a)
        Tank.objects.get(pk=deleted.pk).soft_delete(self.user)
        Tank.objects.filter(pk=elsewhere.pk).update(production_department=self.sea)    # Tromso: the loop is Bergen's
        notes = softdelete.restore(System.all_objects.get(pk=self.ras.pk), self.user)
        self.assertEqual(sorted(notes), sorted([
            'Unit “Tank (T1)” keeps its system “RAS A (RA)”, set after the delete.',
            'Unit “Tank 2 (T2)” is deleted: its system is not put back.',
            'Unit “Tank 3 (T3)” is not put back in “RAS 1 (R1)”: The system is on another site than the production '
            'department.',
        ]))
        self.assertEqual([Tank.all_objects.get(pk=each.pk).system for each in (moved, deleted, elsewhere)],
                         [self.ras_a, None, None])
        self.assertFalse(System.all_objects.get(pk=self.ras.pk).is_deleted)
        self.assertFalse(AuditLog.objects.filter(entity_type='unit', changes__System=[None, 'RAS 1 (R1)']).exists())

    def test_a_unit_whose_loop_would_change_a_withdrawal_is_left_out_of_it_and_the_restore_says_why(self):
        # Tank.relink_refusals: the loop's samples would count for the unit again, so a medicine withdrawal of fish ever
        # in it could change; the withdrawal gate refuses such a write outside the guard, and the restore leaves the unit
        # out of the loop instead, saying why (the change worked out as the guard works it: farm.health.withdrawal.weighed).
        unit = self.make(system=self.ras)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        change = 'The withdrawal of B-2026-001 would end on 03.12.2026 instead of 01.12.2026.'
        with mock.patch('farm.health.withdrawal.weighed', return_value=[change]) as weighed:
            notes = softdelete.restore(System.all_objects.get(pk=self.ras.pk), self.user)
        stored, write, units = weighed.call_args.args
        self.assertEqual((stored.pk, units), (unit.pk, [unit.pk]))
        # what is weighed is the unit back in the loop, as though it had not left it (`weighed` opens the gate itself)
        with transaction.atomic(), gate.opened('test: the write weighed'):
            write()
            self.assertEqual(Tank.objects.get(pk=unit.pk).system, self.ras)
            transaction.set_rollback(True)
        self.assertEqual(notes, [f'Unit “Tank (T1)” is not put back in “RAS 1 (R1)”: {change}'])
        self.assertEqual((Tank.objects.get(pk=unit.pk).system, System.objects.get(pk=self.ras.pk).is_deleted),
                         (None, False))
        self.assertFalse(AuditLog.objects.filter(entity_type='unit', changes__System=[None, 'RAS 1 (R1)']).exists())

    def test_what_a_restore_did_not_put_back_is_said_in_the_readers_language(self):
        unit = self.make(system=self.ras)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        Tank.objects.filter(pk=unit.pk).update(system=self.ras_a)
        with translation.override('tr'):
            notes = softdelete.restore(System.all_objects.get(pk=self.ras.pk), self.user)
        self.assertEqual(notes, ['Birim “Tank (T1)”, silmeden sonra verilen sistem değerini korur: “RAS A (RA)”.'])

    def test_the_admin_says_what_a_restore_did_not_put_back(self):
        root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        unit = self.make(system=self.ras)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.ras.pk]))
        Tank.objects.filter(pk=unit.pk).update(system=self.ras_a)
        response = self.client.post(reverse('admin:farm_system_changelist'),
                                    {'action': 'restore', '_selected_action': [str(self.ras.pk)]}, follow=True)
        self.assertContains(response, '1 record restored.')
        self.assertContains(response, 'Unit “Tank (T1)” keeps its system “RAS A (RA)”, set after the delete.')

    def test_a_site_with_units_stays_and_its_units_keep_their_department_and_system(self):
        unit = self.make(system=self.ras)
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.bergen.pk]))
        unit.refresh_from_db()
        self.assertEqual((unit.is_deleted, unit.system, unit.production_department.site), (False, self.ras, self.bergen))

    def test_a_restored_unit_is_checked_like_a_new_one(self):
        unit = self.make()
        delete_confirmed(self.client, reverse('farm:tank_delete', args=[unit.pk]))
        self.make(name='New', code='T1')
        with self.assertRaisesMessage(ValidationError, 'Another unit already uses this code.'):
            softdelete.restore(Tank.all_objects.get(pk=unit.pk), self.user)
        Tank.objects.filter(code='T1').update(code='T9')
        Tank.objects.get(code='T9').soft_delete(self.user)     # a department is deleted without live units (farm 0030)
        self.hall.soft_delete(self.user)
        with self.assertRaisesMessage(ValidationError, 'Production department “Hall A (HA)” is deleted.'):
            softdelete.restore(Tank.all_objects.get(pk=unit.pk), self.user)
        softdelete.restore(ProductionDepartment.all_objects.get(pk=self.hall.pk), self.user)
        softdelete.restore(Tank.all_objects.get(pk=unit.pk), self.user)
        restored = Tank.objects.get(pk=unit.pk)
        self.assertEqual((restored.status, restored.volume_m3), ('preparing', Decimal('4.712')))
        self.assertEqual(AuditLog.objects.filter(action='restore', entity_type='unit').count(), 1)

    def test_the_admin_lists_deleted_units_and_restores_them(self):
        root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        unit = self.make()
        unit.soft_delete(root)
        self.assertContains(self.client.get(reverse('admin:farm_tank_changelist')), 'Tank')
        response = self.client.post(reverse('admin:farm_tank_changelist'),
                                    {'action': 'restore', '_selected_action': [str(unit.pk)]}, follow=True)
        self.assertContains(response, '1 record restored.')
        self.assertTrue(Tank.objects.filter(pk=unit.pk).exists())


class TankListTests(TankTestCase):
    def setUp(self):
        super().setUp()
        self.alpha = self.make(name='Alpha tank', code='AT', regulatory_unit_id='KAR-12', system=self.ras_a,
                               status='active')
        self.pond = self.make('pond', name='Beta pond', code='BP', department=self.hall_b, water_type='brackish')
        self.cage = self.make('cage', name='Gamma merd', code='GM', department=self.sea, system=self.cage_line,
                              water_type='saltwater', max_density_kg_m3=Decimal('25'))

    def rows(self, **query):
        return [unit.code for unit in self.client.get(reverse('farm:tank_list'), query).context['objects']]

    def test_listed_site_by_site_and_department_by_department(self):
        self.assertEqual(self.rows(), ['AT', 'BP', 'GM'])

    def test_search_and_filters(self):
        self.assertEqual(self.rows(q='kar-12'), ['AT'])
        self.assertEqual(self.rows(q='gamma'), ['GM'])
        self.assertEqual(self.rows(q='bp'), ['BP'])
        self.assertEqual(self.rows(site=self.tromso.pk), ['GM'])
        self.assertEqual(self.rows(production_department=self.hall_b.pk), ['BP'])
        self.assertEqual(self.rows(system=self.cage_line.pk), ['GM'])
        self.assertEqual(self.rows(system='none'), ['BP'])
        self.assertEqual(self.rows(kind='pond'), ['BP'])
        self.assertEqual(self.rows(status='active'), ['AT'])
        self.assertEqual(self.rows(water_type='saltwater'), ['GM'])
        self.assertEqual(len(self.rows(site='x', system='y', kind='z', status='w', water_type='v')), 3)
        self.assertEqual(self.rows(q='%'), [])

    def test_columns_show_labels_and_numbers(self):
        response = self.client.get(reverse('farm:tank_list'))
        self.assertContains(response, 'Circular')                        # the shape under the kind
        self.assertContains(response, 'Floating · Circular')
        self.assertContains(response, 'Earthen')
        self.assertContains(response, 'Brackish')
        self.assertContains(response, '1,500')                            # the pond's volume
        self.assertContains(response, '<span class="badge badge-preparing">Preparing</span>', html=True)
        self.assertNotContains(response, '>freshwater<')                  # never the stored value
        self.assertContains(response, 'Tanks, ponds &amp; cages</h1>')

    def test_the_production_overview_counts_units_by_kind(self):
        response = self.client.get(reverse('production_home'))
        self.assertIn({'key': 'tank', 'label': 'Tanks, ponds & cages', 'count': 3, 'url': reverse('farm:tank_list')},
                      [{**tile, 'label': str(tile['label'])} for tile in response.context['tiles']])
        self.assertEqual([(item['value'], item['count']) for item in response.context['units_by_kind']],
                         [('tank', 1), ('pond', 1), ('cage', 1)])
        self.assertContains(response, f'href="{reverse("farm:tank_list")}?kind=cage"')

    def test_the_systems_list_counts_their_units(self):
        self.make(name='Second', code='T2', system=self.ras_a)
        Tank.objects.filter(code='T2').get().soft_delete(self.user)
        systems = {system.code: system.units for system in self.client.get(reverse('farm:system_list')).context['objects']}
        self.assertEqual(systems, {'R1': 0, 'RA': 1, 'CL': 1})


class TankAuditTests(TankTestCase):
    def test_create_and_edit_are_logged_with_the_calculated_values_and_the_status(self):
        self.post(unit_data(self.hall, water_type='saltwater'))
        unit = Tank.objects.get()
        self.post(unit_data(self.hall, water_type='saltwater', depth='2', status='inactive',
                            status_reason='Pump replaced', version='1'), unit)
        created, edited = AuditLog.objects.filter(entity_type='unit').order_by('created_at')
        self.assertEqual((created.action, created.entity_type, created.entity_label), ('create', 'unit', 'Start tank 1 (T-01)'))
        self.assertEqual(created.changes['Kind'], [None, message('Tank')])
        self.assertEqual(created.changes['Shape'], [None, message('Circular')])
        self.assertEqual(created.changes['Water type'], [None, message('Saltwater')])
        self.assertEqual(created.changes['Volume (m³)'], [None, '4.712'])
        self.assertEqual(created.changes['Max biomass (kg)'], [None, '282.72'])
        self.assertNotIn('Stated volume (m³)', created.changes)
        self.assertEqual(edited.changes, {
            'Status': [message('Preparing'), message('Inactive')],
            'Reason for the status': [None, 'Pump replaced'],
            'Depth (m)': ['1.50', '2.00'],
            'Volume (m³)': ['4.712', '6.283'],
            'Max biomass (kg)': ['282.72', '376.98'],
        })

    def test_cleared_fields_of_another_shape_show_in_the_log(self):
        unit = self.make()
        self.post(unit_data(self.hall, name='Tank', code='T1', shape='raceway', diameter='', length='30', width='3',
                            depth='1', version='1'), unit)
        changes = AuditLog.objects.get().changes
        self.assertEqual(changes['Diameter (m)'], ['2.00', None])
        self.assertEqual(changes['Length (m)'], [None, '30.00'])
        self.assertEqual(changes['Volume (m³)'], ['4.712', '90.000'])

    def test_the_water_origin_is_logged_and_a_change_of_it_alone_writes_its_own_entry(self):
        # Behaviour catalogue 2-G8: the origin decides how NH3 and CO2 are worked out (sea water's ions or NaCl's), and an
        # edit that changed it alone stepped the version with no entry in the log.
        self.post(unit_data(self.hall, water_type='brackish', water_origin='seawater'))
        unit = Tank.objects.get()
        created = AuditLog.objects.get(entity_type='unit')
        self.assertEqual(created.changes['Water origin'], [None, message('Sea water or diluted sea water')])
        self.post(unit_data(self.hall, water_type='brackish', water_origin='salt_added', version='1'), unit)
        unit.refresh_from_db()
        self.assertEqual((unit.water_origin, unit.version), ('salt_added', 2))
        edited = AuditLog.objects.get(entity_type='unit', action='update')
        self.assertEqual(edited.changes, {'Water origin': [message('Sea water or diluted sea water'),
                                                           message('Fresh water with salt added')]})

    def test_the_log_is_english_whatever_the_language(self):
        Profile.objects.create(user=self.user, language='nb')
        self.post(unit_data(self.hall, 'pond', depth='1,5', surface_area_m2='1000'))
        entry = AuditLog.objects.get(entity_type='unit')
        self.assertEqual(entry.entity_type, 'unit')
        self.assertEqual(entry.changes['Pond type'], [None, message('Earthen')])
        self.assertEqual(Tank.objects.get().depth, Decimal('1.50'))


class TankPermissionTests(TankTestCase):
    def test_a_read_only_role_sees_units_but_cannot_change_them(self):
        viewer = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        viewer.groups.add(role('Viewer', 'view_tank'))
        self.client.force_login(viewer)
        unit = self.make()
        response = self.client.get(reverse('farm:tank_list'))
        self.assertContains(response, 'Tank')
        self.assertNotContains(response, reverse('farm:tank_edit', args=[unit.pk]) + '"')    # its read page's begins the same
        self.assertNotContains(response, reverse('farm:tank_create'))
        for url in (reverse('farm:tank_create'), reverse('farm:tank_edit', args=[unit.pk]),
                    reverse('farm:tank_delete', args=[unit.pk])):
            self.assertEqual(self.client.post(url, unit_data(self.hall)).status_code, 403, url)
        self.assertFalse(Tank.objects.get().is_deleted)

    def test_each_action_needs_its_own_permission(self):
        unit = self.make()
        for codename, url, allowed in [
            ('add_tank', reverse('farm:tank_create'), 200),
            ('change_tank', reverse('farm:tank_edit', args=[unit.pk]), 200),
            ('delete_tank', reverse('farm:tank_delete', args=[unit.pk]), 200),
        ]:
            with self.subTest(codename=codename):
                person = get_user_model().objects.create_user(codename, f'{codename}@example.com', 'x')
                person.groups.add(role(codename, 'view_tank', codename))
                self.client.force_login(person)
                self.assertEqual(self.client.get(url).status_code, allowed)
                others = [other for other in (reverse('farm:tank_create'), reverse('farm:tank_edit', args=[unit.pk]),
                                              reverse('farm:tank_delete', args=[unit.pk])) if other != url]
                for other in others:
                    self.assertEqual(self.client.get(other).status_code, 403, other)

    def test_no_view_permission_no_tab_and_no_menu_entry(self):
        stranger = get_user_model().objects.create_user('per', 'per@example.com', 'x')
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse('farm:tank_list')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('production_home')), reverse('farm:tank_list'))

    def test_the_menu_and_the_matrix_place_it_after_equipment_under_facility_structure(self):
        response = self.client.get(reverse('farm:tank_list'))
        self.assertEqual(str(response.context['group']), 'Facility structure')
        self.assertEqual(str(response.context['title']), 'Tanks, ponds & cages')
        place = navigation.place('farm.view_tank')
        self.assertEqual(str(place.path), 'Production · Setup · Facility structure')
        perms = [entry.perm for entry in place.group.entries]
        self.assertEqual(perms[perms.index('farm.view_tank') - 1:][:2], ['farm.view_equipment', 'farm.view_tank'])
        (area,) = [area for area in access.areas() if area.model == 'farm.Tank']
        self.assertEqual((str(area.label), str(area.group)), ('Tanks, ponds & cages', 'Production · Setup · Facility structure'))


class CopyTests(TankTestCase):
    """C11: Copy opens the New unit form filled in from a unit (`?copy=`): what the unit is, never what happened to it. It is
    checked, saved and logged as any new unit, by the same create."""

    # Every field of the form that is the unit's own: a field added to the form is copied or named here.
    OWN = {'name', 'code', 'status', 'status_reason', 'regulatory_unit_id', 'installation_date', 'description', 'notes'}
    # A unit of each kind, with more than its form asks for.
    KINDS = {'tank': {'shape': 'other', 'diameter': '', 'stated_volume_m3': '7.5', 'depth': '2', 'water_depth': '1.8'},
             'pond': {'pond_type': 'lined', 'water_source': 'river', 'max_depth': '3', 'liner_type': 'hdpe',
                      'liner_thickness_mm': '1.5'},
             'cage': {'cage_type': 'submersible', 'shape': 'square', 'diameter': '', 'length': '25',
                      'max_submersion_depth': '30', 'net_material': 'nylon', 'mesh_size_mm': '15.5', 'frame_type': 'steel'}}

    def copy_url(self, unit):
        return f"{reverse('farm:tank_create')}?copy={getattr(unit, 'pk', unit)}"

    def sent(self, form, **changes):
        """What a browser sends of the form as it was drawn."""
        return {**{name: '' if (value := form[name].value()) is None else value for name, field in form.fields.items()
                   if not field.disabled}, **changes}

    def source(self, kind='tank'):
        department, system = (self.sea, self.cage_line) if kind == 'cage' else (self.hall, self.ras_a)
        self.post(unit_data(department, kind, name='First', code='U-1', system=str(system.pk), status='fallow',
                            status_reason='Net out for repair', water_type='brackish', water_origin='salt_added',
                            regulatory_unit_id='K-17', installation_date='2020-03-01', description='By the door',
                            notes='Leaked in May', **self.KINDS[kind]))
        return Tank.objects.get(code='U-1')

    def test_every_field_of_the_form_is_copied_or_the_units_own(self):
        self.assertEqual(set(TankForm.Meta.fields) - set(TankForm.copied), self.OWN)
        self.assertLessEqual(set(TankForm.copied), set(TankForm.Meta.fields))

    def test_a_copy_of_each_kind_is_the_same_unit_with_a_name_and_a_code_of_its_own(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind), transaction.atomic():
                unit = self.source(kind)
                by_hand = AuditLog.objects.get(entity_id=str(unit.pk))
                stock_fish(self.user, unit)                                 # what happened to it since
                SamplingPoint.objects.create(unit=unit, name='By the pump', kind='depth', depth_m=Decimal('1'))
                unit.refresh_from_db()
                form = self.client.get(self.copy_url(unit)).context['form']
                self.assertEqual({name: form[name].value() for name in self.OWN if form[name].value()},
                                 {'status': 'preparing'})
                self.assertEqual({name for name in form.fields if form[name].value() not in (None, '')},
                                 {name for name in TankForm.copied if getattr(unit, name) not in (None, '')
                                  and name in form.fields} | {'status', 'entry_key'})
                version = unit.version
                made = self.client.post(self.copy_url(unit), self.sent(form, name='Second', code='u-2'))
                self.assertEqual(made.status_code, 302)
                copy = Tank.objects.get(code='U-2')
                same = lambda each: {name: getattr(each, name) for name in (                               # noqa: E731
                    *TankForm.copied, 'volume_m3', 'water_volume_m3', 'max_biomass_kg')}
                self.assertEqual(same(copy), same(unit))
                self.assertEqual((copy.status, copy.status_reason, copy.regulatory_unit_id, copy.installation_date,
                                  copy.description, copy.notes, copy.version, copy.created_by),
                                 ('preparing', '', '', None, '', '', 1, self.user))
                # its sampling points are a new unit's; no fish came with it; the unit it was made from is as it was
                points = lambda each: sorted(SamplingPoint.objects.filter(unit=each).values_list('name', flat=True))   # noqa: E731
                self.assertTrue(points(copy))
                self.assertEqual(points(copy), sorted(set(points(unit)) - {'By the pump'}))
                self.assertFalse(StockMovement.objects.filter(unit=copy).exists())
                unit.refresh_from_db()
                self.assertEqual((unit.version, unit.name), (version, 'First'))
                # and it is logged as the first was: made, by whom, with every value, and nothing of a copy
                entry = AuditLog.objects.get(entity_id=str(copy.pk))
                self.assertEqual((entry.action, entry.entity_type, entry.entity_label), ('create', 'unit', 'Second (U-2)'))
                own = {'Name', 'Code', 'Status', 'Reason for the status', 'Regulatory unit ID', 'Installation date',
                       'Description', 'Notes'}
                shared = lambda each: {label: value for label, value in each.changes.items() if label not in own}      # noqa: E731
                self.assertEqual(shared(entry), shared(by_hand))
                transaction.set_rollback(True)

    def test_copy_is_offered_on_the_list_and_the_units_page_to_who_may_create(self):
        unit = self.source()
        pages = [reverse('farm:tank_list'), reverse('farm:tank_detail', args=[unit.pk])]
        for look in ('classic', 'next'):
            for page in pages:
                self.assertIn(self.copy_url(unit), self.client.get(page, {'ui': look}).content.decode(), (look, page))
        reader = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        reader.groups.add(role('Changes units', 'view_tank', 'change_tank'))
        self.client.force_login(reader)
        for look in ('classic', 'next'):
            for page in pages:
                self.assertNotIn('?copy=', self.client.get(page, {'ui': look}).content.decode(), (look, page))
        self.assertEqual(self.client.get(self.copy_url(unit)).status_code, 403)
        # who may create and not read the units is told of none
        writer = get_user_model().objects.create_user('per', 'per@example.com', 'x')
        writer.groups.add(role('Adds units', 'add_tank'))
        self.client.force_login(writer)
        self.assertEqual(self.client.get(self.copy_url(unit)).status_code, 404)

    def test_what_is_to_be_looked_at_again_is_said_once_until_it_is_saved(self):
        unit, said = self.source(), 'Filled in from First (U-1). Give this unit its own name and code'
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(f'{self.copy_url(unit)}&ui={look}')
                self.assertEqual(page.content.decode().count(said), 1)
                data = self.sent(page.context['form'], name='Second', code='U-2')
                # another shape: drawn again with what was typed, and still a copy
                again = self.client.post(self.copy_url(unit), {**data, 'shape': 'square', '_draft': 'shape'})
                self.assertEqual(again.content.decode().count(said), 1)
                self.assertEqual((again.context['form']['name'].value(), again.context['form']['depth'].value(),
                                  again.context['form']['length'].value()), ('Second', '2.00', None))
                refused = self.client.post(self.copy_url(unit), {**data, 'code': 'U-1'})
                self.assertEqual(refused.context['form'].errors['code'], ['Another unit already uses this code.'])
                self.assertEqual(refused.content.decode().count(said), 1)
        self.assertNotContains(self.client.get(reverse('farm:tank_create')), 'Filled in from')
        dialog = self.client.get(self.copy_url(unit), headers={'X-Modal': '1'})
        self.assertContains(dialog, f'action="{self.copy_url(unit)}"')

    def test_a_unit_that_is_gone_is_not_there_to_copy_and_what_was_typed_is_saved(self):
        unit = self.source()
        data = self.sent(self.client.get(self.copy_url(unit)).context['form'], name='Second', code='U-2')
        unit.soft_delete(self.user)
        for address in (unit, 'c0ffee00-0000-4000-8000-000000000000', 'T-01', ''):
            self.assertEqual(self.client.get(self.copy_url(address)).status_code, 404, address)
        self.assertEqual(self.client.post(self.copy_url(unit), data).status_code, 302)
        self.assertEqual(Tank.objects.get().code, 'U-2')

    def test_a_place_that_takes_no_new_unit_is_left_empty_and_the_system_is_said(self):
        unit = self.source()
        ProductionDepartment.objects.filter(pk=self.hall.pk).update(status='inactive')
        page = self.client.get(self.copy_url(unit))
        form = page.context['form']
        self.assertEqual((form['production_department'].value(), form['system'].value()), (None, None))
        self.assertContains(page, 'The system of First (U-1) is not filled in: choose one, or leave this unit outside a system.')
        # a unit that is in no system has nothing to say of one
        outside = self.make(code='T9')
        ProductionDepartment.objects.filter(pk=self.hall.pk).update(status='active')
        self.assertNotContains(self.client.get(self.copy_url(outside)), 'is not filled in')


class DensityHelpTests(TankTestCase):
    """What the help of Max density says of the law (LAW-7): a figure for an open cage, the one the program asks by, and none
    for a unit on land."""

    CAGE = ('Food fish and broodstock of salmon and rainbow trout may stand at no more than {} kg/m³ in an open cage '
            '(akvakulturdriftsforskriften § 25), whatever you set here: above it you are asked before the fish are saved. '
            'A slaughter cage and a closed unit are not bound by it.')
    LAND = 'A tank or a pond is judged by the figure you set here alone, not by the law’s density for open cages.'

    def helped(self, kind, unit=None):
        page = self.draft(unit_data(self.hall, kind, _draft='kind')) if unit is None else \
            self.client.get(reverse('farm:tank_edit', args=[unit.pk])).context['form']
        return str(page.fields['max_density_kg_m3'].help_text)

    def test_the_figure_of_an_open_cage_is_the_one_the_program_asks_by(self):
        cage = self.make('cage', code='C1', department=self.sea)
        for unit in (None, cage):
            self.assertIn(self.CAGE.format('25'), self.helped('cage', unit))
        PlatformSettings.objects.update(cage_max_density=Decimal('12.5'))
        for unit in (None, cage):
            self.assertIn(self.CAGE.format('12.50'), self.helped('cage', unit))
            self.assertNotIn('25 kg', self.helped('cage', unit))

    def test_a_unit_on_land_has_none(self):
        for kind in ('tank', 'pond'):
            for unit in (None, self.make(kind, code=f'L-{kind}')):
                said = self.helped(kind, unit)
                self.assertIn(self.LAND, said)
                self.assertNotIn('§ 25', said)
        blank = str(self.client.get(reverse('farm:tank_create')).context['form'].fields['max_density_kg_m3'].help_text)
        self.assertNotIn('law', blank)                                                       # no kind is chosen yet

    def test_it_is_beside_the_box_in_both_looks(self):
        cage = self.make('cage', code='C1', department=self.sea)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:tank_edit', args=[cage.pk]), {'ui': look}),
                                'akvakulturdriftsforskriften')


class TankDatabaseViewerTests(TankTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))

    def test_the_table_is_shown_with_its_generated_columns(self):
        unit = self.make()
        table = database.find('tanks')
        self.assertEqual(table.description, 'The units fish are held in: tanks, ponds and cages, with their measures, water and status.')
        columns = {column.name: column for column in table.structure().columns}
        self.assertTrue(columns['volume_m3'].default.startswith('generated always as ('), columns['volume_m3'].default)
        self.assertTrue(dbgrid.is_numeric(columns['volume_m3']))
        grid = dbgrid.Grid(table, table.structure(), {'f_volume_m3': '4.712'})
        self.assertEqual(len(grid.rows), 1)
        grid = dbgrid.Grid(table, table.structure(), {'f_volume_m3': '4.71'})
        self.assertEqual(len(grid.rows), 0)
        page = self.client.get(reverse('core:database_table', args=['tanks']))
        self.assertContains(page, str(unit.pk)[:8])
