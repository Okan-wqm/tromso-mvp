"""Every ration a page shows says what its temperature is (REVIEW-4 P4-1; the owner, 2026-12-01): measured, a temperature
profile's, or a stand-in (the species' optimum, the default temperature for rations), the stand-in as a warning to record
a temperature. FP-02, the source's silent default, must not come back through any page.

- The source scan: no template or page code reads a ration basis' temperature figure on its own
  (`basis.temperature.value_c`, `end.temperature.value_c`), only through `Basis.temperature_said`; and every template or
  page module that shows a ration (`ration_kg`) also shows the stand-in's warning (`stand_in_note`).
- The words of the meal board's "How rations are worked out" say the growth cap as `Basis.caps_growth` applies it."""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

from .. import words
from ..feeding import ration

ROOT = Path(__file__).resolve().parents[2]
# Every page and dialog that shows a ration, its temperature, a next meal or a plan's feed: the rendered guard
# (test_production_plan.TemperatureProfileTests.test_every_page_that_shows_a_ration_says_its_temperatures_source) renders
# each, in both looks, for a stand-in unit and a profile unit. A new such page joins this set (REVIEW-5 P5-3); the source
# scan below is the cheap tripwire beside it.
RATION_PAGES = {'meal board', 'drawer', 'feeding days', 'record meal', 'growth plan', 'batch plan', 'production plans',
                'monitor card', 'feed plan'}
READS_ITS_FIGURE = re.compile(r'(basis|end)\.temperature\.value_c')
# the modules that compute the ration and its words, not pages: they read the figure to work with it
COMPUTE = {'farm/feeding/ration.py', 'farm/feeding/projection.py', 'farm/harvest/forecast.py'}
# not pages: the layout guard's fixed lines carry the attributes the template reads (core/layout_pages.py); the feeding
# views put the next meal's kilos in the record dialog's amount, and the board's template says its source
# farm/templatetags/feeding.py: the meal board's pips ask whether there is a next meal (8-G4), never show it
NOT_A_PAGE = {'core/layout_pages.py', 'farm/feeding/views.py', 'farm/templatetags/feeding.py'}


def sources():
    """(path from the root, text) of every template and every non-test Python module of the apps that draw pages."""
    found = [*ROOT.joinpath('templates').rglob('*.html')]
    for app in ('farm', 'monitoring', 'core', 'inventory', 'reports'):
        found += [path for path in ROOT.joinpath(app).rglob('*.py')
                  if 'tests' not in path.parts and 'migrations' not in path.parts and not path.name.startswith('tests')]
    return [(path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8')) for path in found]


class SourceSaidTests(SimpleTestCase):
    def test_no_page_shows_a_rations_temperature_without_its_source(self):
        bare = [path for path, text in sources() if path not in COMPUTE and READS_ITS_FIGURE.search(text)]
        self.assertEqual(bare, [], 'a page reads the ration temperature\'s figure alone: use Basis.temperature_said')

    def test_every_page_that_shows_a_ration_warns_of_a_stand_in(self):
        silent = [path for path, text in sources() if path not in COMPUTE | NOT_A_PAGE
                  and ('ration_kg' in text or 'next_meal_kg' in text) and 'stand_in_note' not in text]
        self.assertEqual(silent, [], 'a page shows a ration and not the stand-in warning (Basis.stand_in_note)')


class Measured:
    """A temperature measured (feeding/temperature.Temperature: only its value is read here)."""
    value_c = Decimal(10)


class Named:
    name = 'Hall B'


def basis(temperature):
    """A basis with a ration read at `temperature` (its SFR's figure is not read here)."""
    return ration.Basis(Decimal(50), temperature=temperature, sfr=ration.Sfr(Decimal('1.2'), Decimal(10), None, None))


class WordsTests(SimpleTestCase):
    def test_the_meal_boards_words_say_the_cap_as_the_rule_applies_it(self):
        # the owner, 2026-12-01: capped where the temperature is measured or a profile's, not at a stand-in
        caps = [basis(temperature).caps_growth for temperature in (
            Measured(), ration.PlannedTemperature(Decimal(10), Named()),
            ration.SeaTemperature(Decimal(10), date(2026, 12, 28), Decimal(5), Decimal(2)), ration.StandIn(Decimal(10), ration.SPECIES_OPTIMUM),
            ration.StandIn(Decimal(10), ration.DEFAULT_SETTING))]
        self.assertEqual(caps, [True, True, True, False, False])
        said = str(words.THE_RATION_IS_THE_ESTIMATED_BIOMASS_TIMES)
        for part in ('the unit’s measured one', 'the temperature profile in force',
                     'the species’ optimum or the default temperature for rations',
                     'not counted as growth where the temperature is measured or a profile’s or the open sea’s',
                     'or the open sea’s, where the site reads Copernicus Marine',
                     'at the species’ optimum or the default it is'):
            self.assertIn(part, said)
        self.assertIn('the species’ optimum or the default temperature for rations',
                      str(words.A_PROTOCOL_GIVES_PER_WEIGHT_BAND))

    def test_the_help_says_feed_outside_the_table_counts_at_the_nearest_column(self):
        # 8-G1 (the owner, 2026-12-06): the board's "How rations are worked out" and the table's own help say the rule
        for said in (words.THE_RATION_IS_THE_ESTIMATED_BIOMASS_TIMES, words.ONE_ROW_PER_WEIGHT_BAND_FROM):
            self.assertIn('up to the ration of the table’s nearest column', str(said))

    def test_a_stand_in_says_itself_as_a_warning_and_a_profile_without_points_is_named(self):
        stand_in = basis(ration.StandIn(Decimal(10), ration.DEFAULT_SETTING))
        self.assertEqual((stand_in.temperature_said, stand_in.stand_in_note, stand_in.source_note),
                         ('at 10.0 °C, default setting',
                          'no temperature measured: ration at 10.0 °C, the default setting — record a temperature', ''))
        optimum = basis(ration.StandIn(Decimal(12), ration.SPECIES_OPTIMUM))
        self.assertEqual(optimum.stand_in_note,
                         'no temperature measured: ration at 12.0 °C, the species optimum — record a temperature')

        gap = basis(ration.StandIn(Decimal(10), ration.DEFAULT_SETTING, gap=Named()))
        self.assertEqual(gap.stand_in_note, 'no temperature measured: ration at 10.0 °C, the default setting — record a '
                                            'temperature; the temperature profile Hall B has no points')
        profile = basis(ration.PlannedTemperature(Decimal('10.8'), Named()))
        self.assertEqual((profile.source_note, profile.stand_in_note), ('at 10.8 °C, temperature profile Hall B', ''))
        self.assertEqual((basis(Measured()).temperature_said, basis(Measured()).source_note), ('at 10.0 °C, measured', ''))
