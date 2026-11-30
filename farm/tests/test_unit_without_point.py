"""A unit with no sampling point of its own, in a system without a loop point, is read at its system's probes, observed
at the unit itself (farm/water/read.py `latest`, `units`; `_places_of_tiers`). Every value worked out there asks the
place's salinity and its owner's middle point (`Context.salinity_found`, `Context.ionic_inputs_for`): the other oxygen
unit from a probe's mg/L and temperature, the NH₃ of a system's TAN analyser, a system's pH probe on another scale than
NBS put on the NBS scale (review 14 of derived-fresh, R14-1). The place's owner is `read.place_owner`, the one door of
every reader: a point's unit, system or piece of equipment; a unit read without a point, itself (it has no middle point:
that is why it is read without one).

Each case binds the same probes to T-01's own middle point too (fresh water, like T-03): the same water gives the same
value, or the same refusal, wherever its probes are bound. The water page and the alarm engine read it as well; a pass
whose water step raised fails `ran_clean`. Real sensor channels (the sensors app's provider)."""
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.urls import reverse

from alarms import engine
from alarms.models import Alarm
from alarms.tests import ran_clean
from sensors import bindings
from sensors.models import ChannelState
from sensors.tests import make_channel, make_connection, make_device, make_format

from ..models import SamplingPoint, System, Tank, WaterLimit
from ..water import messages, read, services as water_services
from ..water.evaluate import Status
from .helpers import may_record
from .test_stock import make_unit
from .test_water import WaterTestCase

OXYGEN, OXYGEN_PCT, TEMPERATURE = 'oxygen_mg_l', 'oxygen_saturation_pct', 'temperature_c'
TAN, PH, NH3, NH4 = 'tan_mg_l', 'ph', 'nh3_n_mg_l', 'nh4_n_mg_l'
FROM_SYSTEM = 'the unit has no sampling point of its own.'


class UnitWithoutPointCase(WaterTestCase):
    """T-03, with fish and no sampling point, in RAS 2, which has no loop point: its water is RAS 2's probes, observed at
    T-03 itself. T-01, with fish, its own middle point, in RAS 1: the same probes bound to that point."""

    def setUp(self):
        super().setUp()
        self.ras2 = System.objects.create(name='RAS 2', code='R2', site=self.bergen, production_department=self.hall)
        self.t3 = make_unit('T-03', self.hall, system=self.ras2)
        self.assertFalse(SamplingPoint.all_objects.filter(unit=self.t3).exists())
        self.assertFalse(SamplingPoint.all_objects.filter(system=self.ras2).exists())     # no loop point
        self.stock(self.t1)
        self.stock(self.t3)
        self.limit(OXYGEN, critical_low='6', warning_low='7')
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.limit(PH, critical_low='6.20', warning_low='6.50', warning_high='8.50')
        may_record(self.user, 'add_binding')
        self.device = make_device(make_connection(), make_format(), self.bergen, code='PROBES')
        self.channels = {}

    def probes(self, values, **ph_fields):
        """The probes of `values` ({quantity: value}) bound to RAS 2 and, apart, to T-01's middle point; `ph_fields` the
        pH channels' own fields (its scale)."""
        for prefix, target in (('S', {'system': self.ras2}), ('P', {'point': self.mid1})):
            for quantity, value in values.items():
                channel = make_channel(self.device, quantity, code=f'{prefix}-{quantity.upper()}',
                                       **(ph_fields if quantity == PH else {}))
                bindings.move(self.user, channel, **target, at=self.now - timedelta(days=5))
                self.channels[channel] = value

    def live(self, seconds=0):
        """Every probe sends, 30 s before `now` plus `seconds`."""
        at = self.now + timedelta(seconds=seconds - 30)
        for channel, value in self.channels.items():
            ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults=dict(
                last_value=value, last_value_ts=at, last_good_at=at, last_seen_at=at))
            with connection.cursor() as cursor:
                cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)',
                               [channel.channel_no, at, value])

    def water(self):
        """(T-01's water, T-03's water), read as every page and the alarms read a unit's (`unit_water`)."""
        found = read.unit_water([self.t1, self.t3], self.now)
        self.assertIsNone(found[self.t3.pk].point)
        return found[self.t1.pk], found[self.t3.pk]

    def typed_at_t01(self, **values):
        """A typed sample at T-01's middle point, an hour ago."""
        return water_services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(hours=1),
                                     source='manual', values={code: Decimal(value) for code, value in values.items()})

    def assert_same(self, own, bare, *codes):
        for code in codes:
            with self.subTest(code=code):
                self.assertIsNotNone(own.get(code).value)
                self.assertEqual(bare.get(code).value, own.get(code).value)
                self.assertIn(FROM_SYSTEM, bare.get(code).note)

    def assert_read_everywhere(self):
        """The water page lists T-03 and a pass of the alarm engine evaluates every unit's water."""
        response = self.client.get(reverse('farm:water'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.t3.pk, {row['owner'].pk for row in response.context['rows']})
        for seconds in (0, 31):
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=seconds)))


class SystemProbesOfAUnitWithoutAPointTests(UnitWithoutPointCase):
    """Fresh water: what needs a salinity is worked out with fresh water's 0, as at T-01's point."""

    def test_oxygen_and_temperature_with_no_salinity_probe(self):
        """The other oxygen unit is worked out from the system's mg/L and temperature with fresh water's salinity, as at
        T-01's point; a low oxygen is T-03's critical alarm."""
        self.probes({OXYGEN: 5.0, TEMPERATURE: 12.0})
        self.live()
        own, bare = self.water()
        self.assert_same(own, bare, OXYGEN, TEMPERATURE, OXYGEN_PCT)
        self.assertEqual(bare.get(OXYGEN).judged, 'critical')
        self.assert_read_everywhere()
        self.assertTrue(Alarm.objects.filter(clearance__isnull=True, severity='critical', parameter=OXYGEN,
                                             summary__startswith='T-03').exists())

    def test_a_systems_tan_analyser_with_its_ph_and_temperature(self):
        """The system's TAN, pH (NBS) and temperature: the NH₃ and NH₄ are worked out with fresh water's salinity and no
        ionic inputs (none measured), as at T-01's point."""
        self.probes({TAN: 0.5, PH: 7.0, TEMPERATURE: 12.0})
        self.live()
        own, bare = self.water()
        self.assert_same(own, bare, TAN, PH, TEMPERATURE, NH3, NH4)
        self.assertTrue(bare.get(NH3).sample.live)
        self.assert_read_everywhere()

    def test_a_systems_ph_probe_on_another_scale(self):
        """A total-scale pH from the system with its temperature, in fresh water: refused as at T-01's point (that scale
        is taken for sea water only), never a crash and never shown unconverted."""
        self.probes({PH: 7.6, TEMPERATURE: 12.0}, ph_scale='total')
        self.live()
        own, bare = self.water()
        self.assert_same(own, bare, TEMPERATURE)
        self.assertIsNone(own.get(PH).value)
        self.assertTrue(own.get(PH).refused)
        self.assertEqual((bare.get(PH).value, bare.get(PH).refused), (None, own.get(PH).refused))
        self.assert_read_everywhere()


class SystemProbesOfASeaUnitWithoutAPointTests(UnitWithoutPointCase):
    """Review 1 of water-tank-owner, F4 and F3: T-01 and T-03 in sea water, in brackish water or in fresh water with salt
    added (owner decision of 2026-11-29), no salinity probe anywhere and no salinity sample: no salinity is assumed (only
    fresh water's 0 with nothing added is, `read.assumed_salinity`), so what needs one is worked out within bounds at
    T-03 exactly as at T-01's own point: no other oxygen unit with a figure, the NH₃ judged at every salinity from 0 to
    the top (review 3 of water-owner-keys, R3-2: OK here at every one of them), a total-scale pH refused for its
    salinity. Never invented, never a crash; the water page and the alarms read it."""

    def salt(self, water_type, origin=Tank.WaterOrigin.SEAWATER):
        Tank.objects.filter(pk__in=[self.t1.pk, self.t3.pk]).update(water_type=water_type, water_origin=origin)

    def assert_nothing_needing_a_salinity(self, water_type, origin=Tank.WaterOrigin.SEAWATER):
        self.salt(water_type, origin)
        self.probes({OXYGEN: 9.0, TEMPERATURE: 12.0, TAN: 0.5, PH: 7.0})
        self.live()
        own, bare = self.water()
        self.assert_same(own, bare, OXYGEN, TEMPERATURE, TAN, PH)
        for water in (own, bare):
            self.assertIsNone(getattr(water.get(OXYGEN_PCT), 'value', None))
            nh3 = water.get(NH3)
            self.assertEqual((nh3.judged, nh3.refused, nh3.inputs_until['salinity_ppt']), (Status.OK, '', None))
            self.assertIsNotNone(nh3.value)
        self.assertEqual(own.get(NH3).bounds, bare.get(NH3).bounds)
        self.assert_read_everywhere()

    def assert_ph_refused_for_its_salinity(self, water_type, origin=Tank.WaterOrigin.SEAWATER):
        self.salt(water_type, origin)
        self.probes({PH: 7.6, TEMPERATURE: 12.0}, ph_scale='total')
        self.live()
        own, bare = self.water()
        refused = str(messages.ph_sensor_refused('salinity', 'total'))
        self.assertEqual([(water.get(PH).value, water.get(PH).refused) for water in (own, bare)],
                         [(None, refused)] * 2)
        self.assert_read_everywhere()

    def test_sea_water_nothing_needing_a_salinity(self):
        self.assert_nothing_needing_a_salinity(Tank.WaterType.SALTWATER)

    def test_brackish_water_nothing_needing_a_salinity(self):
        self.assert_nothing_needing_a_salinity(Tank.WaterType.BRACKISH)

    def test_sea_water_a_total_scale_ph_is_refused_for_its_salinity(self):
        self.assert_ph_refused_for_its_salinity(Tank.WaterType.SALTWATER)

    def test_brackish_water_a_total_scale_ph_is_refused_for_its_salinity(self):
        self.assert_ph_refused_for_its_salinity(Tank.WaterType.BRACKISH)

    def test_fresh_water_with_salt_added_nothing_needing_a_salinity(self):
        self.assert_nothing_needing_a_salinity(Tank.WaterType.FRESHWATER, Tank.WaterOrigin.SALT_ADDED)

    def test_fresh_water_with_salt_added_a_total_scale_ph_is_refused_for_its_salinity(self):
        self.assert_ph_refused_for_its_salinity(Tank.WaterType.FRESHWATER, Tank.WaterOrigin.SALT_ADDED)


class OxygenLimitInTheOtherUnitTests(UnitWithoutPointCase):
    """The fish's oxygen limit is set in mg/L only (the fixture), the probes measure the saturation in %. Where the % can
    be put in mg/L it is judged there (`Context.judge`, through `_in_other_unit`); where it can be only within bounds (no
    salinity in sea water, no temperature fresh at its time) it is judged on them (review 2 of water-owner-keys, R2-2):
    past a limit at every bound it is that limit's status, and only across a limit it cannot be evaluated, saying why,
    the alarm system's "cannot be evaluated" warning on the unit, one per quantity (R2-4); never "no limit", which is
    silent. Removing the mg/L row ends that warning as "the water limit was removed" (R2-8). At T-01's own point and at
    T-03 read at its system alike."""

    def sea(self):
        Tank.objects.filter(pk__in=[self.t1.pk, self.t3.pk]).update(water_type=Tank.WaterType.SALTWATER,
                                                                     water_origin=Tank.WaterOrigin.SEAWATER)

    def judged(self):
        return [(water.get(OXYGEN_PCT).judged, water.get(OXYGEN_PCT).refusal) for water in self.water()]

    def warned(self):
        """{unit code: the parameters of its open "cannot be evaluated" warnings about the oxygen}."""
        found = {}
        for alarm in Alarm.objects.filter(clearance__isnull=True, source='system', severity='warning',
                                          parameter__in=[OXYGEN, OXYGEN_PCT]):
            found.setdefault(alarm.summary.split(':')[0], []).append(alarm.parameter)
        return found

    def test_put_in_mg_l_it_is_judged_there(self):
        self.probes({OXYGEN_PCT: 40.0, TEMPERATURE: 12.0})          # about 4.3 mg/L, below the critical 6
        self.live()
        self.assertEqual(self.judged(), [(Status.CRITICAL, '')] * 2)
        self.assert_read_everywhere()
        self.assertEqual(self.warned(), {})

    def test_in_sea_water_without_a_salinity_40_percent_is_critical_at_every_salinity(self):
        self.sea()
        self.probes({OXYGEN_PCT: 40.0, TEMPERATURE: 12.0})
        self.live()
        self.assertEqual(self.judged(), [(Status.CRITICAL, '')] * 2)        # before: "no limit", silent
        self.assert_read_everywhere()
        self.assertEqual(self.warned(), {})
        self.assertEqual(sorted(alarm.summary[:4] for alarm in Alarm.objects.filter(
            clearance__isnull=True, source='water_limit', severity='critical')), ['T-01', 'T-03'])

    def test_in_sea_water_without_a_salinity_across_a_limit_it_cannot_be_evaluated(self):
        self.sea()
        self.probes({OXYGEN_PCT: 75.0, TEMPERATURE: 12.0})
        self.live()
        found = self.judged()
        self.assertEqual([status for status, _why in found], [Status.UNEVALUATED] * 2)   # before: "no limit", silent
        why = str(messages.limit_in_other_unit(OXYGEN, messages.salinity_not_assumed(7)))
        self.assertEqual(found, [(Status.UNEVALUATED, why)] * 2)
        self.assert_read_everywhere()
        self.assertEqual(self.warned(), {'T-01': [OXYGEN_PCT], 'T-03': [OXYGEN_PCT]})

    def test_without_a_temperature_at_its_time_across_a_limit_it_cannot_be_evaluated(self):
        self.probes({OXYGEN_PCT: 90.0})
        self.live()
        found = self.judged()
        self.assertEqual([status for status, _why in found], [Status.UNEVALUATED] * 2)   # before: "no limit", silent
        why = str(messages.limit_in_other_unit(OXYGEN, messages.NO_TEMPERATURE_AT_ITS_TIME))
        self.assertEqual(found, [(Status.UNEVALUATED, why)] * 2)
        self.assert_read_everywhere()
        self.assertEqual(self.warned(), {'T-01': [OXYGEN_PCT], 'T-03': [OXYGEN_PCT]})

    def test_one_cause_is_one_warning_of_the_quantity(self):
        """R2-4: a sample's % and the mg/L worked out from it within bounds both cannot be evaluated for the one cause:
        one warning of the dissolved oxygen for T-01, never one per unit of it."""
        self.sea()
        self.typed_at_t01(oxygen_saturation_pct='75.0', temperature_c='12.0')
        water = read.unit_water([self.t1], self.now)[self.t1.pk]
        # (the figure-less mg/L worked out from it carries no verdict of its own: review 3, R3-1)
        self.assertEqual([water.get(code).judged for code in (OXYGEN, OXYGEN_PCT)],
                         [Status.NOT_MEASURED, Status.UNEVALUATED])
        for seconds in (0, 31):
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=seconds)))
        self.assertEqual(len(self.warned().get('T-01', [])), 1)

    def test_a_live_percent_past_its_mg_l_row_with_a_percent_row_beside_it_is_critical(self):
        """Review 3, R3-1 (b), live probes: rows in both units (mg/L critical below 6, % warning above 120), salt added
        to T-01 and T-03, no salinity: 40 % at 12 °C is OK by its own row and critical by the mg/L row at every
        salinity: the measured % is critical, its critical alarm raised and its card critical, at T-01's own point and
        at T-03 read at its system alike (before: the mg/L row was never judged, silent)."""
        from django.contrib.auth import get_user_model

        from monitoring import read as monitoring_read
        from monitoring.cards import builtin
        from monitoring.cards.resolve import Choice
        self.limit(OXYGEN_PCT, warning_high='120')
        Tank.objects.filter(pk__in=[self.t1.pk, self.t3.pk]).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.probes({OXYGEN_PCT: 40.0, TEMPERATURE: 12.0})
        self.live()
        self.assertEqual(self.judged(), [(Status.CRITICAL, '')] * 2)
        self.assert_read_everywhere()
        self.assertEqual(sorted(alarm.summary[:4] for alarm in Alarm.objects.filter(
            clearance__isnull=True, source='water_limit', severity='critical')), ['T-01', 'T-03'])
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        units = list(Tank.objects.filter(pk__in=[self.t1.pk, self.t3.pk]).order_by('code'))
        for card in monitoring_read.cards(units, boss, Choice(view=builtin.SMALL), now=self.now):
            self.assertEqual(card.state.key, 'critical', card.state.reasons)

    def test_removing_the_mg_l_row_ends_the_warning_as_a_removed_limit(self):
        """R2-8: the refusal exists only while the other unit's row does; once it is removed the warning ends "the water
        limit was removed", never "restored"."""
        self.sea()
        self.probes({OXYGEN_PCT: 75.0, TEMPERATURE: 12.0})
        self.live()
        self.assert_read_everywhere()
        warnings = list(Alarm.objects.filter(clearance__isnull=True, source='system', parameter=OXYGEN_PCT))
        self.assertEqual(len(warnings), 2)
        WaterLimit.objects.filter(parameter=OXYGEN).delete()
        self.live(62)
        ran_clean(self, engine.run_once(self.now + timedelta(seconds=62)))
        for warning in warnings:
            warning.refresh_from_db()
            self.assertEqual(warning.clearance.cause, 'limit_removed')
