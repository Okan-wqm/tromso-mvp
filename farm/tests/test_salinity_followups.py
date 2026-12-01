"""Review 6 of water-owner-keys (wip/water-salinity-followups). R6-1: a unit flagged fresh water whose own measured
conductivity proves salt (PSS-78 at 5 ‰ or more) is never taken as 0: the salinity PSS-78 gives is used, for the
oxygen and the NH₃, saying that the unit's water origin is to be set; ordinary fresh water keeps its 0. R6-3: PSS-78
reads a conductivity probe and a conductivity typed in the same row at the write door (a basis "conductivity"); the
uncompensated conductivity is never read. R6-4 (the owner, 2026-11-30): a system's salinity serves the unsalted units
of flow-through and recirculating water, never separate water bodies (cages, ponds, raceways). R6-2: the units of a
mixed loop are counted on the value's day. N1: beyond PSS-78's 42 ‰ no salinity is taken from a conductivity."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ..models import System, Tank
from ..water import chemistry, messages, parameters, read, services, sources
from ..water.evaluate import Status
from .helpers import point_of, stock_fish
from .test_stock import make_unit
from .test_water import WaterTestCase
from .test_water_sources import SourcesCase

D = Decimal
MG_L, PCT, TEMPERATURE, SALINITY, COND = ('oxygen_mg_l', 'oxygen_saturation_pct', 'temperature_c', 'salinity_ppt',
                                          'conductivity_25_us_cm')
NH3 = 'nh3_n_mg_l'


def mg_l(percent, temperature, salinity):
    return (D(str(percent)) * D(chemistry.oxygen_solubility(float(temperature), float(salinity), 1.0)) / 100).quantize(
        D('0.01'))


class ConductivityProvesSaltTests(SourcesCase):
    """R6-1, the reviewer's case: T-01 a trout tank flagged fresh water given a salt bath (about 10 ‰) nobody flagged;
    the fish's oxygen limit in mg/L (critical below 6): 58 % at 12 °C is 6.25 mg/L at 0 ‰ (OK) and 5.87 at the 9.99 ‰
    PSS-78 gives 17 000 µS/cm (critical)."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(MG_L, critical_low='6', warning_low='7')
        self.assertEqual((mg_l(58, 12, 0), mg_l(58, 12, 10)), (D('6.25'), D('5.87')))

    def record(self, seconds=5, **values):
        return services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(seconds=seconds),
                               source='manual', values={code: D(value) for code, value in values.items()},
                               require_basis=True)

    def test_the_write_door_stores_the_salinity_the_conductivity_proves(self):
        sample = self.record(oxygen_saturation_pct='58.0', temperature_c='12.0', conductivity_25_us_cm='17000')
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                         (D('10.0'), 'conductivity'))
        reading = self.latest().get(PCT)
        self.assertEqual((reading.through.value, reading.judged), (D('5.87'), Status.CRITICAL))

    def test_the_read_path_takes_it_live(self):
        """A live 58 % and 12 °C, the conductivity probe at 17 000 µS/cm on the tank's own point."""
        self.on(self.mid1, self.value(PCT, 58.0), self.value(TEMPERATURE, 12.0, channel_no=2),
                self.value(COND, 17000.0, channel_no=3))
        reading = self.latest().get(PCT)
        self.assertEqual((reading.through.value, reading.judged), (D('5.87'), Status.CRITICAL))
        self.assertIn(str(messages.CONDUCTIVITY_SAYS_SALT), reading.through.note)

    def test_a_typed_conductivity_at_the_point_serves_a_sample_without_one(self):
        self.sample(hours=2, conductivity_25_us_cm='17000')
        self.sample(hours=1, oxygen_saturation_pct='58.0', temperature_c='12.0')
        reading = self.latest().get(PCT)
        self.assertEqual((reading.through.value, reading.judged), (D('5.87'), Status.CRITICAL))

    def test_ordinary_fresh_water_keeps_its_0(self):
        """The line at 2 ‰ (review 7, R7-3): 1 000, 1 500 and 3 000 µS/cm (PSS-78 0.49, 0.75 and 1.56 ‰: ordinary and
        hard fresh water) and 3 500 (1.83 ‰) keep fresh water's 0; 3 800 (2.00 ‰, at the line) and 4 000 (2.11 ‰) take
        the conductivity's salinity."""
        for minutes, (conductivity, salinity, source) in enumerate((
                ('1000', D(0), 'fresh_water'), ('1500', D(0), 'fresh_water'), ('3000', D(0), 'fresh_water'),
                ('3500', D(0), 'fresh_water'), ('3800', D('2.0'), 'conductivity'),
                ('4000', D('2.1'), 'conductivity'))):
            with self.subTest(conductivity=conductivity):
                sample = self.record(60 * (minutes + 1), oxygen_saturation_pct='58.0', temperature_c='12.0',
                                     conductivity_25_us_cm=conductivity)
                self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                                 (salinity, source))

    def test_the_ammonia_takes_it_too(self):
        """Review 7, R7-2 (the coordinator's decision): a unit marked fresh whose own conductivity proves salt is one salt
        was added to: its NH₃ is worked out as salt-added water (Rule S, the safe side). TAN 2.0 mg/L, pH 7.5, 12 °C,
        17 000 µS/cm is 0.0136 mg/L, a warning (main's value, and the value once the unit is marked salt added), never
        0.0113 OK on the sea path."""
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.sample(hours=1, tan_mg_l='2.000', ph='7.50', temperature_c='12.0', conductivity_25_us_cm='17000')
        nh3 = self.latest().get(NH3)
        self.assertIsNotNone(nh3.inputs_until[SALINITY])
        self.assertIn(str(messages.CONDUCTIVITY_SAYS_SALT), nh3.note)
        self.assertEqual((nh3.value, nh3.judged), (D('0.0136'), Status.WARNING))
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        flagged = self.latest().get(NH3)
        self.assertEqual((flagged.value, flagged.judged), (nh3.value, Status.WARNING))

    def test_beyond_pss78_no_salinity_and_no_0(self):
        """N1: 70 000 µS/cm is 47.9 ‰ by PSS-78, beyond its 42: no salinity from it, and fresh water's 0 is not taken
        either: the oxygen is judged on its bounds; the door asks for the salinity."""
        self.sample(hours=1, oxygen_saturation_pct='58.0', temperature_c='12.0', conductivity_25_us_cm='70000')
        reading = self.latest().get(PCT)
        self.assertIsNotNone(reading.through.bounds)
        self.assertEqual(reading.through.bounds_why, str(messages.CONDUCTIVITY_BEYOND_PSS78))      # review 7, N4
        with self.assertRaises(ValidationError) as caught:
            self.record(oxygen_saturation_pct='58.0', temperature_c='12.0', conductivity_25_us_cm='70000')
        self.assertIn(SALINITY, caught.exception.message_dict)


class SeaWaterConductivityTests(SourcesCase):
    """R6-3: a sea unit with no salinity measured: the conductivity probe and a conductivity typed in the same row give
    the salinity (PSS-78: 53 087 µS/cm is 35.0 ‰)."""

    def setUp(self):
        super().setUp()
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        self.stock()
        self.limit(MG_L, critical_low='6', warning_low='7')
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    def test_the_write_door_takes_the_rows_conductivity(self):
        sample = services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(seconds=5),
                                 source='manual', values={PCT: D('90.0'), TEMPERATURE: D('12.0'), COND: D('53087')},
                                 require_basis=True)
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                         (D('35.0'), 'conductivity'))

    def test_a_probes_conductivity_gives_a_live_oxygen_its_salinity(self):
        self.on(self.mid1, self.value(PCT, 90.0), self.value(TEMPERATURE, 12.0, channel_no=2),
                self.value(COND, 53087.0, channel_no=3))
        reading = self.latest().get(PCT)
        self.assertEqual((reading.through.value, reading.through.bounds), (mg_l(90, 12, 35), None))
        self.assertIn(str(messages.salinity_from_conductivity(D('35.0'))), reading.through.note)

    def test_a_probes_conductivity_gives_a_live_ammonia_its_salinity(self):
        self.on(self.mid1, self.value('tan_mg_l', 0.5), self.value('ph', 8.0, channel_no=2),
                self.value(TEMPERATURE, 12.0, channel_no=3), self.value(COND, 53087.0, channel_no=4))
        nh3 = self.latest().get(NH3)
        self.assertEqual((nh3.bounds, nh3.inputs_until[SALINITY] is not None), (None, True))


class UncompensatedConductivityTests(SimpleTestCase):
    """R6-3: only the conductivity compensated to 25 °C is read by PSS-78; the uncompensated one (at the water's
    temperature) is a process quantity of the sensors, never a water value, so it never gives a salinity (its
    compensation depends on the meter's own coefficient)."""

    def test_only_the_compensated_conductivity_is_read(self):
        self.assertEqual(read.CONDUCTIVITY_25, COND)
        self.assertIn(COND, parameters.COLUMNS)
        self.assertNotIn('conductivity_us_cm', parameters.COLUMNS)


class OwnersSalinityRuleTests(WaterTestCase):
    """R6-4 (the owner, 2026-11-30): "sea cages have the salinity typed anyway, salt cannot be added to the sea; in
    normal flow-through systems or in RAS there is one salinity sensor, it is the system's salinity". The loop's 3.0 ‰
    (measured at RAS 1's loop point two hours ago), T-01 and T-02 with fish."""

    def setUp(self):
        super().setUp()
        self.stock(self.t1)
        self.stock(self.t2)
        self.sample(self.loop, hours=2, salinity_ppt='3.0')

    def as_(self, system_type, flow='', salted=()):
        System.objects.filter(pk=self.ras.pk).update(type=system_type, water_flow=flow)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_origin='')
        Tank.objects.filter(pk__in=[unit.pk for unit in salted]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)

    def loops_of(self, unit):
        point = point_of(Tank.objects.get(pk=unit.pk))
        return read.Context([point], self.now - read.WINDOW).water_loops(point)

    def test_whom_the_systems_salinity_serves(self):
        for system_type, flow, salted, t1, t2 in (
                (System.Type.FLOW_THROUGH, '', [self.t2], True, False),      # unsalted served, the bath never
                (System.Type.RAS, '', [], True, True),
                (System.Type.RAS, '', [self.t2], True, False),               # a mixed loop: not the bath
                (System.Type.HATCHERY, 'flow_through', [self.t2], True, False),
                (System.Type.HATCHERY, 'recirculating', [], True, True),
                (System.Type.HATCHERY, '', [], False, False),                # not stated: never
                (System.Type.CAGE, '', [], False, False),                    # separate water bodies: never
                (System.Type.POND, '', [], False, False),
                (System.Type.RACEWAY, '', [], False, False)):
            with self.subTest(type=system_type, flow=flow, salted=len(salted)):
                self.as_(system_type, flow, salted)
                self.assertEqual((self.loops_of(self.t1) == [self.loop], self.loops_of(self.t2) == [self.loop]),
                                 (t1, t2))

    def test_an_unsalted_flow_through_tank_takes_the_systems_salinity(self):
        self.as_(System.Type.FLOW_THROUGH)
        self.sample(self.t1, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')
        nh3 = self.unit_water(Tank.objects.get(pk=self.t1.pk)).get(NH3)
        self.assertIsNotNone(nh3.inputs_until[SALINITY])


class SystemProbeServesUnsaltedTests(SourcesCase):
    """R6-4 at the A9 system tier: a flow-through system's salinity probe (no loop point read) serves its unsalted tank,
    never its salted one; a cage line's never."""

    def setUp(self):
        super().setUp()
        self.ft = System.objects.create(name='FT 1', code='F1', site=self.bergen, production_department=self.hall,
                                        type=System.Type.FLOW_THROUGH)
        self.t3 = make_unit('T-03', self.hall, system=self.ft)
        self.t4 = make_unit('T-04', self.hall, system=self.ft)
        Tank.objects.filter(pk=self.t4.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.mid3, self.mid4 = point_of(self.t3), point_of(self.t4)
        key = (sources.SYSTEM, self.ft.pk)
        item = self.value(SALINITY, 0.3, channel_no=9)
        self.provider.now_values.setdefault(key, {}).setdefault(SALINITY, []).append(item)
        self.provider.history.setdefault(key, {}).setdefault(SALINITY, []).append(item)

    def test_flow_through(self):
        self.assertEqual(self.latest(self.mid3).get(SALINITY).value, D('0.3'))
        self.assertIsNone(self.latest(self.mid4).get(SALINITY))

    def test_a_cage_line(self):
        System.objects.filter(pk=self.ft.pk).update(type=System.Type.CAGE)
        self.assertIsNone(self.latest(self.mid3).get(SALINITY))


class CountedOnTheValuesDayTests(WaterTestCase):
    """R6-2: RAS 1 recirculating, T-01 a salt bath, T-02 unsalted with fish until today (all dead this morning), now
    fallow: for yesterday's value the loop was mixed (T-02 counted), so its salinity does not serve the bath; for
    today's it is all salted where it holds fish."""

    def setUp(self):
        super().setUp()
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.stock(self.t1)
        batch = stock_fish(self.user, self.t2, 1000, '50', 10, species=self.salmon)
        from ..stock import services as stock_services
        from ..stock.dates import local_today
        stock_services.record_mortality(self.user, unit=self.t2, batch=batch, day=local_today(self.t2), count=1000,
                                        cause='unknown')
        Tank.objects.filter(pk=self.t2.pk).update(status=Tank.Status.FALLOW)

    def test_the_rule_counts_on_the_day_it_is_asked(self):
        from ..stock.dates import local_today
        context = read.Context([self.mid1], self.now - read.WINDOW)
        today = local_today(self.t2)                          # the day T-02's fish died, on its site's clock
        self.assertEqual((context.salinity_serves(self.mid1, self.ras.pk, today - timedelta(days=1)),
                          context.salinity_serves(self.mid1, self.ras.pk, today)), (False, True))
        # the refusal of yesterday's value names the unit that kept the loop mixed then (review 7, N2)
        self.assertEqual(context._salinity_refused(self.mid1, today - timedelta(days=1)),
                         str(messages.salinity_not_assumed(7, ['T-01'], ['T-02'])))

    def test_the_value_of_yesterday_counts_the_units_of_yesterday(self):
        """Only through the read's own path (no new argument: red by its assertion on the code before; review 7, N5)."""
        self.sample(self.loop, hours=30, salinity_ppt='3.0')
        self.sample(self.t1, hours=26, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')      # yesterday's
        nh3 = self.unit_water(Tank.objects.get(pk=self.t1.pk)).get(NH3)
        self.assertIsNone(nh3.inputs_until[SALINITY])                  # the loop's 3.0 ‰ never the bath's of then


class EmptyTankAtTheLoopPointTests(WaterTestCase):
    """Review 6, N3 (R5-5 where the count is the only door): RAS 1 recirculating with its loop point's 3.0 ‰, T-01 and
    T-02 salted with fish, a new empty T-05 never flagged: the loop is all salted where it holds fish, so the loop's
    salinity serves the baths."""

    def test_an_empty_unflagged_tank_never_makes_a_salted_loop_mixed(self):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.stock(self.t1)
        self.stock(self.t2)
        make_unit('T-05', self.ras.production_department, system=self.ras)
        self.sample(self.loop, hours=2, salinity_ppt='3.0')
        self.sample(self.t1, hours=1, tan_mg_l='0.500', ph='7.00', temperature_c='12.0')
        nh3 = self.unit_water(Tank.objects.get(pk=self.t1.pk)).get(NH3)
        self.assertIsNotNone(nh3.inputs_until[SALINITY])


class StateTheWaterFlowTests(WaterTestCase):
    """N5: a hatchery with nothing stated, T-02 a salt bath: T-01's refusal says that stating the water flow would end
    it."""

    def test_the_refusal_names_the_water_flow(self):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.HATCHERY, water_flow='')
        Tank.objects.filter(pk=self.t2.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        context = read.Context([self.mid1], self.now - read.WINDOW)
        said = context._salinity_refused(self.mid1)
        self.assertEqual(said, str(messages.salinity_not_assumed(7, ['T-02'], (), ['R1'])))
        self.assertIn('state the water flow of R1', said)


class OwnConductivityOutranksTests(SourcesCase):
    """Review 7, R7-1: a unit marked fresh water given a salt bath nobody flagged (58 % at 12 °C, 17 000 µS/cm typed in
    the same row: 9.99 ‰ by PSS-78, 5.87 mg/L, critical): its own conductivity outranks a salinity its system or its
    loop serves and an older salinity of its own, at the write door, on the read and live alike."""

    def setUp(self):
        super().setUp()
        self.limit(MG_L, critical_low='6', warning_low='7')

    def record(self, point, **values):
        return services.record(self.user, point=point, measured_at=self.now - timedelta(seconds=5), source='manual',
                               values={code: D(value) for code, value in values.items()}, require_basis=True)

    def assert_bath(self, point):
        sample = self.record(point, oxygen_saturation_pct='58.0', temperature_c='12.0', conductivity_25_us_cm='17000')
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                         (D('10.0'), 'conductivity'))
        reading = self.latest(point).get(PCT)
        self.assertEqual((reading.through.value, reading.judged), (D('5.87'), Status.CRITICAL))

    def test_a_flow_through_intake_probe(self):
        """The owner's flow-through system with one salinity probe on its intake, reading 0.1 ‰ (R6-4 serves it)."""
        ft = System.objects.create(name='FT 1', code='F1', site=self.bergen, production_department=self.hall,
                                   type=System.Type.FLOW_THROUGH)
        t3 = make_unit('T-03', self.hall, system=ft)
        self.stock(t3)
        mid3 = point_of(t3)
        key = (sources.SYSTEM, ft.pk)
        for item in (self.value(SALINITY, 0.1, channel_no=9),):
            self.provider.now_values.setdefault(key, {}).setdefault(SALINITY, []).append(item)
            self.provider.history.setdefault(key, {}).setdefault(SALINITY, []).append(item)
        self.assertEqual(self.latest(mid3).get(SALINITY).value, D('0.1'))          # it serves T-03
        self.assert_bath(mid3)
        # and live: the tank's own probes, the same 5.87 critical
        self.on(mid3, self.value(PCT, 58.0, seconds=1, channel_no=3),
                self.value(TEMPERATURE, 12.0, seconds=1, channel_no=4), self.value(COND, 17000.0, seconds=1, channel_no=5))
        live = read.latest([mid3], now=self.now + timedelta(seconds=1))[mid3.pk].get(PCT)
        self.assertEqual((live.through.value, live.judged), (D('5.87'), Status.CRITICAL))

    def test_a_loop_points_salinity(self):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        self.stock(self.t1)
        self.stock(self.t2)
        self.sample(self.loop, hours=2, salinity_ppt='0.3')
        self.assert_bath(self.mid1)

    def test_an_older_own_salinity(self):
        """T-01's own 0.2 ‰ typed three days before the bath; one typed after the conductivity still wins."""
        self.stock(self.t1)
        self.sample(self.t1, hours=72, salinity_ppt='0.2')
        self.assert_bath(self.mid1)
        self.sample(self.t1, hours=0.0005, salinity_ppt='9.5')                # measured after it: the newer wins
        later = services.record(self.user, point=self.mid1, measured_at=self.now, source='manual',
                                values={PCT: D('58.0'), TEMPERATURE: D('12.0')}, require_basis=True)
        self.assertEqual(later.oxygen_basis_salinity_ppt, D('9.5'))


class UncompensatedProbeNoteTests(SourcesCase):
    """Review 7, R7-5 (b): a probe's conductivity "at 25 °C" beside a typed one at the same point, at 12 °C: about 0.74×
    it, as an in-situ value would be: a data-quality note, never a change of value."""

    def test_a_probe_that_looks_uncompensated_is_said(self):
        self.sample(hours=1, temperature_c='12.0', conductivity_25_us_cm='20000')
        self.on(self.mid1, self.value(COND, 14800.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        reading = self.latest().get(COND)
        self.assertEqual(reading.value, D('14800'))
        self.assertIn('check that the probe sends its value compensated to 25', reading.note)

    def test_a_compensated_probe_is_not_said(self):
        self.sample(hours=1, temperature_c='12.0', conductivity_25_us_cm='20000')
        self.on(self.mid1, self.value(COND, 19900.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        self.assertNotIn('compensated to 25', self.latest().get(COND).note)
