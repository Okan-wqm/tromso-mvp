"""A system's salinity serves a unit only by ONE rule (`farm/water/read.py` `Context.salinity_serves`; review 5 of
water-owner-keys, R5-1): the system's units share recirculating water, and the unit is no salt bath of a water with
units of no salt beside it (a fully salted loop's salinity is its units': R4-2; an empty, fallow or inactive tank
never counts: R5-5). Every reader that would take the system's salinity for a unit asks it: the look-up of a sample's
salinity, the unit's chosen values (the page, the card, the chart, the calculator, the write door's stored basis, a
live TAN's or oxygen's work-out), the replay and the trail. The reviewer's case: a RAS whose salinity probe is on the
system (no loop point) reads 0.3 ‰, T-03 is fresh water, T-04 a salt bath at 10 ‰: 58 % at 12 °C is 5.87 mg/L there,
critical, never 6.24 OK."""
import ast
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ..models import System, Tank
from ..water import calculation, chemistry, read, services, sources
from ..water.evaluate import Status
from .helpers import point_of
from .test_stock import make_unit
from .test_water_sources import SourcesCase

D = Decimal
MG_L, PCT, TEMPERATURE, SALINITY = 'oxygen_mg_l', 'oxygen_saturation_pct', 'temperature_c', 'salinity_ppt'
ROOT = Path(__file__).resolve().parents[2]


def mg_l(percent, temperature, salinity):
    return D(str(percent)) * D(chemistry.oxygen_solubility(float(temperature), float(salinity), 1.0)) / 100


class SystemProbeTests(SourcesCase):
    """RAS 2 (recirculating, no loop point), its salinity probe on the system reading 0.3 ‰; T-03 fresh water with fish,
    T-04 with fish and salt added (a bath at 10 ‰ where measured); the oxygen limit in mg/L (critical below 6)."""

    def setUp(self):
        super().setUp()
        self.ras2 = System.objects.create(name='RAS 2', code='R2', site=self.bergen, production_department=self.hall,
                                          type=System.Type.RAS)
        self.t3 = make_unit('T-03', self.hall, system=self.ras2)
        self.t4 = make_unit('T-04', self.hall, system=self.ras2)
        Tank.objects.filter(pk=self.t4.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.mid3, self.mid4 = point_of(self.t3), point_of(self.t4)
        for unit in (self.t3, self.t4):
            self.stock(unit)
        self.limit(MG_L, critical_low='6', warning_low='7')
        self.system_probe(SALINITY, 0.3)

    def system_probe(self, code, value, seconds=10):
        key = (sources.SYSTEM, self.ras2.pk)
        item = self.value(code, value, seconds=seconds, channel_no=9)
        self.provider.now_values.setdefault(key, {}).setdefault(code, []).append(item)
        self.provider.history.setdefault(key, {}).setdefault(code, []).append(item)

    def record(self, point, **values):
        return services.record(self.user, point=point, measured_at=self.now - timedelta(minutes=30), source='manual',
                               values={code: D(value) for code, value in values.items()}, require_basis=True)

    def test_the_write_door_never_stores_the_systems_salinity_for_a_salt_bath(self):
        """(a) Permanent: the bath's typed oxygen asks for the measured salinity; T-03's takes the system's 0.3 ‰."""
        with self.assertRaises(ValidationError) as caught:
            self.record(self.mid4, oxygen_saturation_pct='58.0', temperature_c='12.0')
        self.assertIn(SALINITY, caught.exception.message_dict)
        sample = self.record(self.mid3, oxygen_saturation_pct='58.0', temperature_c='12.0')
        self.assertEqual(sample.oxygen_basis_salinity_ppt, D('0.3'))

    def test_the_baths_own_salinity_gives_5_87_critical_on_the_write_and_the_read_path(self):
        """The reviewer's numbers: the bath's own 10 ‰ (typed two hours ago), the system's 0.3 ‰ live: 58 % at 12 °C is
        5.87 mg/L, critical, typed (its stored basis) and live (its worked-out other unit), never 6.24 OK."""
        exact = mg_l(58, 12, 10)
        self.assertEqual(exact.quantize(D('0.01')), D('5.87'))
        self.assertGreater(mg_l(58, 12, D('0.3')), 6)
        services.record(self.user, point=self.mid4, measured_at=self.now - timedelta(hours=2), source='manual',
                        values={SALINITY: D('10.0')})
        self.on(self.mid4, self.value(PCT, 58.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        live = self.latest(self.mid4).get(MG_L)
        self.assertEqual((live.value, live.judged), (D('5.87'), Status.CRITICAL))
        typed = self.record(self.mid4, oxygen_saturation_pct='58.0', temperature_c='12.0')
        self.assertEqual(typed.oxygen_basis_salinity_ppt, D('10.0'))

    def test_the_systems_salinity_is_never_the_baths_shown_value_nor_its_charts(self):
        """(c) The unit's chosen salinity and its chart: the bath shows none of the system's; T-03 shows it."""
        self.assertIsNone(self.latest(self.mid4).get(SALINITY))
        self.assertEqual(self.latest(self.mid3).get(SALINITY).value, D('0.3'))
        for code, value in (('ph', '7.20'), ('alkalinity_mg_l', '90'), (TEMPERATURE, '12.0')):
            services.record(self.user, point=self.mid4, measured_at=self.now - timedelta(hours=1), source='manual',
                            values={code: D(value)})
        chart = calculation.chart_of(Tank.objects.get(pk=self.t4.pk), now=self.now)
        self.assertIsInstance(chart, calculation.Refusal)
        self.assertTrue(any('alinity' in str(label) for label in chart.missing), chart.missing)

    def test_a_live_tan_at_the_bath_is_worked_out_within_bounds(self):
        """(b) The bath's analyser TAN with its pH and temperature: no salinity of the system's, so its NH₃ is worked
        out at every salinity of its range (never exactly with the system's)."""
        self.limit('nh3_n_mg_l', critical_high='0.025', warning_high='0.0125')
        self.on(self.mid4, self.value('tan_mg_l', 0.5), self.value('ph', 7.0, channel_no=2),
                self.value(TEMPERATURE, 12.0, channel_no=3))
        nh3 = self.latest(self.mid4).get('nh3_n_mg_l')
        self.assertEqual((nh3.inputs_until[SALINITY], nh3.bounds is not None), (None, True))

    def test_an_empty_unflagged_tank_never_makes_a_salted_loop_mixed(self):
        """R5-5: T-03 salted too (the loop all salted where it holds fish); a new empty T-05 never flagged does not count:
        the loop's salinity serves the baths."""
        Tank.objects.filter(pk=self.t3.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        make_unit('T-05', self.hall, system=self.ras2)                     # new, empty, no salt flag
        self.assertEqual(self.latest(self.mid4).get(SALINITY).value, D('0.3'))

    def test_the_replay_and_the_trail_ask_the_same_rule(self):
        """(c) `system_salinity_serves`, what sensors/read.py and sensors/trail.py ask: never for the bath of a mixed
        loop, for its fresh unit, for the bath once the loop is all salted; never for a point (no system tier)."""
        self.assertEqual((read.system_salinity_serves(self.t4), read.system_salinity_serves(self.t3)), (False, True))
        self.assertFalse(read.system_salinity_serves(self.mid3))
        Tank.objects.filter(pk=self.t3.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.assertTrue(read.system_salinity_serves(Tank.objects.get(pk=self.t4.pk)))
        System.objects.filter(pk=self.ras2.pk).update(type=System.Type.FLOW_THROUGH)
        self.assertFalse(read.system_salinity_serves(Tank.objects.get(pk=self.t3.pk)))

    def test_a_mixed_loops_refusal_names_the_unit_with_no_salt(self):
        """R5-5: the bath's reason names T-03, the unit that keeps the loop's salinity off it."""
        from ..water import messages
        context = read.Context([self.mid4], self.now - read.WINDOW)
        self.assertEqual(context._salinity_refused(self.mid4),
                         str(messages.salinity_not_assumed(7, ['T-04'], ['T-03'])))


class OneRuleGuardTests(SimpleTestCase):
    """The class closed at one layer: a reader of a unit's system tier goes through the rule. In farm/water/read.py the
    functions that read a Places' system tier are these, each through `_tier_inputs`/`Places.system_salinity` or a
    reader of what is not a salinity; in sensors, a function that reads `tiers` and a salinity asks
    `system_salinity_serves`. A new reader fails here until it is reviewed and listed."""
    READ_SYSTEM_TIER = {
        '_tier_inputs': 'drops the salinity where it does not serve (THE door of the values)',
        '_at_moment': 'drops the salinity where it does not serve',
        '_places_of_tiers': 'builds the tiers',
        'latest': 'collects the targets to ask and the system point shown; its values come from _tier_inputs',
        '_system_place': 'the place a bare unit is read at (no value)',
        '_verdicts': "the worked-out NH₃ records of the system's points (no salinity is taken)",
        '_worked_said': "the worked-out NH₃ records of the system's points",
        'reading_places': 'every point of every place, what a Context is built over (no value)',
        'live_worked_at': 'the targets to ask (its values come from _standing_worked)',
    }

    def functions(self, path):
        tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
        return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]

    def test_every_reader_of_a_system_tier_in_the_read_is_listed(self):
        found = set()
        for function in self.functions('farm/water/read.py'):
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr in ('system_targets',) or (
                        isinstance(node, ast.Attribute) and node.attr == 'system'
                        and isinstance(node.value, ast.Name) and node.value.id in ('where', 'each', 'places')):
                    found.add(function.name)
        self.assertEqual(found - set(self.READ_SYSTEM_TIER), set())

    def test_every_sensors_reader_of_tiers_and_a_salinity_asks_the_rule(self):
        for path in ('sensors/read.py', 'sensors/trail.py'):
            for function in self.functions(path):
                text = ast.unparse(function)
                if 'tiers(' in text and 'SALINITY' in text:
                    with self.subTest(path=path, function=function.name):
                        self.assertIn('system_salinity_serves(', text)
