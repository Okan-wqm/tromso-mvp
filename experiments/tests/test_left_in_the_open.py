"""Fish stocked inside a confidential trial, in a tank the trial has left. Not one line of theirs was for the people who keep
the tank: it read as "fish data not shared", so nobody outside the trial fed them, counted their dead or saw the withdrawal
that holds them. They are read now as fish moved out of a trial's tank are: how many, their weight as of today, the table that
feeds them, the withdrawal and its end. What was done to them in the trial, the day they were stocked and the words written then
stay the trial's, and every place says so."""
import html
import json
import re
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import sealing
from farm import withdrawal_gate
from farm.models import Batch, FeedingRecord, HandlingPlanItem, MedicineWithdrawal, Tank
from farm.stock import read as stock_read, services as stock_services

from .. import services
from . import world
from .test_confidential import in_look
from .test_filters_named import MANIFEST
from .test_moved_out_weight import day_of, table

LOOKS = ('classic', 'next')
DATA = re.compile(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.S)


def read_out(page):
    """The words of a page as a person reads them: what the new look draws from its data, then the text between the tags."""
    drawn = ' '.join(json.dumps(json.loads(data), ensure_ascii=False) for data in DATA.findall(page))
    text = re.sub(r'<[^>]+>', ' ', re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', page, flags=re.S))
    return re.sub(r'\s+', ' ', f'{drawn} {html.unescape(text)}')


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class LeftCase(TestCase):
    """X's first tank, R-1, left X yesterday: 500 fish of 40 g stocked there on X's second day, 7 dead since, fed once, bathed
    with a medicine whose withdrawal holds them for 30 days. The farm's own table is the tank's since before X."""

    ended = True

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.left = cls.sealed_tanks[0]
        for number, tank in enumerate(cls.sealed_tanks, 1):
            Tank.all_objects.filter(pk=tank.pk).update(code=f'R-{number}', name='')
        cls.left.refresh_from_db()
        table(cls, 'The farm’s own table', '1.00', '1.00', cls.left, valid_from=cls.today - timedelta(days=40))
        with withdrawal_gate.opened('test fixture: the withdrawal of the medicine given in the trial'):
            MedicineWithdrawal.objects.create(medicine=cls.medicine, days=30)
        stock_services.record_mortality(cls.boss, unit=cls.left, batch=cls.sealed_batch, day=cls.today - timedelta(days=2), count=7,
                                        cause='disease')
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.keeper = world.person('keeper', *rights)
        cls.experiment.refresh_from_db()
        if cls.ended:
            with world.as_person(cls.lead):
                services.end(cls.lead, cls.experiment, cls.today - timedelta(days=1), 'Done', cls.experiment.version)
        cls.stocked = cls.sealed_batch.input_date

    def page(self, address, user=None, look='', **query):
        client = in_look(Client(), look)
        client.force_login(user or self.keeper)
        return client.get(address, query)

    def text(self, address, user=None, look='', **query):
        response = self.page(address, user, look, **query)
        self.assertEqual(response.status_code, 200, address)
        return read_out(response.content.decode())


class LeftInTheOpenTests(LeftCase):
    def test_the_fish_are_the_keepers_and_their_past_is_not(self):
        with sealing.as_viewer(self.keeper):
            batch = Batch.objects.get(pk=self.sealed_batch.pk)
            stock = stock_read.stock_of([self.left])[self.left.pk]
            self.assertEqual((stock.count, stock_read.withheld([self.left])), (493, frozenset()))
            self.assertTrue(batch.stocking_unseen)
            self.assertEqual((batch.called, stock.days(self.today)), ('', None))
            self.assertFalse(FeedingRecord.objects.filter(pk=self.feeding.pk).exists())
            self.assertEqual(set(stock_read.operations_of(batch)), set())
            # a copy of the row as it is stored says the stocking: it is left out of the database viewer
            self.assertFalse(sealing.narrow(Batch._base_manager.filter(pk=batch.pk), said=True).exists())
            mine = day_of(self.left, self.today)
        with sealing.system('the test: what the system reads'):
            self.assertEqual(day_of(self.left, self.today), mine)
        with sealing.as_viewer(self.lead):
            self.assertEqual((batch.stocking_unseen, batch.called), (False, 'XQZ batch'))
            self.assertEqual(stock_read.stock_of([self.left])[self.left.pk].days(self.today), (self.today - self.stocked).days)

    def test_every_page_of_the_tank_says_the_fish_their_weight_their_table_and_the_withdrawal(self):
        stocked = f'{self.stocked:%d.%m.%Y}'
        drawer, board = {'unit': str(self.left.pk)}, reverse('farm:meal_board')
        for look in LOOKS:
            with self.subTest(look=look):
                page = self.text(reverse('farm:production_units'), look=look, **drawer)
                for words in (self.sealed_batch.code, '493', '40.0 g as stocked, the day not shown', 'Medicine withdrawal decides: harvest from',
                              'The farm’s own table', 'since a day not shown'):
                    self.assertIn(words, page)
                self.assertNotIn(stocked, page)
                self.assertNotIn('fish data not shared', page)
                meals = self.text(board, look=look)
                for words in ('493', '40.0 g as stocked, the day not shown', 'The farm’s own table'):
                    self.assertIn(words, meals)
                self.assertNotIn(stocked, meals)
                harvest = self.text(reverse('farm:stock_harvest', args=[self.left.pk]), look=look)
                self.assertIn('Not suitable for harvest', harvest)
                for page in (page, meals, harvest):
                    self.assertNotIn('XQZ', page.replace('XQZ loop', '').replace('XQZ-S', ''))

    def test_the_batch_says_what_is_not_shown_and_nobody_outside_corrects_it(self):
        address = reverse('farm:stock_batch', args=[self.sealed_batch.pk])
        for look in LOOKS:
            with self.subTest(look=look):
                page = self.text(address, look=look)
                self.assertIn('stocked in confidential work', page)
                self.assertNotIn('XQZ batch', page)
                self.assertIn('XQZ batch', self.text(address, self.lead, look))
        with world.as_person(self.keeper), self.assertRaises(ValidationError):
            stock_services.correct_batch(self.keeper, batch=self.sealed_batch, year_class=2026)

    def test_a_planned_harvest_is_not_found_by_the_name_they_are_not_told(self):
        plan = HandlingPlanItem.objects.create(unit=self.left, batch=self.sealed_batch, kind='transport',
                                               date=self.today + timedelta(days=40), planned_count=10)
        for look in LOOKS:
            for query, user, there in (('XQZ batch', self.keeper, False), (self.sealed_batch.code, self.keeper, True),
                                       ('XQZ batch', self.lead, True)):
                with self.subTest(look=look, query=query, user=user):
                    page = self.page(reverse('farm:handlingplanitem_list'), user, look, q=query).content.decode()
                    self.assertEqual(str(plan.pk) in page, there)

    def test_their_dead_are_counted_by_who_keeps_the_tank_and_a_weighing_of_theirs_is_said_with_its_day(self):
        with world.as_person(self.keeper):
            stock_services.record_mortality(self.keeper, unit=self.left, batch=self.sealed_batch, day=self.today, count=3,
                                            cause='disease')
            stock_services.record_weighing(self.keeper, unit=self.left, batch=self.sealed_batch, day=self.today,
                                           avg_weight_g=Decimal(44))
        said = f'44.0 g weighed {self.today:%d.%m.%Y}'
        for look in LOOKS:
            with self.subTest(look=look):
                page = self.text(reverse('farm:production_units'), look=look, unit=str(self.left.pk))
                self.assertIn('490', page)
                self.assertIn(said, page)


class StillTheTrialsTests(LeftCase):
    """The same tank while the trial keeps it."""

    ended = False

    def test_nothing_is_told(self):
        with sealing.as_viewer(self.keeper):
            self.assertFalse(Batch.objects.filter(pk=self.sealed_batch.pk).exists())
            self.assertFalse(Tank.objects.filter(pk=self.left.pk).exists())
        for look in LOOKS:
            with self.subTest(look=look):
                page = self.text(reverse('farm:production_units'), look=look)
                self.assertNotIn('493', page)
                self.assertNotIn(self.sealed_batch.code, page)
