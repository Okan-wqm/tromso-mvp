"""Setup › Reference data › Equipment types (farm/equipment_types_page.py): the catalogue as a read page, in both looks."""
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape, strip_tags
from django.utils.translation import gettext, override

from core.models import Profile

from ..equipment_types import TYPES
from ..models import Equipment, EquipmentType, ProductionDepartment, Site
from .helpers import role

URL = '/equipment-types/'
MISSING = ('If a type is missing, choose “Other equipment” on the equipment and tell the platform admin: new types come with an '
           'update of the program.')


class EquipmentTypesPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        site = Site.objects.create(name='Bergen', code='BG')
        cls.hall = ProductionDepartment.objects.create(name='Hall', code='H', site=site)
        cls.pump, cls.drum = (EquipmentType.objects.get(code=code) for code in ('pump-centrifugal', 'filter-drum'))
        for number in range(3):
            Equipment.objects.create(name=f'Pump {number}', code=f'P{number}', equipment_type=cls.pump,
                                     production_department=cls.hall,
                                     specifications={'flowRate': 100, 'headHeight': 8, 'power': 4})
        Equipment.objects.get(code='P2').soft_delete(None)

    def reader(self, *rights, language='en'):
        user = get_user_model().objects.create_user(f'u{get_user_model().objects.count()}', password='x')
        user.groups.add(role(f'Role {user.pk}', *rights))
        Profile.objects.update_or_create(user=user, defaults={'language': language})
        self.client.force_login(user)
        return user

    def props_rows(self, **query):
        response = self.client.get(URL, {'ui': 'next', **query})
        self.assertEqual(response.status_code, 200)
        props = response.context['props']
        return props, {row['cells']['type']['text']: row['cells'] for row in props['table']['rows']}

    def classic_rows(self, **query):
        """{the type's name: its row's cells as text}, in the classic look."""
        response = self.client.get(URL, {'ui': 'classic', **query})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode().split('<tbody>')[1].split('</tbody>')[0]
        rows = [[' '.join(strip_tags(cell.replace('<span', ' <span')).split())
                 for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
                for row in re.findall(r'<tr>(.*?)</tr>', body, re.S)]
        return response, {row[0]: row[1:] for row in rows}

    def test_every_type_is_listed_with_its_category_its_fields_and_whether_it_is_active(self):
        EquipmentType.objects.filter(pk=self.drum.pk).update(is_active=False)
        self.reader('view_equipmenttype', 'view_equipment')
        _props, rows = self.props_rows()
        _response, classic = self.classic_rows()
        ordered = sorted(TYPES, key=lambda entry: (entry['sort_order'], entry['name']))
        self.assertEqual(list(rows), [entry['name'] for entry in ordered])
        self.assertEqual(len(classic), len(rows))
        pump = rows['Centrifugal pump']
        self.assertEqual(pump['category']['text'], 'Pumping')
        self.assertIn('Flow rate (m³/h)', pump['fields']['sub'][0])
        self.assertEqual(pump['fields']['sub'][0].split(':')[0], 'Performance')
        self.assertEqual((pump['status']['chip']['kind'], pump['status']['chip']['text']), ('ok', 'Active'))
        self.assertEqual(rows['Drum filter']['status']['chip']['text'], 'Inactive')
        # every field of every type, once, in both looks
        for entry, old in zip(ordered, classic.values()):
            new = rows[entry['name']]
            labels = [field.label for field in EquipmentType.objects.get(code=entry['code']).schema.form_fields().values()]
            self.assertEqual(', '.join(line.split(': ', 1)[-1] for line in new['fields']['sub']), ', '.join(labels))
            self.assertEqual(old[:2], [new['category']['text'], ' '.join(new['fields']['sub'])])
        self.assertEqual(classic['Drum filter'][3], 'Inactive')

    def test_the_count_is_what_the_equipment_list_shows_filtered_by_the_type(self):
        self.reader('view_equipmenttype', 'view_equipment')
        _props, rows = self.props_rows()
        link = f"{reverse('farm:equipment_list')}?type={self.pump.pk}"
        self.assertEqual((rows['Centrifugal pump']['pieces']['text'], rows['Centrifugal pump']['pieces']['href']), ('2', link))
        self.assertEqual((rows['Drum filter']['pieces']['text'], rows['Drum filter']['pieces']['href']), ('0', None))
        response, classic = self.classic_rows()
        self.assertContains(response, f'<a href="{link}">2</a>', html=True)
        self.assertEqual((classic['Centrifugal pump'][2], classic['Drum filter'][2]), ('2', '0'))
        listed = self.client.get(link)
        self.assertEqual({piece.code for piece in listed.context['objects']}, {'P0', 'P1'})

    def test_who_may_not_read_equipment_reads_the_types_without_the_count(self):
        self.reader('view_equipmenttype')
        props, rows = self.props_rows()
        self.assertEqual([column['key'] for column in props['table']['columns']], ['type', 'category', 'fields', 'status'])
        self.assertNotIn('pieces', rows['Centrifugal pump'])
        response, classic = self.classic_rows()
        self.assertEqual(len(classic['Centrifugal pump']), 3)
        self.assertNotContains(response, reverse('farm:equipment_list'))

    def test_without_the_right_it_is_refused_and_not_in_the_menu(self):
        self.reader('view_equipment', 'view_species')
        for look in ('classic', 'next'):
            self.assertEqual(self.client.get(URL, {'ui': look}).status_code, 403)
        self.assertNotContains(self.client.get(reverse('farm:species_list')), f'href="{URL}"')
        self.reader('view_equipmenttype', 'view_species')
        self.assertContains(self.client.get(reverse('farm:species_list')), f'href="{URL}"')
        self.client.logout()
        self.assertRedirects(self.client.get(URL), f'{reverse("login")}?next={URL}')

    def test_it_is_read_only_and_says_what_to_do_when_a_type_is_missing(self):
        self.assertTrue(EquipmentType.objects.get(code='other').is_active, 'the type the page points at is offered')
        for language in ('en', 'nb', 'tr'):
            self.reader('view_equipmenttype', 'add_equipment', 'change_equipment', language=language)
            with override(language):
                said = gettext('If a type is missing, choose “%(other)s” on the equipment and tell the platform admin: new '
                               'types come with an update of the program.') % {'other': gettext('Other equipment')}
            with self.subTest(language=language):
                self.assertContains(self.client.get(URL, {'ui': 'classic'}), escape(said))
                props, rows = self.props_rows()
                self.assertEqual([line['text'] for line in props['foot']], [said])       # what to do stands under the table
                self.assertEqual(props['notices'], [])
                self.assertIsNone(props['head']['main'])
                self.assertTrue(all(not row['actions'] for row in props['table']['rows']))
        self.reader('view_equipmenttype')
        self.assertContains(self.client.get(URL, {'ui': 'classic'}), MISSING)

    def test_a_category_narrows_the_list_and_a_stale_one_shows_everything(self):
        self.reader('view_equipmenttype')
        _props, rows = self.props_rows(category='pump')
        self.assertEqual({cells['category']['text'] for cells in rows.values()}, {'Pumping'})
        _response, classic = self.classic_rows(category='pump')
        self.assertEqual(len(classic), len(rows))
        _props, rows = self.props_rows(category='no-such')
        self.assertEqual(len(rows), len(TYPES))
