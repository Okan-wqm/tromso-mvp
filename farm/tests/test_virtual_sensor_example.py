"""The published example of virtual sensors (docs/virtual-sensors/) against the application's own chemistry core, and its
page and figures against the program. The example is a file of its own on purpose, for a reader without this
application; this holds it to the core, so the two never tell a different water."""
import contextlib
import importlib.util
import io
import sys
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from ..water import native

FOLDER = Path(settings.BASE_DIR) / 'docs' / 'virtual-sensors'
# The example takes water's density as 1 in the Debye-Hueckel constant, the core Kell's (1975): 2.2e-4 at 28 degC in fresh
# water, the largest difference of the grid below.
NEAR = 5e-4


def loaded(name):
    spec = importlib.util.spec_from_file_location(name, FOLDER / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
    return module


def printed(run):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        run()
    return out.getvalue()


class VirtualSensorExampleTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.example = loaded('virtual_sensors')
        with mock.patch.dict(sys.modules, {'virtual_sensors': cls.example}):
            cls.figures = loaded('figures')

    def core(self, temp_c, salinity, alkalinity):
        """The core's constants of a water; its alkalinity is in mg/L as CaCO3."""
        return native.water_equilibria(temp_c, salinity, alkalinity * self.example.MG_CACO3)

    def test_the_station_and_a_tank_read_as_the_core_works_them_out(self):
        """From a known water: the free gases the core gives at the station become the same totals, and at the tank's
        own pH the same free gases, fresh water to the sea."""
        example, compared = self.example, 0
        for temp_c in (2.0, 8.0, 12.0, 16.0, 28.0):
            for salinity in (0.0, 0.8, 3.0, 5.0, 12.0, 25.0, 35.0):
                for alkalinity in (0.6, 1.5, 3.0):
                    eq = self.core(temp_c, salinity, alkalinity)
                    for ph, tank_ph in ((7.6, 7.0), (7.2, 6.4), (8.0, 8.2)):
                        with self.subTest(temp_c=temp_c, salinity=salinity, alkalinity=alkalinity, ph=ph):
                            station = example.Station(temp_c, salinity, ph,
                                                      eq.co2(eq.dic(alkalinity, ph), ph) * example.MG_CO2,
                                                      4.0 * eq.h2s_share(ph))
                            totals = example.totals_of(station)
                            self.assertAlmostEqual(totals.alkalinity / alkalinity, 1.0, delta=NEAR)
                            self.assertAlmostEqual(totals.carbon / eq.dic(alkalinity, ph), 1.0, delta=NEAR)
                            self.assertAlmostEqual(totals.sulfide / 4.0, 1.0, delta=NEAR)
                            read = example.virtual(totals, example.Probe(temp_c, salinity, tank_ph))
                            self.assertAlmostEqual(read.h2s / (4.0 * eq.h2s_share(tank_ph)), 1.0, delta=NEAR)
                            self.assertAlmostEqual(
                                read.co2 / (eq.co2(eq.dic(alkalinity, tank_ph), tank_ph) * example.MG_CO2), 1.0, delta=NEAR)
                            compared += 1
        self.assertEqual(compared, 5 * 7 * 3 * 3)

    def test_the_critical_ph_is_the_cores_and_brings_the_limit_back(self):
        example, totals = self.example, self.example.Totals(2.8, 2.9, 6.0)
        eq, probe = self.core(12.0, 12.0, 2.8), example.Probe(12.0, 12.0, 7.4)
        self.assertAlmostEqual(example.ph_at_h2s(totals, probe, 2.0), eq.ph_where_h2s(6.0, 2.0), delta=1e-4)
        self.assertAlmostEqual(example.ph_at_co2(totals, probe, 15.0),
                               eq.ph_where_co2_corrected(2.8, 15.0 / example.MG_CO2), delta=1e-4)
        self.assertIsNone(example.ph_at_h2s(totals, probe, 6.0))    # the sulfide is too little at any pH
        at = example.Probe(12.0, 12.0, example.ph_at_h2s(totals, probe, 2.0))
        self.assertAlmostEqual(example.virtual(totals, at).h2s, 2.0, places=6)

    def test_a_rise_of_the_co2_raises_the_h2s_as_published(self):
        """Meriac et al. (2026, Aquacultural Engineering 114: 102736, abstract): at 12 degC and 12 g/kg the H2S rises up
        to 2.4-fold when the CO2 goes from 5 mg/L at the inlet to 15 in the tank, and about 50 % more at 30."""
        example = self.example
        totals, water = example.Totals(200.0 / example.MG_CACO3, 0.0, 1.0), example.Probe(12.0, 12.0, 7.0)
        low, tank, stress = (example.virtual(totals, example.Probe(12.0, 12.0, example.ph_of(totals, water, co2))).h2s
                             for co2 in (5.0, 15.0, 30.0))
        self.assertAlmostEqual(tank / low, 2.4, delta=0.1)
        self.assertAlmostEqual(stress / tank, 1.5, delta=0.05)

    def test_mixing_and_a_tank_over_time(self):
        example = self.example
        a, b = example.Totals(2.0, 2.0, 6.0), example.Totals(4.0, 4.0, 0.0)
        self.assertEqual(example.mixed([(1.0, a), (3.0, b)]), example.Totals(3.5, 3.5, 1.5))
        self.assertAlmostEqual(example.share_by_salinity(12.0, 34.0, 1.0), 1.0 / 3.0)
        now = b
        for _hour in range(40):
            now = example.step(now, a, flow=50.0, volume=100.0, hours=1.0, sulfide_made=1.0)
        self.assertAlmostEqual(now.alkalinity, 2.0, places=6)
        self.assertAlmostEqual(now.sulfide, 6.0 + 1.0 / 0.5, places=6)     # what it makes over what it exchanges
        whole = example.step(b, a, flow=50.0, volume=100.0, hours=2.0)
        halves = example.step(example.step(b, a, 50.0, 100.0, 1.0), a, 50.0, 100.0, 1.0)
        self.assertAlmostEqual(whole.sulfide, halves.sulfide, places=9)

    def test_a_water_that_cannot_be_is_refused(self):
        example = self.example
        for wrong in (example.Station(12.0, 12.0, 7.5, -1.0, 1.0), example.Station(12.0, 12.0, 7.5, 5.0, -1.0),
                      example.Station(50.0, 12.0, 7.5, 5.0, 1.0)):
            with self.subTest(wrong), self.assertRaises(ValueError):
                example.totals_of(wrong)
        with self.assertRaises(ValueError):
            example.virtual(example.Totals(0.1, 0.1, 1.0), example.Probe(12.0, 30.0, 9.5))

    def test_the_page_says_what_the_program_prints_and_the_figures_are_its_own(self):
        page = (FOLDER / 'README.md').read_text(encoding='utf-8')
        self.assertIn(printed(self.example.show_example).strip(), page)
        drawn = self.figures.draw()
        self.assertEqual(sorted(drawn), sorted(path.name for path in (FOLDER / 'figures').iterdir()))
        for name, svg in drawn.items():
            with self.subTest(name):
                self.assertEqual((FOLDER / 'figures' / name).read_text(encoding='utf-8'), svg)
