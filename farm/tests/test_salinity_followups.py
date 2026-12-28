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
from django.urls import reverse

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

    def test_a_bath_rows_conductivity_is_never_carried_forward(self):
        """Review 9, R9-1 (the owner, 2026-12-01: a short salt bath in a fresh unit is a treatment): the bath's row is
        worked out at the bath's salinity, and the next sample without a conductivity at fresh water's 0 again: 6.3
        mg/L at 12 °C is 58.5 %, critical by the fish's % limit."""
        self.limit(PCT, critical_low='60', warning_low='70')
        bath = self.record(7200, oxygen_saturation_pct='58.0', temperature_c='12.0', conductivity_25_us_cm='17000')
        self.assertEqual((bath.oxygen_basis_salinity_ppt, bath.oxygen_basis_salinity_source), (D('10.0'), 'conductivity'))
        after = self.record(5, oxygen_mg_l='6.30', temperature_c='12.0')
        self.assertEqual((after.oxygen_basis_salinity_ppt, after.oxygen_basis_salinity_source), (D(0), 'fresh_water'))
        reading = self.latest().get(MG_L)
        self.assertEqual((reading.through.value, reading.judged), (D('58.5'), Status.CRITICAL))
        self.assertEqual((mg_l(100, 12, 0) * D('0.585')).quantize(D('0.1')), D('6.3'))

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
        self.assertIn('beyond the range of PSS-78', reading.through.bounds_why)                     # review 7, N4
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

    def test_the_refusal_of_yesterdays_value_names_the_units_of_yesterday(self):
        """Review 7, N2, through the read's own path (red by its words on the code before; review 8, N1): yesterday's
        oxygen at the bath, no salinity: its reason names T-02, which held fish then."""
        self.limit(MG_L, critical_low='6', warning_low='7')
        self.sample(self.t1, hours=26, oxygen_saturation_pct='58.0', temperature_c='12.0')
        reading = self.unit_water(Tank.objects.get(pk=self.t1.pk)).get(PCT)
        self.assertIn('but not to T-02', reading.through.bounds_why)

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
    """Review 7, R7-5 (b): a probe's conductivity "at 25 °C" beside a typed one at the same point within an hour, at
    12 °C: about 0.74× it, as an in-situ value would be: a data-quality note, never a change of value."""

    def test_a_fall_of_the_waters_conductivity_is_not_said(self):
        """Review 8, R8-3: 17 000 µS/cm typed in the bath, the probe at 300 after it: no note (far from the factor)."""
        self.sample(hours=1, temperature_c='12.0', conductivity_25_us_cm='17000')
        self.on(self.mid1, self.value(COND, 300.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        self.assertNotIn('compensated to 25', self.latest().get(COND).note)

    def test_a_typed_in_situ_value_is_said(self):
        """Review 8, R8-3, the mirror: the typed value is the in-situ one (0.74× the probe's at 12 °C)."""
        self.sample(hours=1, temperature_c='12.0', conductivity_25_us_cm='14800')
        self.on(self.mid1, self.value(COND, 20000.0), self.value(TEMPERATURE, 12.0, channel_no=2))
        self.assertIn('check that the typed value is compensated to 25', self.latest().get(COND).note)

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


class SeaAndSaltedKeepTheirOrderTests(SourcesCase):
    """Review 8, R8-1: the unit's own conductivity outranks other salinities only in a unit taken as fresh water. In sea
    and salted water a conductivity proves nothing new: the measured salinities keep their order (own, middle, loop),
    the conductivity last."""

    def record(self, point, **values):
        return services.record(self.user, point=point, measured_at=self.now - timedelta(seconds=5), source='manual',
                               values={code: D(value) for code, value in values.items()}, require_basis=True)

    def test_a_post_smolt_loop_lowered_from_34_to_12(self):
        """Scenario A: one fully salted recirculating water, the loop's salinity typed at 12 ‰ two hours ago (lowered from
        34 during the week), a lab row at T-01 five days ago with 51 700 µS/cm (34 ‰) and no salinity: today's oxygen
        is stored with the loop's 12 ‰, and a TAN row's NH₃ is worked out at it too."""
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.stock(self.t1)
        self.stock(self.t2)
        self.sample(self.t1, hours=120, conductivity_25_us_cm='51700')
        loop = self.sample(self.loop, hours=2, salinity_ppt='12.0')
        sample = self.record(self.mid1, oxygen_mg_l='6.00', temperature_c='12.0')
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source), (D('12.0'), 'manual'))
        self.sample(self.t1, hours=1, tan_mg_l='1.000', ph='7.50', temperature_c='12.0')
        nh3 = self.latest().get(NH3)
        self.assertEqual(nh3.inputs_until[SALINITY], loop.measured_at + timedelta(hours=168))

    def test_an_uncompensated_handheld_in_a_34_permil_ras(self):
        """Scenario B: a sea RAS at 34 ‰ by the tank's own salinity probe, a row typed with 65 %, 8 °C and a handheld's
        in-situ 34 100 µS/cm (21.4 ‰ by PSS-78) as "at 25 °C": the probe's 34 ‰ is stored and used, never 21.4."""
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        self.stock(self.t1)
        self.limit(MG_L, critical_low='6.5', warning_low='7')
        self.on(self.mid1, self.value(SALINITY, 34.0, channel_no=7))
        sample = self.record(self.mid1, oxygen_saturation_pct='65.0', temperature_c='8.0', conductivity_25_us_cm='34100')
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source), (D('34.0'), 'sensor'))
        reading = self.latest().get(PCT)
        self.assertEqual(reading.through.value, mg_l(65, 8, 34))


class DisagreeingOwnMeasurementsTests(SourcesCase):
    """Review 8, R8-2: in the unflagged bath (a unit marked fresh water), the door stores what the read uses, and two
    of the unit's own measurements that contradict each other are said, on the oxygen and on the salinity, by the core's
    own check: a data-quality note, never a change of value."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(MG_L, critical_low='6', warning_low='7')

    def test_an_own_probe_beside_the_rows_conductivity(self):
        """The tank's own salinity probe at 0.1 ‰ (mis-set) beside its conductivity probe at 17 000 µS/cm, and 17 000
        typed in the row: the stored basis is the read's (the conductivity's 10.0 ‰), and the salinity shown says the
        disagreement of the two probes of the same moment."""
        self.on(self.mid1, self.value(SALINITY, 0.1, channel_no=7), self.value(COND, 17000.0, channel_no=8))
        sample = services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(seconds=5),
                                 source='manual', values={PCT: D('58.0'), TEMPERATURE: D('12.0'), COND: D('17000')},
                                 require_basis=True)
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                         (D('10.0'), 'conductivity'))
        water = self.latest()
        self.assertEqual(water.get(PCT).through.value, D('5.87'))
        self.assertIn(str(messages.SALINITY_CONDUCTIVITY_DISAGREE), water.get(SALINITY).note)

    def test_a_typed_0_beside_the_baths_conductivity(self):
        """A salinity of 0 typed in the same row as 17 000 µS/cm: the 0 is measured, so it is used, and the oxygen says
        the disagreement."""
        self.sample(hours=1, oxygen_saturation_pct='58.0', temperature_c='12.0', salinity_ppt='0.0',
                    conductivity_25_us_cm='17000')
        reading = self.latest().get(PCT)
        self.assertEqual(reading.through.value, D('6.25'))
        self.assertIn(str(messages.SALINITY_CONDUCTIVITY_DISAGREE), reading.through.note)


class ChartAndCalculatorTakeTheRuleTests(SourcesCase):
    """Review 8, R8-4: in the unflagged bath the unit's chart and its calculator take the salinity the read's rule
    takes, from the conductivity probe's value now, never fresh water's 0 assumed (review 9: the rule is the moment's)."""

    def test_the_chart_and_the_calculator(self):
        from ..water import calculation
        self.sample(self.t1, hours=1, temperature_c='12.0', ph='7.20', alkalinity_mg_l='90')
        self.on(self.mid1, self.value(COND, 17000.0, channel_no=8))
        chart = calculation.chart_of(Tank.objects.get(pk=self.t1.pk), now=self.now)
        self.assertIsInstance(chart, calculation.UnitChart)
        salinity = next(item for item in chart.inputs if item.field == SALINITY)
        self.assertEqual((salinity.value, salinity.assumed, chart.assumed), (D('10.0'), False, ()))
        self.assertIn('from the conductivity', salinity.said)
        offer = calculation.offers(Tank.objects.get(pk=self.t1.pk), now=self.now)[SALINITY]
        self.assertEqual(offer.value, D('10.0'))

    def test_they_are_worked_out_as_the_water_the_reading_was(self):
        """The audit's WAT-4 (26.12.2026): such a unit's NH₃ is worked out as salt-added water (R7-2), its chart and its
        calculator were not (up to 17 % less NH₃): each now draws the water the unit marked salt added draws."""
        from ..water import calculation
        self.sample(self.t1, hours=1, temperature_c='12.0', ph='7.20', alkalinity_mg_l='90')
        self.on(self.mid1, self.value(COND, 17000.0, channel_no=8))
        analysis = calculation.chart_of(Tank.objects.get(pk=self.t1.pk), now=self.now).calculation.analysis
        self.assertEqual(analysis.equilibria.water_origin, 'salt_added')
        said = chemistry.water_equilibria(12.0, 10.0, 90.0, conductivity_25_us_cm=17000.0, water_origin='salt_added')
        self.assertAlmostEqual(analysis.dic, said.dic(90 / chemistry.MG_CACO3_PER_MEQ, 7.2), places=9)
        form = self.client.get(reverse('farm:water_calculator'), {'point': f'tank:{self.t1.pk}'},
                               follow=True).context['form']            # (the values go into the address)
        self.assertEqual((form.data['water_origin'], D(form.data['salinity_ppt'])), ('salt_added', D('10.0')))


class DisagreementToleranceTests(SimpleTestCase):
    """Review 9, R9-4: a salinity and the PSS-78 salinity of the conductivity measured with it disagree beyond
    max(1 ‰, 10 % of the salinity): real gaps are said, trivial ones are not."""

    def test_real_gaps_and_trivial_ones(self):
        for salinity, conductivity, said in ((D('34'), D('34100'), True), (D('3'), D('50000'), True),
                                             (D('0.1'), D('330'), False), (D('0.1'), D('1500'), False),
                                             (D('35'), D('53087'), False), (D('12'), D('20000'), False),
                                             (D('0'), D('17000'), True), (D('1.9'), D('3790'), False)):
            with self.subTest(salinity=salinity, conductivity=conductivity):
                self.assertEqual(read.salinity_disagrees(salinity, conductivity), said)


class SharedLoopReadingTests(SourcesCase):
    """Review 9, R9-2: the disagreement note is the place's own: a fully salted RAS whose loop salinity (12 ‰, typed)
    serves T-01 and T-02; T-01's own conductivity probe at 1 000 µS/cm (0.49 ‰, a mS/µS slip): only T-01 says so,
    never T-02 or the loop point, read in the same call."""

    def test_only_the_unit_whose_conductivity_disagrees_says_so(self):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.stock(self.t1)
        self.stock(self.t2)
        self.sample(self.loop, hours=2, salinity_ppt='12.0')
        self.on(self.mid1, self.value(COND, 1000.0, channel_no=8))
        said = str(messages.SALINITY_CONDUCTIVITY_DISAGREE)
        for order in ([self.mid1, self.mid2, self.loop], [self.mid2, self.loop, self.mid1]):
            with self.subTest(order=[point.name for point in order]):
                water = read.latest(order, now=self.now)
                self.assertIn(said, water[self.mid1.pk].get(SALINITY).note)
                self.assertNotIn(said, water[self.mid2.pk].get(SALINITY).note)
                self.assertNotIn(said, water[self.loop.pk].get(SALINITY).note)


class LiveOxygenTakesTheProbesSalinityTests(SourcesCase):
    """Review 9, R9-5: a sea tank whose salinity only its probe gives (34 ‰), its mg/L probe at 6.0 and 12 °C, the fish's
    limit in % (critical below 60, warning below 70): the mg/L judged through the % rows is worked out at the probe's
    34 ‰ (68.9 %, a warning), as the % worked out beside it is, never within bounds ("cannot be evaluated")."""

    def test_the_through_conversion_takes_the_probe(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_type=Tank.WaterType.SALTWATER,
                                                  water_origin=Tank.WaterOrigin.SEAWATER)
        self.stock(self.t1)
        self.limit(PCT, critical_low='60', warning_low='70')
        self.on(self.mid1, self.value(MG_L, 6.0), self.value(TEMPERATURE, 12.0, channel_no=2),
                self.value(SALINITY, 34.0, channel_no=3))
        reading = self.latest().get(MG_L)
        self.assertEqual((reading.through.value, reading.through.bounds, reading.judged),
                         ((D('600') / D(chemistry.oxygen_solubility(12.0, 34.0, 1.0))).quantize(D('0.1')), None,
                          Status.WARNING))


class LiveAfterTheBathTests(SourcesCase):
    """Review 10, R10-1: a trout tank marked fresh water, no conductivity probe, the temperature typed; Monday's salt bath
    typed in a row of its own (17 000 µS/cm, 10.0 ‰) three days ago. Thursday's live oxygen is worked out at fresh
    water's 0: the bath is never carried to a live value either."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.sample(hours=72, conductivity_25_us_cm='17000')
        self.sample(hours=0.5, temperature_c='12.0')

    def test_a_mg_l_probe_judged_by_a_percent_limit(self):
        """6.3 mg/L at 12 °C is 58.5 % at 0 ‰: critical below 60 (62.3 % at the bath's 10 ‰), no bath note."""
        self.limit(PCT, critical_low='60', warning_low='70')
        self.on(self.mid1, self.value(MG_L, 6.3))
        reading = self.latest().get(MG_L)
        self.assertEqual((reading.through.value, reading.judged), (D('58.5'), Status.CRITICAL))
        self.assertNotIn(str(messages.CONDUCTIVITY_SAYS_SALT), reading.through.note)

    def test_a_percent_probe_judged_by_mg_l_limits(self):
        """58 % at 12 °C is 6.25 mg/L at 0 ‰: a warning below 7, never the false critical of 5.87 at 10 ‰."""
        self.limit(MG_L, critical_low='6', warning_low='7')
        self.on(self.mid1, self.value(PCT, 58.0))
        reading = self.latest().get(PCT)
        self.assertEqual((reading.through.value, reading.judged), (D('6.25'), Status.WARNING))

    def test_its_own_salinity_probe_is_taken(self):
        self.limit(PCT, critical_low='60', warning_low='70')
        self.on(self.mid1, self.value(MG_L, 6.3), self.value(SALINITY, 0.1, channel_no=3))
        reading = self.latest().get(MG_L)
        self.assertIn('0.1 ‰', reading.through.note)


class OneOrderWithinAMomentTests(SourcesCase):
    """Review 10, R10-3, R10-4: a unit marked fresh water with its own salinity probe at 0.1 ‰ (mis-set) and its own
    conductivity probe at 17 000 µS/cm (10.0 ‰): within that moment the conductivity's proof outranks the probe salinity
    on every path: the live % worked out from the live mg/L, and the mg/L's own conversion, both at 10.0 ‰."""

    def test_the_live_percent_and_the_conversion_agree(self):
        self.stock()
        self.limit(PCT, critical_low='60', warning_low='70')
        self.on(self.mid1, self.value(MG_L, 6.0), self.value(TEMPERATURE, 12.0, channel_no=2),
                self.value(SALINITY, 0.1, channel_no=3), self.value(COND, 17000.0, channel_no=4))
        water = self.latest()
        at_ten = (D('600') / D(chemistry.oxygen_solubility(12.0, 10.0, 1.0))).quantize(D('0.1'))
        self.assertEqual((water.get(PCT).value, water.get(MG_L).through.value), (at_ten, at_ten))


class ChartAndTrailNeverCarryTests(WaterTestCase):
    """Review 10, N2 (R9-1's red test for the chart): a conductivity of 17 000 µS/cm typed the day before, no probe: the
    unit's chart takes fresh water's 0 assumed, never the bath's 10.0 ‰."""

    def test_the_chart_takes_fresh_waters_0(self):
        from ..water import calculation
        self.sample(self.t1, hours=26, conductivity_25_us_cm='17000')
        self.sample(self.t1, hours=1, temperature_c='12.0', ph='7.20', alkalinity_mg_l='90')
        chart = calculation.chart_of(Tank.objects.get(pk=self.t1.pk), now=self.now)
        salinity = next(item for item in chart.inputs if item.field == SALINITY)
        self.assertEqual((salinity.value, salinity.assumed), (D(0), True))


class DoorTakesTheMomentsProbeTests(SourcesCase):
    """Review 11, R11-8 (the R10-3 door change, directly): a unit marked fresh water, its conductivity probe at 17 000
    µS/cm a minute ago, a conductivity of 300 typed in another row half a minute ago: the door stores the probe's salinity
    (10.0 ‰, the moment's probe, as the read takes it), never fresh water's 0 behind the newer typed value."""

    def test_a_newer_typed_conductivity_never_hides_the_probe_at_the_door(self):
        self.stock()
        self.on(self.mid1, self.value(COND, 17000.0, seconds=60))
        self.sample(hours=0.01, conductivity_25_us_cm='300')
        sample = services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(seconds=5),
                                 source='manual', values={PCT: D('58.0'), TEMPERATURE: D('12.0')}, require_basis=True)
        self.assertEqual((sample.oxygen_basis_salinity_ppt, sample.oxygen_basis_salinity_source),
                         (D('10.0'), 'conductivity'))
