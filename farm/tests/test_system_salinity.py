"""A system's salinity serves a unit only by ONE rule (`farm/water/read.py` `Context.salinity_serves`; review 5 of
water-owner-keys, R5-1): the system's units share recirculating water, and the unit is no salt bath of a water with
units of no salt beside it (a fully salted loop's salinity is its units': R4-2; an empty, fallow or inactive tank
never counts: R5-5). Every reader that would take the system's salinity for a unit asks it: the look-up of a sample's
salinity, the unit's chosen values (the page, the card, the chart, the calculator, the write door's stored basis, a
live TAN's or oxygen's work-out) and the replay. The reviewer's case: a RAS whose salinity probe is on the
system (no loop point) reads 0.3 ‰, T-03 is fresh water, T-04 a salt bath at 10 ‰: 58 % at 12 °C is 5.87 mg/L there,
critical, never 6.24 OK."""
import ast
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ..forms import SystemForm
from ..models import System, Tank
from ..water import calculation, chemistry, read, services, sources
from ..water.evaluate import Status
from .helpers import point_of
from .test_stock import make_unit
from .test_water import WaterTestCase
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
        """A typed sample at `point`, taken as the system's probe reads (fresh at its time), the oxygen basis required."""
        return services.record(self.user, point=point, measured_at=self.now - timedelta(seconds=5), source='manual',
                               values={code: D(value) for code, value in values.items()}, require_basis=True)

    def test_the_write_door_never_stores_the_systems_salinity_for_a_salt_bath(self):
        """(a) Permanent: the bath's typed oxygen asks for the measured salinity; T-03's takes the system's 0.3 ‰."""
        with self.assertRaises(ValidationError) as caught:
            self.record(self.mid4, oxygen_saturation_pct='58.0', temperature_c='12.0')
        self.assertIn(SALINITY, caught.exception.message_dict)
        sample = self.record(self.mid3, oxygen_saturation_pct='58.0', temperature_c='12.0')
        self.assertEqual(sample.oxygen_basis_salinity_ppt, D('0.3'))

    def test_the_baths_own_salinity_gives_5_87_critical_on_the_write_and_the_read_path(self):
        """The reviewer's numbers: the bath's own 10 ‰ (its conductivity, 17 000 µS/cm, typed two hours ago: PSS-78
        9.99 ‰), the system's 0.3 ‰ live: 58 % at 12 °C is 5.87 mg/L, critical, typed (its stored basis, from its
        conductivity typed in the row) and live (its worked-out other unit), never 6.24 OK (review 6, N2: the bath's
        salinity from its own conductivity, so the system's 0.3 ‰ is the only salinity measured as such). A bath's typed
        salinity is tested in farm/tests/test_oxygen_bounds.py (the fully salted loop) and test_salt_added_salinity.py
        (with a measured salinity everything is worked out); an unflagged bath beside a served system salinity in
        farm/tests/test_salinity_followups.py OwnConductivityOutranksTests (review 7, R7-1, N5)."""
        exact = mg_l(58, 12, 10)
        self.assertEqual(exact.quantize(D('0.01')), D('5.87'))
        self.assertGreater(mg_l(58, 12, D('0.3')), 6)
        services.record(self.user, point=self.mid4, measured_at=self.now - timedelta(hours=2), source='manual',
                        values={'conductivity_25_us_cm': D('17000')})
        self.on(self.mid4, self.value(PCT, 58.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        live = self.latest(self.mid4).get(PCT).through
        self.assertEqual((live.value, live.judged), (D('5.87'), Status.CRITICAL))
        typed = self.record(self.mid4, oxygen_saturation_pct='58.0', temperature_c='12.0',
                            conductivity_25_us_cm='17000')
        self.assertEqual((typed.oxygen_basis_salinity_ppt, typed.oxygen_basis_salinity_source),
                         (D('10.0'), 'conductivity'))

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

    def test_the_replay_asks_the_same_rule(self):
        """(c) `system_salinity_serves`, what sensors/read.py asks: never for the bath of a mixed
        loop, for its fresh unit, for the bath once the loop is all salted; never for a point (no system tier)."""
        def serves(unit):
            return read.system_salinity_serves(Tank.objects.get(pk=unit.pk))
        self.assertEqual((serves(self.t4), serves(self.t3)), (False, True))
        self.assertFalse(read.system_salinity_serves(self.mid3))
        Tank.objects.filter(pk=self.t3.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.assertTrue(serves(self.t4))
        System.objects.filter(pk=self.ras2.pk).update(type=System.Type.FLOW_THROUGH)
        self.assertFalse(serves(self.t3))

    def test_a_mixed_loops_refusal_names_the_unit_with_no_salt(self):
        """R5-5: the bath's reason names T-03, the unit that keeps the loop's salinity off it."""
        from ..water import messages
        context = read.Context([self.mid4], self.now - read.WINDOW)
        self.assertEqual(context._salinity_refused(self.mid4),
                         str(messages.salinity_not_assumed(7, ['T-04'], ['T-03'])))


class WaterFlowTests(WaterTestCase):
    """The owner's answer of 2026-11-30: a hatchery (or a nursery, or "other") may be recirculating or flow-through, so
    its type alone cannot say how its water flows; `System.water_flow` says it (`System.water_layout`). RAS 1 a hatchery,
    T-01 and T-02 with fish, the loop's salinity 3.0 ‰ measured two hours ago."""

    def setUp(self):
        super().setUp()
        self.stock(self.t1)
        self.stock(self.t2)
        self.sample(self.loop, hours=2, salinity_ppt='3.0')

    def hatchery(self, flow, salted=()):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.HATCHERY, water_flow=flow)
        Tank.objects.filter(pk__in=[unit.pk for unit in salted]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        return System.objects.get(pk=self.ras.pk)

    def loops_of(self, unit):
        point = point_of(Tank.objects.get(pk=unit.pk))
        return read.Context([point], self.now - read.WINDOW).water_loops(point)

    def test_a_recirculating_hatchery_serves_its_loop_salinity_to_every_unit(self):
        system = self.hatchery(System.WaterFlow.RECIRCULATING)
        self.assertEqual((system.water_layout, system.salinity_serves_all, system.salt_reaches_all),
                         (System.Layout.RECIRCULATING, True, True))
        self.assertEqual((self.loops_of(self.t1), self.loops_of(self.t2)), ([self.loop], [self.loop]))
        self.sample(self.t1, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')
        nh3 = self.unit_water(Tank.objects.get(pk=self.t1.pk)).get('nh3_n_mg_l')
        self.assertIsNotNone(nh3.inputs_until['salinity_ppt'])          # the loop's, never fresh water's 0 (None)
        # under the mixed-loop rule: T-02 salted alone, the loop's salinity is not its bath's
        self.hatchery(System.WaterFlow.RECIRCULATING, salted=[self.t2])
        self.assertEqual((self.loops_of(self.t1), self.loops_of(self.t2)), ([self.loop], []))

    def test_a_flow_through_hatchery_keeps_salt_in_its_tank(self):
        system = self.hatchery(System.WaterFlow.FLOW_THROUGH, salted=[self.t2])
        self.assertEqual((system.water_layout, system.salinity_serves_all, system.salt_reaches_all,
                          system.salinity_serves_unsalted), (System.Layout.FLOW_THROUGH, False, False, True))
        self.assertEqual(read.assumed_salinities([point_of(Tank.objects.get(pk=self.t1.pk))])[self.mid1.pk], D(0))
        self.assertEqual(read.one_water([Tank.objects.get(pk=self.t1.pk)]), [Tank.objects.get(pk=self.t1.pk)])
        # its unsalted tank takes the system's salinity (the owner, 2026-11-30: review 6, R6-4), the bath never
        self.assertEqual((self.loops_of(self.t1), self.loops_of(self.t2)), ([self.loop], []))

    def test_a_hatchery_with_nothing_stated_behaves_as_before(self):
        """Not stated: salt counts as reaching every unit (no 0 assumed beside it), no salinity of the system serves."""
        system = self.hatchery(System.WaterFlow.NOT_STATED, salted=[self.t2])
        self.assertEqual((system.water_layout, system.salinity_serves_all, system.salt_reaches_all, system.water_flow_unstated),
                         (System.Layout.NOT_STATED, False, True, True))
        self.assertIsNone(read.assumed_salinities([point_of(Tank.objects.get(pk=self.t1.pk))])[self.mid1.pk])
        self.assertEqual(self.loops_of(self.t1), [])

    def test_the_type_says_it_where_it_means_it(self):
        """A RAS is recirculating and a raceway separate water whatever `water_flow` holds; the model's clean leaves
        none on them."""
        for system_type, layout in ((System.Type.RAS, System.Layout.RECIRCULATING),
                                    (System.Type.RACEWAY, System.Layout.SEPARATE)):
            with self.subTest(type=system_type):
                system = System(type=system_type, water_flow=System.WaterFlow.FLOW_THROUGH if layout ==
                                System.Layout.RECIRCULATING else System.WaterFlow.RECIRCULATING)
                self.assertEqual(system.water_layout, layout)
                system.clean()
                self.assertEqual(system.water_flow, System.WaterFlow.NOT_STATED)
                self.assertFalse(system.water_flow_unstated)

    def test_the_form_asks_the_water_flow_where_the_type_leaves_it_open(self):
        system = System.objects.get(pk=self.ras.pk)
        for system_type, asked in ((System.Type.HATCHERY, True), (System.Type.NURSERY, True), (System.Type.OTHER, True),
                                   (System.Type.RAS, False), (System.Type.FLOW_THROUGH, False)):
            with self.subTest(type=system_type):
                form = SystemForm({'type': system_type}, instance=system)
                self.assertEqual('water_flow' in form.fields, asked)
        self.assertIn('salinity', str(System._meta.get_field('water_flow').help_text))

    def test_the_system_list_asks_to_state_it(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.client.force_login(boss)
        self.hatchery(System.WaterFlow.NOT_STATED)
        asked = {'classic': 'State the water flow of these systems',
                 'next': 'How the water flows is not stated for 1 system: recirculating or flow-through.'}
        for ui, said in asked.items():
            with self.subTest(ui=ui):
                page = self.client.get(reverse('farm:system_list'), {'ui': ui})
                self.assertContains(page, said)
                self.assertContains(page, 'Water flow not stated')
        self.hatchery(System.WaterFlow.RECIRCULATING)
        for ui, said in asked.items():
            with self.subTest(ui=ui):
                page = self.client.get(reverse('farm:system_list'), {'ui': ui})
                self.assertNotContains(page, said)
                self.assertContains(page, 'Recirculating')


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

    def test_nothing_but_the_system_model_switches_on_its_type_for_the_water(self):
        """The owner's answer of 2026-11-30: the water layout is read of `System.water_layout` (`salt_reaches_all`,
        `salinity_serves_all`, `separate_water`) only. No code but farm/models/system.py names a type of system
        (`System.Type.RAS`, ...), its lists of types, or looks a system up by its type (`system__type`); the card rules of
        a system type (monitoring) choose cards, not water, and name none."""
        named = {'RECIRCULATING_TYPES', 'SEPARATE_WATER_TYPES', 'FLOW_STATED_TYPES'}
        members = set(System.Type.names)
        found = []
        for path in sorted(ROOT.glob('*/**/*.py')):
            relative = path.relative_to(ROOT).as_posix()
            if relative.split('/')[0] in ('.venv', 'node_modules', '.build', '.git'):
                continue
            if (relative == 'farm/models/system.py' or '/tests/' in relative or '/migrations/' in relative
                    or relative.startswith(('.venv/', 'node_modules/', '.build/')) or relative.endswith('tests.py')):
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and (
                        node.attr in named or node.attr in members and ast.unparse(node.value).endswith('System.Type')):
                    found.append(f'{relative}:{node.lineno} {ast.unparse(node)}')
                if isinstance(node, (ast.keyword, ast.Constant)):
                    text = node.arg if isinstance(node, ast.keyword) else node.value
                    if isinstance(text, str) and 'system__type' in text:
                        found.append(f'{relative}:{getattr(node, "lineno", 0)} {text}')
        self.assertEqual(found, [])

    def test_every_sensors_reader_of_tiers_and_a_salinity_asks_the_rule(self):
        for function in self.functions('sensors/read.py'):
            text = ast.unparse(function)
            if ('tiers(' in text or 'tiers_during(' in text) and 'SALINITY' in text:
                with self.subTest(function=function.name):
                    self.assertIn('system_salinity_rule(', text)
