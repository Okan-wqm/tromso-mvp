"""A site's permitted biomass (MTB, akvakulturdriftsforskriften § 47; law check LAW-8): typed on the site's form, what the site
holds now shown against it on the site's card in both looks, warned of above it and never refused. The monthly report's part is in
reports/tests/test_permitted.py."""
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.island_props import props_of

from ..models import Site, Tank
from .helpers import role
from .test_sites import site_data
from .test_stock import StockTestCase

LIST = 'farm:site_list'
OVER = 'Over MTB'
TO_DO = ': harvest or move fish, and check the permits'


class PermittedBiomassTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Site keeper', 'view_site', 'add_site', 'change_site'))
        self.stock(count=2000, weight='125')                                    # 250 kg in T-01
        self.stock(self.t2, count=1000, weight='500')                           # 500 kg in T-02
        Tank.objects.filter(pk=self.p1.pk).update(status=Tank.Status.PREPARING)
        self.p1.refresh_from_db()
        self.stock(self.p1, count=100, weight='100', ack=True)                  # 10 kg at the other site

    def permit(self, kilos, site=None):
        Site.objects.filter(pk=(site or self.bergen).pk).update(max_biomass_kg=kilos)

    def said(self):
        """({site's name: what its card says of the permitted biomass in the new look}, the classic page)."""
        page = props_of(self.client.get(reverse(LIST), {'ui': 'next'}).content.decode(), 'list-page')
        cells = {row['cells']['site']['text']: row['cells']['biomass'] for row in page['table']['rows']}
        return ({name: (cell['text'], cell['sub'], [chip['text'] for chip in cell['chips']]) for name, cell in cells.items()},
                self.client.get(reverse(LIST), {'ui': 'classic'}))

    def test_the_card_says_what_the_site_holds_of_what_it_may(self):
        self.permit(1000)
        cells, classic = self.said()
        self.assertEqual(cells, {'Bergen': ('1,000 kg', ['750 kg now (75 %)'], []), 'Tromso': (None, [], [])})
        self.assertContains(classic, '750 kg now (75 %)', count=1)
        self.assertNotContains(classic, OVER)
        self.permit(750)                                                        # all of it, and no more
        self.assertEqual(self.said()[0]['Bergen'], ('750 kg', ['750 kg now (100 %)'], []))
        self.permit(600)
        cells, classic = self.said()
        self.assertEqual(cells['Bergen'], ('600 kg', [f'750 kg now (125 %){TO_DO}'], [OVER]))
        self.assertContains(classic, OVER, count=1)
        self.assertContains(classic, TO_DO, count=1)

    def test_a_sea_site_without_one_says_so_and_no_other(self):
        Site.objects.filter(pk=self.tromso.pk).update(type='sea_cage', latitude=69, longitude=19)
        cells, classic = self.said()
        self.assertEqual(cells, {'Bergen': (None, [], []), 'Tromso': ('not entered', [], [])})
        self.assertContains(classic, 'not entered', count=1)

    def test_who_may_not_read_all_its_fish_is_told_no_sum(self):
        self.permit(600)
        with mock.patch('farm.stock.read.withheld', return_value=frozenset({self.t2.pk})):
            cells, classic = self.said()
        told = 'What it holds is not shown: you may not see the fish of all its units.'
        self.assertEqual(cells['Bergen'], ('600 kg', [told], []))
        self.assertContains(classic, told, count=1)
        self.assertNotContains(classic, 'kg now')
        reader = get_user_model().objects.create_user('liv', 'liv@example.com', 'x')
        reader.groups.add(role('Sites only', 'view_site'))                      # no right on the stock at all
        self.client.force_login(reader)
        cells, classic = self.said()
        self.assertEqual(cells['Bergen'], ('600 kg', [], []))
        self.assertNotContains(classic, 'kg now')

    def test_it_is_typed_corrected_and_cleared_on_the_form_and_the_log_keeps_it(self):
        edit = reverse('farm:site_edit', args=[self.bergen.pk])
        def send(kilos):
            return self.client.post(edit, site_data(name='Bergen', code='BG', timezone='UTC', max_biomass_kg=kilos,
                                                    version=str(Site.objects.get(pk=self.bergen.pk).version)))
        self.assertContains(self.client.get(edit), 'maksimalt tillatt biomasse')
        for typed, kept in (('3120000,5', Decimal('3120000.50')), ('3120000', Decimal(3120000)), ('', None)):
            if ',' in typed:
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'nb'                   # a decimal comma, as Norwegian writes it
            else:
                self.client.cookies.pop(settings.LANGUAGE_COOKIE_NAME, None)
            self.assertEqual(send(typed).status_code, 302, typed)
            self.assertEqual(Site.objects.get(pk=self.bergen.pk).max_biomass_kg, kept)
        for wrong in ('0', '-5'):
            self.assertEqual(send(wrong).context['form'].errors['max_biomass_kg'],
                             ['Give the kilos the permits allow, or leave it empty.'])
