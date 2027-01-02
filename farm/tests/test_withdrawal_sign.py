"""The withdrawal sign of a site (LAW-12; akvakulturdriftsforskriften § 15): the program said nothing of the duty to put one up
beside the site number from the first day of a treatment until its withdrawal has ended, nor of when it can come down."""
from datetime import date
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.island_props import props_of

from ..health import sign
from ..stock.dates import shown_date
from .helpers import may_record, role
from .test_health import HealthTestCase
from .test_stock import make_unit
from .test_withdrawal_gate_coverage import edit_data


class LastDayTests(SimpleTestCase):
    def test_a_hold_that_neither_left_nor_ended_was_last_held_today(self):
        today = date(2026, 12, 28)
        self.assertEqual(sign._last_day(SimpleNamespace(left=None, ends=None), today), today)
        self.assertEqual(sign._last_day(SimpleNamespace(left=None, ends=date(2026, 12, 20)), today), date(2026, 12, 19))
        self.assertEqual(sign._last_day(SimpleNamespace(left=date(2026, 12, 3), ends=None), today), date(2026, 12, 3))


class SignTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Site reader', 'view_site'))

    def said(self, site=None):
        """The site's sign as both looks of the Sites list say it ('' when nothing is said)."""
        site = site or self.bergen
        old = self.client.get(reverse('farm:site_list'), {'ui': 'classic'})
        new = props_of(self.client.get(reverse('farm:site_list'), {'ui': 'next'}).content.decode(), 'list-page')
        [row] = [row for row in new['table']['rows'] if row['cells']['site']['text'] == site.name]
        cell = row['cells']['sign']        # one that must stand is a line in its tone, which no list folds or cuts
        said = (cell.get('alert') or {'text': cell['text'] or ''})['text']
        self.assertEqual('alert' in cell, 'must stand' in said)
        self.assertEqual(said in old.content.decode(), True)
        return said.replace('–', '')

    def up(self, days_ahead, *units):
        return (f'It must stand beside the site number, seen from the sea and the way in: harvest from '
                f'{shown_date(self.day(-days_ahead))} ({", ".join(units)}).')

    def test_it_stands_from_the_first_day_until_the_last_withdrawal_ends_and_then_can_come_down(self):
        self.assertEqual(self.said(), '')
        self.stock(unit=self.t2, count=100)
        self.treat(self.medicine(name='Short', days=2), 0, 0)
        self.treat(self.medicine(name='Long', days=7), 0, 0, units=[self.t2])
        self.assertEqual(self.said(), self.up(8, 'T-01', 'T-02'))
        self.assertEqual(self.said(self.tromso), '')

    def test_it_can_come_down_for_two_weeks_after_the_last_one_ended(self):
        self.treat(self.medicine(name='Short', days=2), 6, 6)                      # held to three days ago
        self.assertEqual(self.said(), f'No fish shown to you here is in a withdrawal since {shown_date(self.day(3))}: the sign can '
                                      'come down when that is so of every fish of the site.')

    def test_a_medicine_with_no_withdrawal_needs_none_and_an_anaesthetic_says_when(self):
        self.treat(self.medicine(name='None', days=0, kind='antibacterial'), 0, 0, reason='bacterial')
        self.assertEqual(self.said(), '')
        self.treat(self.medicine(name='Sleep vet.', days=7, kind='anaesthetic'), 0, 0, reason='sedation')
        self.assertEqual(self.said(), self.up(8, 'T-01') + ' Not when it was the sedation of a routine sea-lice count.')

    def test_it_is_said_as_the_treatment_is_saved(self):
        self.user.groups.add(role('Treats', 'add_treatment'))
        bath = self.medicine(days=7)
        page = self.client.get(reverse('farm:treatment_record'))
        data = edit_data(page.context['form'], units=[str(self.t1.pk)], medicine=str(bath.pk), method='bath', reason='sea_lice',
                         start_date=self.today.isoformat(), end_date=self.today.isoformat())
        refused = self.client.post(reverse('farm:treatment_record'), data)          # the paperwork left unsaid: ticked
        data['handling_ack'] = refused.context['form'].handling.fingerprint
        saved = self.client.post(reverse('farm:treatment_record'), data, follow=True)
        self.assertIn(f'Withdrawal sign at Bergen: {self.up(8, "T-01")}', [str(each) for each in saved.context['messages']])

    def test_only_who_reads_treatments_is_told_and_it_costs_the_same_whatever_the_units(self):
        self.treat(self.medicine(days=7), 0, 0)
        reader = get_user_model().objects.create_user('gjest', password='pw12345!')
        may_record(reader, 'view_site')
        client = Client()
        client.force_login(reader)
        self.assertNotContains(client.get(reverse('farm:site_list'), {'ui': 'classic'}), 'beside the site number')

        def cost():
            with CaptureQueriesContext(connection) as found:
                self.assertIn(self.bergen.pk, sign.of_sites([self.bergen, self.tromso]))
            return len(found)

        few = cost()
        more = [make_unit(f'T-1{number}', self.hall) for number in range(5)]
        for unit in more:
            self.stock(unit=unit, count=50)
        self.treat(self.medicine(name='Other', days=7), 0, 0, units=more)
        self.assertEqual(cost(), few)
