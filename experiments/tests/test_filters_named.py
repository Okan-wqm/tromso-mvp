"""A list's filter names a record without a row on the list (core.query.named): it stays chosen and the list is empty and says so,
in both looks; a value that names nothing is dropped, and a record hidden from the person is told apart from it by nothing."""
import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import query
from farm import withdrawal_gate
from farm.feeding import services as feeding_services
from farm.handling import check
from farm.models import (
    Feed, HandlingPlanItem, HealthEvent, Medicine, ProductionDepartment, Site, Supplier, System, Tank, Treatment,
)
from farm.stock import services as stock_services
from farm.tests.helpers import make_facility, make_species, stock_fish
from farm.tests.test_stock import make_unit
from inventory.models import InventoryItem, StorageLocation
from tasks.models import Task, TaskAssignee

from . import world
from .test_confidential import CLOCK, content, in_look, normal

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')
# the lists, what of their address is not a filter, and the filters that name a record: the quiet record of each kind
LISTS = [
    ('farm:feeding_records', {}, ('site', 'unit', 'feed')),
    ('farm:feeding_records', {'view': 'days'}, ('site', 'unit')),
    ('farm:meal_board', {}, ('site', 'department', 'system')),
    ('farm:stock_records', {}, ('site', 'unit', 'supplier')),
    ('farm:treatments', {}, ('site', 'unit', 'medicine', 'batch')),
    ('farm:lice_counts', {}, ('site', 'unit')),
    ('farm:harvests', {}, ('site', 'department', 'unit', 'batch', 'species', 'facility')),
    ('farm:handlingplanitem_list', {}, ('site', 'unit')),
    ('farm:productionplan_list', {}, ('site', 'unit')),
    ('farm:production_units', {}, ('site',)),
    ('farm:healthevent_list', {}, ('site',)),
    ('farm:protocolassignment_list', {}, ('site', 'unit', 'batch')),
    ('farm:feed_list', {}, ('manufacturer', 'species')),
    ('inventory:storage', {'tab': 'stock'}, ('site', 'location', 'item')),
    ('inventory:storage', {'tab': 'movements'}, ('site', 'location', 'supplier')),
    ('inventory:storagelocation_list', {}, ('site',)),
    ('inventory:feed_plan', {}, ('site',)),
]
SAYS_SO = re.compile(r'(match(es)?|with) these filters|Nothing to plan at this site')


def chosen_in(html, pk):
    """Whether a filter of the page shows the record `pk` as chosen."""
    pk = str(pk)
    for data in re.findall(r'<script id="island-[\w-]+" type="application/json">(.*?)</script>', html, re.S):
        found = [json.loads(data)]
        while found:
            each = found.pop()
            if isinstance(each, dict):
                if each.get('kind') == 'select' and each['value'] == pk and pk in {option['value'] for option in each['options']}:
                    return True
                found += each.values()
            elif isinstance(each, list):
                found += each
    return bool(re.search(rf'<option value="{pk}"[^>]* selected|aria-pressed="true">Quiet|site={pk}[^>]*aria-pressed="true"', html))


def rows_in(html):
    """How many rows the page's list has in the new look (its island); 0 where the server draws the list."""
    island = re.search(r'<script id="island-list-page-1" type="application/json">(.*?)</script>', html, re.S)
    return len(json.loads(island.group(1))['table']['rows']) if island else 0


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class NamedFilterTests(TestCase):
    @classmethod
    @withdrawal_gate.opened('test fixture: a treatment of the open tank written straight in the database')
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_feed(cls)
        world.build_medicine_store(cls)
        world.build_sealed(cls)
        yesterday = cls.today - timedelta(days=1)
        treatment = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice', start_date=yesterday,
                                             end_date=yesterday)
        treatment.units.set([cls.open_tank])
        HealthEvent.objects.create(site=cls.site, date=yesterday, kind='observation', findings='open').units.set([cls.open_tank])
        HandlingPlanItem.objects.create(kind='transport', date=cls.today + timedelta(days=5), unit=cls.open_tank, batch=cls.open_batch)
        # harvested out of a tank of its own, before any treatment
        cls.harvested = make_unit('T-02', cls.hall)
        batch = stock_fish(cls.boss, cls.harvested, 300, '900', days_ago=9, species=cls.salmon)
        stock_services.record_harvest(
            cls.boss, unit=cls.harvested, batch=batch, day=yesterday, count=20, measured_weight_kg=Decimal(18), facility=cls.facility,
            handling_ack=check.assess('harvest', cls.harvested, yesterday, batch).fingerprint)
        # the quiet ones: each is there, and seen on the farm's own pages, with no row on the lists
        site = Site.objects.create(name='Quiet site', code='QS')
        hall = ProductionDepartment.objects.create(site=site, name='Quiet hall', code='QH')
        cls.quiet_unit = make_unit('Q-01', hall)
        cls.quiet = {
            'site': Site.objects.create(name='Quiet place', code='QP'), 'department': hall, 'unit': cls.quiet_unit,
            'system': System.objects.create(site=site, production_department=hall, name='Quiet loop', code='QL'),
            'feed': Feed.objects.create(name='Quiet feed', code='QF', feed_type='grower'),
            'medicine': Medicine.objects.create(name='Quiet medicine', kind='lice', administration='bath',
                                                 lice_report_code='AZAMETHIPHOS'),
            'species': make_species('QSP', 'Quiet trout', 'Salmo quietus'),
            'facility': make_facility('Quiet facility', 'Q999'),
            'supplier': Supplier.objects.create(name='Quiet supplier', code='QSU', supplies=['feed']),
            'location': StorageLocation.objects.create(site=site, name='Quiet store', code='QST', kind='warehouse'),
            # a batch of fish never treated, harvested or given a table
            'batch': stock_fish(cls.boss, make_unit('T-03', cls.hall), 100, '50', days_ago=1, species=cls.salmon),
        }
        cls.quiet['manufacturer'] = cls.quiet['supplier']
        cls.quiet['item'] = InventoryItem.objects.create(feed=cls.quiet['feed'], unit='kg')

    def page(self, client, name, **params):
        response = client.get(f'{reverse(name)}?{urlencode(params)}')
        self.assertEqual(response.status_code, 200, (name, params))
        return response

    def looks(self, user):
        for look in ('', 'next'):
            client = in_look(Client(), look)
            client.force_login(user)
            yield look or 'classic', client

    def test_a_record_without_a_row_stays_chosen_and_the_list_says_it_is_empty(self):
        for look, client in self.looks(self.staff):
            for name, kept, params in LISTS:
                if look == 'classic':                 # (the new look's props hold the words of an empty list beside its rows)
                    with self.subTest(list=name, **kept):
                        self.assertNotRegex(self.page(client, name, **kept).content.decode(), SAYS_SO)
                for param in params:
                    with self.subTest(list=name, look=look, param=param, **kept):
                        html = self.page(client, name, **kept, **{param: self.quiet[param].pk}).content.decode()
                        self.assertTrue(chosen_in(html, self.quiet[param].pk))
                        self.assertRegex(html, SAYS_SO)
                        self.assertEqual(rows_in(html), 0)

    def test_a_hidden_record_is_told_apart_from_none_by_nothing(self):
        still = mock.patch(CLOCK, return_value=timezone.now())           # the new look shows the company's time, to the minute
        still.start()
        self.addCleanup(still.stop)
        hidden = {'unit': self.sealed_tanks[0], 'batch': self.sealed_batch, 'system': self.sealed_system}
        for look, client in self.looks(self.staff):
            for name, kept, params in LISTS:
                for param in {*params} & {*hidden}:
                    with self.subTest(list=name, look=look, param=param, **kept):
                        pk, nothing = hidden[param].pk, uuid.uuid4()
                        answers = [normal(content(self.page(client, name, **kept, **{param: value})), [value]) for value in (pk, nothing)]
                        self.assertEqual(*answers)
                        self.assertFalse(chosen_in(answers[0].decode(), '<id>'))

    def test_the_file_of_a_tank_never_fed_holds_no_other_tanks_feedings(self):
        self.client.force_login(self.staff)
        answer = self.page(self.client, 'farm:feeding_records', unit=self.quiet_unit.pk, format='csv')
        self.assertEqual(len(answer.content.decode().splitlines()), 1)
        everything = self.page(self.client, 'farm:feeding_records', unit=uuid.uuid4(), format='csv')
        self.assertEqual(len(everything.content.decode().splitlines()), 2)

    def test_the_tank_stays_chosen_once_its_last_feeding_is_voided(self):
        record = feeding_services.record_feeding(self.boss, unit=self.harvested, day=self.today, feed=self.feed, amount_kg=Decimal(1))
        for voided in (False, True):
            if voided:
                feeding_services.void_feeding(self.boss, record, 'Typed wrong')
            for look, client in self.looks(self.boss):
                page = self.page(client, 'farm:feeding_records', unit=self.harvested.pk)
                self.assertEqual(([row['record'].pk for row in page.context['rows']], page.context['params']['unit']),
                                 ([] if voided else [record.pk], str(self.harvested.pk)), look)

    def test_a_site_and_a_tank_of_another_site_are_both_kept(self):
        self.client.force_login(self.staff)
        for kept in ({}, {'view': 'days'}):
            page = self.page(self.client, 'farm:feeding_records', site=self.quiet['site'].pk, unit=self.open_tank.pk, **kept)
            self.assertEqual([page.context['params'][key] for key in ('site', 'unit')],
                             [str(self.quiet['site'].pk), str(self.open_tank.pk)])
            self.assertEqual(list(page.context['page'].object_list), [])

    def test_the_tasks_of_a_person_who_no_longer_reads_tasks_are_found_by_their_name(self):
        gone = get_user_model().objects.create_user('kari', 'kari@example.com', 'x', is_active=False)
        never = get_user_model().objects.create_user('nils', 'nils@example.com', 'x', is_active=False)
        task = Task.objects.get(title='Clean the open drum filter')
        TaskAssignee.objects.create(task=task, user=gone)
        for look, client in self.looks(self.staff):
            page = self.page(client, 'tasks:task_list', assignee=gone.pk)
            self.assertEqual(page.context['params']['assignee'], str(gone.pk), look)
            self.assertTrue(chosen_in(page.content.decode(), gone.pk), look)
            # one named on no task the person sees: as a number nobody has
            self.assertEqual(self.page(client, 'tasks:task_list', assignee=never.pk).context['params']['assignee'], '', look)

    def test_what_names_a_record_is_its_id_as_an_address_writes_it(self):
        unit = self.quiet_unit
        for value in ('', 'none', 'x\0', unit.pk.hex, f'{{{unit.pk}}}', str(uuid.uuid4()), '12'):
            self.assertEqual(query.named(value, [self.open_tank], Tank.objects), (None, [self.open_tank]), value)
        self.assertEqual(query.named(str(unit.pk), [self.open_tank], Tank.objects), (unit, [self.open_tank, unit]))
        self.assertEqual(query.named(str(unit.pk), [unit], Tank.objects), (unit, [unit]))
        for value in ('', 'kari', '9' * 40, '²'):
            self.assertEqual(query.named(value, [], get_user_model().objects), (None, []), value)
