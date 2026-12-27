"""What a card, a wall and the designer say is what is so (the audit of 12.2026): the bar is drawn on the limit that judged
the value (MON-10), a time is on the unit's own site's clock (MON-14), a copy's name fits its column (MON-15), the preview
never calls a unit empty for a person who may not read its fish, and opens for whoever may open the designer (MON-16), a
wall says that its board was deleted (MON-18) and has a heading (MON-C5)."""
import json
from decimal import Decimal as D
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase
from django.urls import reverse

from farm.models import ProductionDepartment, Site, WaterLimit
from farm.tests.helpers import make_species, stock_fish
from farm.tests.test_stock import make_unit
from monitoring import read
from monitoring.cards import builtin, render
from monitoring.models import CardTemplate, MonitorBoard

from . import MonitoringCase, chosen


def limit(critical_low=None, warning_low=None, warning_high=None, critical_high=None):
    return SimpleNamespace(critical_low=critical_low, warning_low=warning_low, warning_high=warning_high,
                           critical_high=critical_high)


class JudgingRowTests(SimpleTestCase):
    def test_the_worst_row_then_the_strictest(self):
        salmon, lump = limit(D(4), D(5)), limit(D(7), D(8))
        strict = limit(D('7.5'), D(8))
        for value, rows, wanted in ((D('6.5'), (salmon, lump), lump), (D('6.5'), (lump, salmon), lump),
                                    (D(3), (salmon, lump, strict), strict),           # critical by all: the highest bound
                                    (D('7.5'), (salmon, lump), lump),                 # a warning by one
                                    (D(9), (salmon, lump), lump),                     # inside both: the nearer
                                    (D(20), (limit(None, None, D(16), D(18)), limit(None, None, D(12), D(14))), None)):
            with self.subTest(value=value):
                self.assertIs(render.judging(value, rows), rows[1] if wanted is None else wanted)


class CardSaysTests(MonitoringCase):
    def test_the_bar_is_the_limit_that_judged(self):
        """A sea cage of salmon with lumpfish; the lumpfish's limit judges 6.5 mg/L critical."""
        lumpfish = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', cleaner_fish_type='lumpfish')
        fjord = Site.objects.create(name='Fjord', code='FJ', type='sea_cage', timezone='UTC', latitude=D('60.1'), longitude=D('5.1'))
        cage = make_unit('C-01', ProductionDepartment.objects.create(site=fjord, name='Cages', code='CG'))
        stock_fish(self.user, cage, 1000, '50', 6, species=self.salmon)
        stock_fish(self.user, cage, 100, '30', 5, species=lumpfish)
        self.limit('oxygen_mg_l', critical_low=4, warning_low=5)
        WaterLimit.objects.create(species=lumpfish, parameter='oxygen_mg_l', water_type='any', critical_low=D(7), warning_low=D(8))
        self.sample(cage, hours=1, temperature_c='9', oxygen_mg_l='6.5')
        [card] = read.cards([cage], self.reader, chosen({cage.pk: 'detailed'}), 'stocked')
        bar = render.bar(render.face(card.middle_water.get('oxygen_mg_l'), card.now))
        [zone] = [band for band in bar.bands if band.start <= bar.marker < band.start + band.width]
        self.assertEqual(zone.kind, 'critical')
        self.assertIn('critical below 7.00', bar.sentence)

    def test_a_big_cards_clock_is_the_sites(self):
        site = Site.objects.create(name='Chile', code='CL', type='sea_cage', timezone='America/Santiago', latitude=D('-41.4'),
                                   longitude=D('-72.9'))
        cage = make_unit('C-01', ProductionDepartment.objects.create(site=site, name='Cages', code='CG'))
        stock_fish(self.user, cage, 100, '50', 5, species=self.salmon)
        self.sample(cage, hours=1, temperature_c='9', oxygen_mg_l='9')
        [card] = read.cards([cage], self.reader, chosen({cage.pk: 'detailed'}), 'stocked')
        said = [row.arrived for column in render.water_rows(card) for row in column]
        at = card.middle_water.get('oxygen_mg_l').at.astimezone(ZoneInfo('America/Santiago'))
        self.assertTrue(said and all(f'{at:%H:%M}' in each for each in said), said)


class TemplateTests(MonitoringCase):
    def copy(self, template):
        return self.client.post(reverse('monitoring:cardtemplate_copy', args=[template.pk]))

    def test_a_long_name_is_cut_to_fit_and_every_copy_has_its_own(self):
        self.as_person('designer', 'view_cardtemplate', 'add_cardtemplate', 'change_cardtemplate')
        for length in (93, 100):
            template = CardTemplate.objects.create(name='N' * length, layout=builtin.DETAILED_LAYOUT, schema_version=1)
            for _press in range(11):
                self.assertEqual(self.copy(template).status_code, 302)
        names = list(CardTemplate.objects.filter(name__startswith='NNN').values_list('name', flat=True))
        self.assertEqual((len(names), len(set(names)), max(map(len, names))), (24, 24, 100))
        self.assertIn('N' * 93 + ' (copy)', names)
        self.assertIn('N' * 92 + '… (copy)', names)

    def preview(self):
        return self.client.post(reverse('monitoring:cardtemplate_preview'), json.dumps(
            {'layout': builtin.DETAILED_LAYOUT, 'unit': str(self.t1.pk)}), content_type='application/json')

    def test_the_preview_says_that_the_fish_are_not_shown_and_never_empty(self):
        self.as_person('designer', 'change_cardtemplate')
        html = self.preview().json()['html']
        self.assertIn('Fish: not shown to you', html)
        self.assertNotIn('data-state', html)
        self.assertNotIn('Empty', html)

    def test_who_may_make_a_template_sees_its_preview(self):
        self.as_person('maker', 'view_cardtemplate', 'add_cardtemplate', 'view_stockoperation')
        self.assertEqual(self.client.get(reverse('monitoring:cardtemplate_create')).status_code, 200)
        self.assertIn('data-state', self.preview().json()['html'])


class WallTests(MonitoringCase):
    def setUp(self):
        super().setUp()
        self.board = MonitorBoard.objects.create(name='Hall wall')
        self.board.rows.create(unit=self.t1)

    def test_a_wall_whose_board_was_deleted_says_so(self):
        self.as_person('looker', 'view_stockoperation')
        address = {'board': self.board.pk, 'wall': '1'}
        cards = reverse('monitoring:cards')
        self.assertNotContains(self.client.get(cards, address), 'was deleted')
        MonitorBoard.objects.filter(pk=self.board.pk).update(is_deleted=True)
        shown = self.client.get(cards, address)
        self.assertContains(shown, 'This board was deleted, so no unit is shown.')
        self.assertNotContains(shown, 'boards-link')                                   # they may not open the boards
        self.as_person('keeper', 'view_stockoperation', 'view_monitorboard')
        self.assertContains(self.client.get(cards, address), f'href="{reverse("monitoring:monitorboard_list")}"')

    def test_a_wall_has_one_heading_with_its_boards_name(self):
        self.as_person('looker', 'view_stockoperation')
        page = reverse('monitoring:monitor')
        self.assertContains(self.client.get(page, {'board': self.board.pk, 'wall': '1'}), '<h1 class="sr-only">Hall wall</h1>')
        self.assertNotContains(self.client.get(page, {'board': self.board.pk}), '<h1 class="sr-only">')
