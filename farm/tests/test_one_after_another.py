"""What the forms fill in and offer whoever goes from unit to unit or enters one record after another: the save that goes on
to the next unit (farm/onward.py), the New form of a tab that begins the next one (core.crud.TabbedForm.again), a round and a
form at the person's own site (core.asking.own_site), the feed a unit had last, the groups its last water sample measured.
Nothing that is measured, counted or weighed is ever filled in."""
import uuid
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.formprops import AGAIN
from core.island_props import props_of

from .. import onward
from ..models import Feed, FeedingRecord, ProductionDepartment, Site, StockMovement, WaterMeasurement
from ..stock import read
from .helpers import may_record, point_of
from .test_feeding import FeedingTestCase
from .test_stock import StockTestCase, make_unit


def props(test, url, **query):
    page = test.client.get(url, {**query, 'ui': 'next'})
    test.assertEqual(page.status_code, 200, url)
    return props_of(page.content.decode(), 'record-form')


def boxes(drawn):
    return {field['name']: field for tab in drawn['form']['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}


class NextUnitTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.b1, self.b2 = self.stock(), self.stock(self.t2)
        self.dialog = reverse('farm:stock_record', args=[self.t1.pk, 'mortality'])

    def dead(self, batch, **fields):
        return {'token': str(uuid.uuid4()), 'date': self.day(0).isoformat(), 'batch': str(batch.pk), 'count': '3', 'cause': 'unknown', **fields}

    def test_the_next_unit_with_fish_is_the_next_one_of_the_list(self):
        empty = make_unit('T-01B', self.hall)
        other = make_unit('A-01', ProductionDepartment.objects.create(site=self.bergen, name='Hall B', code='HB'))
        self.stock(other)
        self.stock(self.p1)                                         # another site's: never the next one
        self.assertEqual(read.next_with_fish(self.t1), self.t2, f'not {empty}, which holds no fish')
        self.assertEqual(read.next_with_fish(self.t2), other, 'then the next department')
        self.assertIsNone(read.next_with_fish(other), 'the last of its site')
        self.assertIsNone(onward.offer(other))

    def test_a_save_goes_on_to_the_next_unit_and_back_to_where_the_first_was_opened(self):
        drawn = props(self, self.dialog, unit=self.t1.pk)
        self.assertEqual(drawn['again'], {'name': AGAIN, 'value': str(self.t2.pk), 'label': 'Save, then T‑02'})
        answer = self.client.post(f'{self.dialog}?unit={self.t1.pk}', self.dead(self.b1, **{AGAIN: str(self.t2.pk)}))
        self.assertEqual(answer.status_code, 302)
        to = urlsplit(answer['Location'])
        self.assertEqual(to.path, reverse('farm:stock_record', args=[self.t2.pk, 'mortality']))
        self.assertEqual(StockMovement.objects.get(kind='mortality').count_delta, -3, 'saved before it goes on')
        back = parse_qs(to.query)['next'][0]
        self.assertEqual(back, f'{reverse("farm:production_units")}?unit={self.t1.pk}')
        last = self.client.post(answer['Location'], self.dead(self.b2))
        self.assertEqual(last['Location'], back)

    def test_the_last_unit_offers_none_and_an_unknown_one_is_no_way_on(self):
        self.assertIsNone(props(self, reverse('farm:stock_record', args=[self.t2.pk, 'mortality']))['again'])
        answer = self.client.post(f'{self.dialog}?unit={self.t1.pk}', self.dead(self.b1, **{AGAIN: 'https://elsewhere.example'}))
        self.assertEqual(answer['Location'], f'{reverse("farm:production_units")}?unit={self.t1.pk}')

    def test_the_dead_are_never_filled_in(self):
        box = boxes(props(self, self.dialog))['count']
        self.assertIn(box['widget'].get('value'), (None, ''))
        self.assertNotIn('suggested', box)


class LastFeedTests(FeedingTestCase):
    def setUp(self):
        super().setUp()
        self.other = Feed.objects.create(name='Grower 6', code='GR-6', feed_type='grower', pellet_size_mm=Decimal(6))

    def box(self, name='feed'):
        return boxes(props(self, reverse('farm:feeding_record', args=[self.t1.pk])))[name]

    def test_the_feed_the_unit_had_last_is_filled_in_and_said(self):
        self.assertIn(self.box()['widget'].get('value'), (None, ''), 'never fed: nothing to go by')
        self.record(days_ago=3, feed=self.other)
        self.record(days_ago=2)
        found = self.box()
        self.assertEqual((found['widget']['value'], found['suggested']), (str(self.feed.pk), 'As last time'))
        self.assertIn(self.box('amount_kg')['widget'].get('value'), (None, ''), 'what was given is weighed, never filled in')

    def test_a_feed_no_longer_used_is_not_offered(self):
        self.record(days_ago=2)
        Feed.objects.filter(pk=self.feed.pk).update(is_active=False)
        self.assertIn(self.box()['widget'].get('value'), (None, ''))

    def test_one_of_a_feeding_taken_back_is_not(self):
        self.record(days_ago=3, feed=self.other)
        FeedingRecord.objects.filter(pk=self.record(days_ago=2).pk).update(voided_at=timezone.now(), voided_by=self.user, void_reason='Wrong unit')
        self.assertEqual(self.box()['widget']['value'], str(self.other.pk))


class WaterSampleTests(StockTestCase):
    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_watermeasurement', 'add_watermeasurement')

    def groups(self):
        drawn = props(self, reverse('farm:water_record'), unit=self.t1.pk)
        found = {}
        for tab in drawn['form']['tabs']:
            for fieldset in tab['fieldsets']:
                names = {field['name'] for field in fieldset['fields']}
                for name in names:
                    found[name] = fieldset
        return found

    def test_the_groups_the_last_sample_measured_stand_open(self):
        first = self.groups()
        self.assertNotIn('fold', first['temperature_c'], 'the first group is asked of everybody')
        self.assertIn('fold', first['tan_mg_l'], 'never measured here: folded under its name')
        WaterMeasurement.objects.create(point=point_of(self.t1), measured_at=timezone.now() - timedelta(days=1), source='manual',
                                        tan_mg_l=Decimal('0.4'), created_by=self.user)
        self.assertNotIn('fold', self.groups()['tan_mg_l'])


class NextRecordTests(TestCase):
    """The New form of a tab: the next one keeps what its form names, and says so."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('row-admin')
        self.client.force_login(self.user)
        self.site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.hall = ProductionDepartment.objects.create(site=self.site, name='Hall A', code='HA')
        self.new = reverse('farm:productiondepartment_create')

    def sent(self, **fields):
        return {'entry_key': str(uuid.uuid4()), 'name': 'Hall B', 'code': 'HB', 'site': str(self.site.pk), 'type': self.hall.type,
                'status': self.hall.status, **fields}

    def test_create_and_add_another_begins_the_next_with_what_it_keeps(self):
        self.assertEqual(props(self, self.new)['again']['label'], 'Create and add another')
        answer = self.client.post(self.new, self.sent(**{AGAIN: '1'}))
        made = ProductionDepartment.objects.get(code='HB')
        self.assertRedirects(answer, f'{self.new}?after={made.pk}')
        found = boxes(props(self, self.new, after=made.pk))
        self.assertEqual((found['site']['widget']['value'], found['site']['suggested']), (str(self.site.pk), 'As the last one'))
        self.assertIn(found['code']['widget'].get('value'), (None, ''), 'a code is its own')
        self.assertIn(found['name']['widget'].get('value'), (None, ''))

    def test_without_it_a_save_opens_the_record_as_before(self):
        answer = self.client.post(self.new, self.sent())
        self.assertRedirects(answer, reverse('farm:productiondepartment_edit', args=[ProductionDepartment.objects.get(code='HB').pk]))

    def test_an_address_that_names_nothing_is_a_blank_form(self):
        for after in (uuid.uuid4(), 'x'):
            self.assertNotIn('suggested', boxes(props(self, self.new, after=after))['name'])

    def test_the_only_site_is_filled_in_and_of_two_none_is_guessed(self):
        found = boxes(props(self, self.new))['site']
        self.assertEqual((found['widget']['value'], found['suggested']), (str(self.site.pk), 'The only site'))
        Site.objects.create(name='Tromso', code='TR', timezone='UTC')
        self.assertIn(boxes(props(self, self.new))['site']['widget'].get('value'), (None, ''))

    def test_a_round_opens_at_the_only_site_and_asks_when_there_are_two(self):
        for name in ('farm:feeding_round', 'farm:mortality_round', 'farm:water_round'):
            with self.subTest(name):
                self.assertRedirects(self.client.get(reverse(name)), f'{reverse(name)}?site={self.site.pk}')
        Site.objects.create(name='Tromso', code='TR', timezone='UTC')
        for name in ('farm:feeding_round', 'farm:mortality_round', 'farm:water_round'):
            with self.subTest(name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_an_edit_is_never_filled_in(self):
        found = boxes(props(self, reverse('farm:productiondepartment_edit', args=[self.hall.pk])))
        self.assertEqual([name for name, field in found.items() if field.get('suggested')], [])
        self.assertIsNone(props(self, reverse('farm:productiondepartment_edit', args=[self.hall.pk])).get('again'))


class NobodysFigureTests(StockTestCase):
    def test_no_form_of_the_ledger_fills_in_a_figure(self):
        """A weight or a count is looked at, never offered: the boxes of every dialog of a unit that are figures stand empty."""
        self.stock()
        for kind in ('mortality', 'weighing', 'cull'):
            url = reverse('farm:stock_record', args=[self.t1.pk, kind])
            page = self.client.get(url, {'ui': 'next'})
            if page.status_code == 404:
                continue
            for name, box in boxes(props_of(page.content.decode(), 'record-form')).items():
                with self.subTest(kind=kind, box=name):
                    if box['widget']['kind'] == 'number':
                        self.assertNotIn('suggested', box)
