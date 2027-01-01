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

    def test_the_ph_from_the_totals_and_ahead_of_the_probe(self):
        """The pH the core's own carbon of a water belongs to, and the pH after the CO2 the fish breathe out."""
        example = self.example
        for temp_c, salinity, alkalinity, ph in ((12.0, 12.0, 2.8, 7.2), (4.0, 0.3, 1.0, 6.6), (16.0, 34.0, 2.3, 8.0)):
            with self.subTest(temp_c=temp_c, salinity=salinity):
                probe = example.Probe(temp_c, salinity, 7.0)
                totals = example.Totals(alkalinity, self.core(temp_c, salinity, alkalinity).dic(alkalinity, ph), 1.0)
                self.assertAlmostEqual(example.ph_from(totals, probe), ph, delta=1e-3)
                eq, later = self.core(temp_c, salinity, alkalinity), example.ph_expected(totals, probe, 8.0, 0.9)
                self.assertAlmostEqual(eq.dic(alkalinity, later), totals.carbon + 8.0 / 31.9988 * 0.9, delta=1e-3)
        self.assertIsNone(example.ph_from(example.Totals(2.0, 0.0, 1.0), example.Probe(12.0, 0.3, 7.0)))

    def test_a_dose_brings_the_wanted_ph_and_the_interlock_refuses_the_dangerous_one(self):
        example = self.example
        totals, (tank, _middle, low) = example.totals_of(example.EXAMPLE_STATION), example.EXAMPLE_TANKS.values()
        for name, (_grams, carbon) in example.REAGENTS.items():
            for salinity in (0.3, 12.0, 34.0):
                with self.subTest(name, salinity=salinity):
                    probe = example.Probe(12.0, salinity, 7.05)
                    base = example.base_for_ph(totals, probe, 7.4, carbon)
                    self.assertAlmostEqual(example.dosed(totals, probe, base, carbon)[0], 7.4, places=6)
        self.assertIsNone(example.base_for_ph(totals, low, 8.9, 1.0))      # bicarbonate cannot bring this pH
        limits = (example.LIMIT_H2S, example.LIMIT_CO2)
        self.assertTrue(example.allowed(totals, tank, -0.1, *limits))
        self.assertFalse(example.allowed(totals, tank, -0.2, *limits))
        self.assertTrue(example.allowed(totals, tank, 0.0, *limits, co2_added=2.0))
        self.assertFalse(example.allowed(totals, tank, 0.0, *limits, co2_added=12.0))
        self.assertFalse(example.allowed(totals, tank, -5.0, *limits))     # more acid than the water holds
        self.assertTrue(example.allowed(totals, low, 0.2, *limits))        # over its limits, and better for the dose
        self.assertFalse(example.allowed(totals, low, 4.0, *limits, carbon_per_base=1.0))     # bicarbonate: more CO2

    def test_the_alarm_ph_follows_the_sulfide_and_the_time_left_the_trend(self):
        example, probe = self.example, next(iter(self.example.EXAMPLE_TANKS.values()))
        totals = example.totals_of(example.EXAMPLE_STATION)
        at = [example.ph_alarm(example.Totals(totals.alkalinity, totals.carbon, sulfide), probe, 2.0, 15.0)
              for sulfide in (0.0, 3.0, 6.0, 10.0, 20.0)]
        self.assertEqual(at[0], at[1])                      # the CO2 sets it
        self.assertAlmostEqual(at[0], example.ph_at_co2(totals, probe, 15.0) + 0.10)
        self.assertTrue(at[1] < at[2] < at[3] < at[4])      # the sulfide does
        self.assertAlmostEqual(example.time_left([(0.0, 7.5), (1.0, 7.4), (2.0, 7.3)], 7.2), 1.0)
        self.assertEqual(example.time_left([(0.0, 7.3), (1.0, 7.1)], 7.2), 0.0)
        for still in ([(0.0, 7.3), (1.0, 7.3)], [(0.0, 7.3), (1.0, 7.4)], [(1.0, 7.3)]):
            self.assertIsNone(example.time_left(still, 7.2))

    def test_what_a_tank_makes_comes_back_from_its_reading(self):
        example, probe = self.example, next(iter(self.example.EXAMPLE_TANKS.values()))
        arriving = example.totals_of(example.EXAMPLE_STATION)
        water = example.step(arriving, arriving, flow=100.0, volume=50.0, hours=50.0, sulfide_made=7.0)
        self.assertAlmostEqual(example.made_in_tank(example.virtual(water, probe).h2s, probe, arriving, 100.0, 50.0), 7.0,
                               places=6)
        station = example.Station(12.0, 12.0, 7.6, 5.0, 0.5)
        self.assertAlmostEqual(example.hidden_sulfide(station, 0.5), example.totals_of(station).sulfide)
        self.assertAlmostEqual(example.probe_correction([(7.60, 7.52), (7.40, 7.34)]), 0.07)

    def test_the_loop_says_when_it_does_not_know(self):
        """No number before both readings, after an old one, or for a water that cannot be; 'starting' until the tank's
        water is exchanged; a real reading is carried on."""
        example = self.example
        tank = example.VirtualTank(100.0, 50.0, 2.0, 15.0)
        self.assertEqual(tank.read(0.0).state, 'no recent data')
        tank.station_reads(0.0, example.EXAMPLE_STATION)
        self.assertEqual(tank.read(0.0), example.Answer('no recent data'))
        probe = next(iter(example.EXAMPLE_TANKS.values()))
        tank.probe_reads(0.0, probe)
        self.assertEqual(tank.read(0.1).state, 'starting')
        self.assertEqual(tank.read(0.3), example.Answer('no recent data'))
        for quarter in range(2, 9):
            tank.station_reads(quarter * 0.25, example.EXAMPLE_STATION)
            tank.probe_reads(quarter * 0.25, probe)
        now = tank.read(2.0)
        self.assertEqual((now.state, now.alarms), ('ok', ()))
        self.assertAlmostEqual(now.h2s, example.virtual(example.totals_of(example.EXAMPLE_STATION), probe).h2s, places=9)
        tank.real_reading(2.0, 3.0)
        for quarter in range(9, 17):
            tank.station_reads(quarter * 0.25, example.EXAMPLE_STATION)
            tank.probe_reads(quarter * 0.25, probe)
        later = tank.read(4.0)
        self.assertAlmostEqual(later.h2s, 3.0, places=6)
        self.assertEqual(later.alarms, ('H2S', 'pH'))      # over the limit is below its critical pH
        silent, broken = example.Answer('no recent data'), float('nan')
        for wrong in (example.Probe(60.0, 12.0, 7.4), example.Probe(12.0, 12.0, broken), example.Probe(broken, 12.0, 7.4)):
            with self.subTest(wrong):
                tank.probe_reads(4.0, wrong)
                self.assertEqual(tank.read(4.0), silent)
        tank.probe_reads(4.0, probe)
        self.assertEqual(tank.read(4.0).state, 'ok')
        for wrong in ((7.6, -1.0, 1.0), (7.6, broken, 1.0), (7.6, 5.0, broken), (broken, 5.0, 1.0)):
            with self.subTest(wrong):
                tank.station_reads(4.0, example.Station(12.0, 12.0, *wrong))
                self.assertEqual(tank.read(4.0), silent)
        tank.station_reads(4.0, example.EXAMPLE_STATION)
        self.assertEqual(tank.read(4.0).state, 'ok')

    def test_a_reading_waits_for_the_pipe(self):
        example, probe = self.example, next(iter(self.example.EXAMPLE_TANKS.values()))
        tank = example.VirtualTank(100.0, 50.0, 2.0, 15.0, delay=1.0, oldest=9.0)
        tank.probe_reads(0.0, probe)
        tank.station_reads(0.0, example.EXAMPLE_STATION)
        self.assertEqual(tank.read(0.9).state, 'no recent data')
        self.assertEqual(tank.read(1.1).state, 'starting')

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
        for shown in (self.example.show_example, self.example.show_details, self.example.show_run):
            with self.subTest(shown.__name__):
                self.assertIn('\n'.join(line.rstrip() for line in printed(shown).strip().splitlines()), page)
        drawn = self.figures.draw()
        self.assertEqual(sorted(drawn), sorted(path.name for path in (FOLDER / 'figures').iterdir()))
        for name, svg in drawn.items():
            with self.subTest(name):
                self.assertEqual((FOLDER / 'figures' / name).read_text(encoding='utf-8'), svg)
