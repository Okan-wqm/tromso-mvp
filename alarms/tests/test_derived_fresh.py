"""The alarm engine judges a worked-out value's freshness as every reader does (farm/water/read.py `Reading.fresh`,
`freshness.derived_until`: never fresher than its oldest input): an NH₃ whose temperature has run out is stale, and a
stale value never ends an alarm, exactly as the stale temperature it was worked out from does not. T-01 stocked, NH₃-N
limits 0.0125 (warning) and 0.025 (critical), a temperature limit 11 °C (critical above) beside it as the measured
control (a critical opens the warning level beside it). Raised 40 h ago by a full sample (NH₃-N 0.8924, 12 °C); then a full sample inside both limits."""
from core.testing import rewriting
from datetime import timedelta
from unittest import mock

from farm.tests.test_water import WaterTestCase
from farm.models import Tank
from farm.water import read as read_water

from .. import engine
from ..models import Alarm
from . import ran_clean

BAD = {'ph': '9.00', 'temperature_c': '12.0', 'salinity_ppt': '0.0', 'alkalinity_mg_l': '80', 'tan_mg_l': '5.000'}
GOOD = {**BAD, 'ph': '7.00', 'tan_mg_l': '0.500', 'temperature_c': '10.0'}
NH3, TEMPERATURE = 'nh3_n_mg_l', 'temperature_c'
OPEN = 'open'


class DerivedStaleAlarmTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.limit(TEMPERATURE, critical_high='11.0')
        self.sample(self.t1, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.assertEqual(self.outcome(TEMPERATURE), {'critical': OPEN, 'warning': OPEN})

    def passes(self, *minutes):
        for each in minutes:
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))

    def outcome(self, parameter):
        found = {}
        for alarm in Alarm.objects.filter(source='water_limit', parameter=parameter):
            self.assertNotIn(alarm.severity, found, f'{parameter} {alarm.severity} opened twice')
            found[alarm.severity] = alarm.clearance.cause if hasattr(alarm, 'clearance') else OPEN
        return found

    def test_a_good_value_worked_out_from_an_expired_input_ends_nothing(self):
        """The good sample 30 h old when the passes run: its TAN (168 h), its pH (72 h) and the NH₃ row (168 h) are
        fresh, its temperature (24 h) is not. The NH₃ is stale and holds both levels, as the temperature holds its own."""
        self.sample(self.t1, hours=30, **GOOD)
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(TEMPERATURE), {'critical': OPEN, 'warning': OPEN})
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual(reading.status, 'stale')
        self.assertFalse(reading.fresh(self.now))

    def test_the_same_good_value_fresh_ends_them(self):
        """The control: the good sample 10 h old, every input fresh: both end, as the temperature's does."""
        self.sample(self.t1, hours=10, **GOOD)
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(TEMPERATURE), {'critical': 'returned', 'warning': 'returned'})
        self.assertEqual(self.outcome(NH3), {'critical': 'returned', 'warning': 'returned'})


class OwnPointEvidenceTests(WaterTestCase):
    """The review of 2026-11-26, F1 (the coordinator's rule): a worked-out alarm raised at one of the unit's own points
    ends only on new evidence from THAT point, a fresh value there back inside the limits; a newer OK value at another
    own point is not that evidence, and a late lab critical at a point still raises beside one. T-01 stocked, its middle
    point and an outlet (both its own water, A9.1), NH₃-N limits 0.0125 and 0.025."""

    def setUp(self):
        super().setUp()
        from farm.models import SamplingPoint
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.outlet = SamplingPoint.objects.create(unit=self.t1, name='Outlet', kind='outlet')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def test_a_newer_ok_middle_does_not_end_the_outlets_critical(self):
        """The outlet critical 40 h ago (its temperature, so its NH₃, stale since 16 h ago; its TAN still fresh), the
        middle OK 2 h ago: both levels stay open, and the page says which point to measure. The outlet measured again,
        fresh and OK, ends them."""
        self.sample(self.outlet, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.sample(self.t1, hours=2, **GOOD)
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.point, reading.judged, reading.worse.point), (self.mid1, 'critical', self.outlet))
        self.assertIn('Last value at Outlet 0.8924 critical on ', reading.note)
        self.assertIn('no recent data: measure there', reading.note)
        # ONE sentence for the hold (review 7, M4): the unit has a fresh value of its own, so it is not "last own value …
        # measure this unit"; that is said only where the system's value stands in (LastOwnTests).
        self.assertIsNone(reading.last_own)
        self.assertNotIn('last own value', reading.note)
        self.assertEqual(reading.note.count('measure there'), 1)
        self.sample(self.outlet, hours=1, **GOOD)
        self.passes(601, 602, 660, 720, 1200)
        self.assertEqual(self.outcome(NH3), {'critical': 'returned', 'warning': 'returned'})

    def test_a_late_lab_critical_at_the_outlet_raises_beside_a_newer_ok_middle(self):
        """The middle OK 2 h ago; the lab's outlet result, taken 30 h ago, keyed in now: critical, already stale. It
        raises both levels at once."""
        self.sample(self.t1, hours=2, **GOOD)
        self.sample(self.outlet, hours=30, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})

    def test_a_newer_sample_at_the_outlet_that_cannot_be_worked_out_ends_nothing(self):
        """The outlet critical 40 h ago; then a TAN at the outlet without a pH or a temperature (3 h ago): its NH₃ cannot
        be worked out, which says nothing of the water being better. The middle OK 2 h ago. Both levels stay open, and
        the place says the outlet's newer sample lacks the inputs."""
        self.sample(self.outlet, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.sample(self.outlet, hours=3, tan_mg_l='0.500')
        self.sample(self.t1, hours=2, **GOOD)
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.judged, reading.worse.point, str(reading.worse.value)), ('critical', self.outlet,
                                                                                           '0.8924'))
        self.assertIn('Last value at Outlet 0.8924 critical on ', reading.note)
        self.assertIn('at Outlet gives no value (Needs the pH and the temperature of the same sample): measure there '
                      'again', reading.note)

    def test_a_late_lab_critical_raises_after_a_tan_only_outlet_sample_beside_a_newer_ok_middle(self):
        """Review 3, H1, case 1: the middle OK 2 h ago, the outlet's quick TAN without a pH 1 h ago (the place's newest
        TAN, so the one shown), the lab's outlet result of 30 h ago keyed in now, critical: it raises, and the place says
        the outlet's newer sample lacks its inputs."""
        self.sample(self.t1, hours=2, **GOOD)
        self.sample(self.outlet, hours=1, tan_mg_l='0.500')
        self.sample(self.outlet, hours=30, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.point, reading.judged, reading.worse.point), (self.mid1, 'critical', self.outlet))
        self.assertIn('Last value at Outlet 0.8924 critical on ', reading.note)
        self.assertIn('at Outlet gives no value', reading.note)

    def test_an_open_critical_stays_said_after_a_tan_only_sample_at_its_point(self):
        """Review 3, H1, case 2: the outlet critical and raised; the middle OK; then a TAN without a pH at the outlet,
        the place's newest: the level stays open AND the page says it, never "not measured"."""
        self.sample(self.outlet, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.sample(self.t1, hours=3, **GOOD)
        self.sample(self.outlet, hours=1, tan_mg_l='0.500')
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.point, reading.judged, reading.worse.point), (self.mid1, 'critical', self.outlet))
        self.assertIn('Last value at Outlet 0.8924 critical on ', reading.note)
        self.assertIn('at Outlet gives no value', reading.note)

    def test_more_samples_without_a_temperature_than_any_count_never_drop_the_hold(self):
        """Review 3, M3: the outlet critical; then 25 samples at the outlet with a TAN and a pH but no temperature (no
        probe anywhere), the middle OK newest: the outlet's critical still holds, looked back at through the whole
        window, never a count."""
        self.sample(self.outlet, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        for hour in range(30, 5, -1):
            self.sample(self.outlet, hours=hour, tan_mg_l='0.500', ph='7.00')
        self.sample(self.t1, hours=2, **GOOD)
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})


class SinglePointEvidenceTests(WaterTestCase):
    """Review 3, H1, the unit with one point: T-01's middle alone, critical and raised, then a TAN without a pH there."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def test_a_tan_only_sample_does_not_hide_the_middles_critical(self):
        self.sample(self.t1, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.sample(self.t1, hours=1, tan_mg_l='0.500')
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((str(reading.value), reading.judged, reading.status), ('0.8924', 'critical', 'stale'))
        self.assertIn('at Middle gives no value', reading.note)

    def tie(self, lab_first):
        """One bottle at T-01's middle 30 h ago: the lab's full result (critical) and the field kit's TAN alone, at the
        same minute, keyed in either order."""
        from farm.water import services as water_services
        from decimal import Decimal
        at = self.ago(hours=30)
        lab = {code: Decimal(value) for code, value in BAD.items()}
        kit = {'tan_mg_l': Decimal('0.500')}
        for source, values in (('lab', lab), ('manual', kit)) if lab_first else (('manual', kit), ('lab', lab)):
            water_services.record(self.user, point=self.mid1, measured_at=at, source=source, values=values)

    def test_a_same_minute_tie_lab_first_raises_and_is_shown(self):
        """Review 4, H1: the lab's critical and the kit's TAN alone at the same minute, the lab keyed first: the critical
        is the point's newest worked-out value, it raises, and the page shows it."""
        self.tie(lab_first=True)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((str(reading.value), reading.judged), ('0.8924', 'critical'))
        self.assertIn('at Middle gives no value', reading.note)

    def test_a_same_minute_tie_kit_first_raises_and_is_shown(self):
        """The kit keyed first: the same verdict as the other order (the judge reads one minute's values alike), the kit's
        TAN alone said beside the lab's critical."""
        self.tie(lab_first=False)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((str(reading.value), reading.judged), ('0.8924', 'critical'))
        self.assertIn('at Middle gives no value', reading.note)


class SystemTierTests(WaterTestCase):
    """Review 4, H2: a unit whose water is sampled at its system's loop only (RAS), the same rule at the system tier:
    the loop's newest worked-out value is its candidate; a newer quick TAN without a pH there never takes the slot."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def test_a_late_lab_critical_at_the_loop_raises_behind_a_quick_tan(self):
        """The loop's quick TAN 1 h ago, then the lab's loop result of 10 h ago keyed in, critical: it raises for T-01,
        and T-01's NH₃ shows it with the quick TAN's note."""
        self.sample(self.loop, hours=1, tan_mg_l='0.500')
        self.sample(self.loop, hours=10, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((str(reading.value), reading.judged, reading.point), ('0.8924', 'critical', self.loop))
        self.assertIn(f'at {self.loop.name} gives no value', reading.note)

    def test_an_open_critical_at_the_loop_stays_open_and_shown_after_a_quick_tan(self):
        self.sample(self.loop, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.sample(self.loop, hours=1, tan_mg_l='0.500')
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        reading = self.unit_water().get(NH3)
        self.assertEqual((str(reading.value), reading.judged), ('0.8924', 'critical'))
        self.assertIn(f'at {self.loop.name} gives no value', reading.note)


class Round6Tests(WaterTestCase):
    """Review 5 (the coordinator's round 6): T-01's middle alone, NH₃-N limits 0.0125 and 0.025."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def full_tie(self, lab_first, hours=3):
        """One bottle 3 h ago: the lab's full result (critical) and the field kit's full result (OK), at the same minute,
        keyed in either order."""
        from decimal import Decimal

        from farm.water import services as water_services
        at = self.ago(hours=hours)
        lab = {code: Decimal(value) for code, value in BAD.items()}
        kit = {code: Decimal(value) for code, value in GOOD.items()}
        for source, values in (('lab', lab), ('manual', kit)) if lab_first else (('manual', kit), ('lab', lab)):
            water_services.record(self.user, point=self.mid1, measured_at=at, source=source, values=values)

    def test_a_same_minute_critical_and_ok_raise_and_show_critical_lab_first(self):
        """H1 (1): the kit's OK keyed after the lab's critical never displaces it: raised, and the page says critical."""
        self.full_tie(lab_first=True)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.assertEqual(self.unit_water().get(NH3).judged, 'critical')

    def test_a_same_minute_critical_and_ok_raise_and_show_critical_kit_first(self):
        self.full_tie(lab_first=False)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.assertEqual(self.unit_water().get(NH3).judged, 'critical')

    def test_a_tie_never_clears(self):
        """A pass between the two entries raised it; the same-minute OK keyed after is no evidence: it stays open."""
        from decimal import Decimal

        from farm.water import services as water_services
        at = self.ago(hours=3)
        water_services.record(self.user, point=self.mid1, measured_at=at, source='lab',
                              values={code: Decimal(value) for code, value in BAD.items()})
        self.passes(-170, -169, -110)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        water_services.record(self.user, point=self.mid1, measured_at=at, source='manual',
                              values={code: Decimal(value) for code, value in GOOD.items()})
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})

    def test_a_late_result_before_newer_evidence_is_said_and_logged_not_alarmed(self):
        """The owner's decision: the middle's OK 2 h ago is the evidence; the lab's critical measured 10 h ago is keyed in
        now. No alarm; the point says it, and the activity log keeps it."""
        from core.models import AuditLog
        self.sample(self.t1, hours=2, **GOOD)
        self.sample(self.t1, hours=10, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {})
        reading = self.unit_water().get(NH3)
        self.assertEqual(reading.judged, 'ok')
        self.assertIn('Late result: critical 0.8924 at Middle on ', reading.note)
        self.assertIn(', superseded by ', reading.note)
        logged = ' '.join(str(entry.changes) for entry in AuditLog.objects.filter(entity_type='water sample'))
        self.assertIn('Late result', logged)

    def test_an_own_tan_newer_than_the_loops_value_is_attention_never_ok(self):
        """L5: T-01's own TAN alone 1 h ago, the loop's full OK 3 h ago: T-01's NH₃ is the loop's value, never plain OK:
        it needs attention (its own sample lacks the pH or the temperature)."""
        self.sample(self.loop, hours=3, **GOOD)
        self.sample(self.t1, hours=1, tan_mg_l='0.500')
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.point, reading.judged), (self.loop, 'unevaluated'))
        self.assertIn('at Middle gives no value', reading.note)


class Round7Tests(WaterTestCase):
    """Review 6 (the coordinator's round 7). T-01 stocked, its middle and an outlet, NH₃-N limits 0.0125 and 0.025."""
    WARNING_WATER = {'ph': '8.00', 'temperature_c': '12.0', 'salinity_ppt': '0.0', 'tan_mg_l': '0.700'}

    def setUp(self):
        super().setUp()
        from farm.models import SamplingPoint
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.outlet = SamplingPoint.objects.create(unit=self.t1, name='Outlet', kind='outlet')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def test_a_stale_held_warning_never_clears_a_critical(self):
        """M2: the outlet critical 40 h ago, raised; the outlet's warning measured 30 h ago keyed in now (stale on entry:
        its temperature's 24 h are over); the middle OK 1 h ago. The warning is held (stale, worse than the OK), so it
        decides, and it is stale by its own freshness: the critical stays open."""
        self.sample(self.outlet, hours=40, **BAD)
        self.passes(-2380, -2379, -2320)
        self.sample(self.outlet, hours=30, source='lab', **self.WARNING_WATER)
        self.sample(self.t1, hours=1, **GOOD)
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.judged, reading.worse.point), ('warning', self.outlet))
        self.passes(0, 1, 60, 120, 600)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})

    def test_a_late_loop_critical_older_than_the_value_shown_is_said(self):
        """M7, the older way: T-01's own OK 2 h ago is shown; the loop's lab critical measured 30 h ago keyed in now is
        older than it: no alarm, and the unit says it as an older value of its loop (it may have been entered on time: it
        is not called late)."""
        self.sample(self.t1, hours=2, **GOOD)
        self.sample(self.loop, hours=30, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {})
        reading = self.unit_water().get(NH3)
        self.assertEqual(reading.judged, 'ok')
        self.assertIn(f'Older value at {self.loop.name}: critical 0.8924 on ', reading.note)
        self.assertNotIn('Late result', reading.note)


class Round7SeaTests(WaterTestCase):
    """M7, the newer way: a sea RAS; the loop's critical is newer than T-01's own OK shown but stale already (its salinity,
    looked up from a loop sample 177 h old, ended 9 h ago): it is held, and raises."""

    def setUp(self):
        super().setUp()
        from farm.models import Tank
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(water_type='saltwater', water_origin='seawater')
        self.t1.refresh_from_db()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    passes = DerivedStaleAlarmTests.passes
    outcome = DerivedStaleAlarmTests.outcome

    def test_a_stale_loop_critical_newer_than_the_value_shown_is_held(self):
        sea = {'salinity_ppt': '30.0'}
        self.sample(self.t1, hours=20, **{**GOOD, **sea})
        self.sample(self.loop, hours=177, **sea)
        self.sample(self.loop, hours=10, source='lab', **{key: value for key, value in BAD.items()
                                                           if key != 'salinity_ppt'})
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.point, reading.judged, reading.worse.point), (self.mid1, 'critical', self.loop))
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})


class LiveEvidenceTests(WaterTestCase):
    """M6: a TAN analyser on T-01's middle (with its pH and temperature probes): its live NH₃ is evidence at the point, so
    a lab critical there 2 days old is superseded, not held."""

    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')

    def test_a_fresh_live_ok_supersedes_an_old_lab_critical_at_its_point(self):
        from django.db import connection
        from django.utils import timezone

        from farm.tests.helpers import may_record
        from sensors import bindings
        from sensors.models import ChannelState
        from sensors.tests import make_channel, make_connection, make_device, make_format
        self.sample(self.t1, hours=48, source='lab', **BAD)
        may_record(self.user, 'add_binding')
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        now = timezone.now()
        for quantity, value in (('tan_mg_l', 0.5), ('ph', 7.0), ('temperature_c', 12.0)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, point=self.mid1, at=now - timedelta(hours=2))
            at = now - timedelta(seconds=30)
            ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults=dict(
                last_value=value, last_value_ts=at, last_good_at=at, last_seen_at=at))
            with connection.cursor() as cursor:
                cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)',
                               [channel.channel_no, at, value])
        reading = self.unit_water().get(NH3)
        self.assertTrue(reading.sample.live)
        self.assertEqual((reading.judged, reading.worse), ('ok', None))


class AnalyserAtOwnPointTests(WaterTestCase):
    """Review 8: a TAN analyser with its pH and temperature probes bound to T-01's own middle point. N1: a lab critical
    measured before its fresh OK is a late result (said on the page and in the log, never an alarm), whatever the
    order. N7: its fresh OK at the unit's own point is the unit's own evidence (sources.own): it ends a level."""

    def setUp(self):
        super().setUp()
        from farm.tests.helpers import may_record
        from sensors import bindings
        from sensors.tests import make_channel, make_connection, make_device, make_format
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        may_record(self.user, 'add_binding')
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        self.channels = {}
        for quantity, value in (('tan_mg_l', 0.5), ('ph', 7.0), ('temperature_c', 12.0)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, point=self.mid1, at=self.now - timedelta(days=5))
            self.channels[channel] = value

    def passes(self, *minutes):
        for each in minutes:
            self.live(each)
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))

    outcome = DerivedStaleAlarmTests.outcome

    def logged(self, sample):
        from core.models import AuditLog
        return AuditLog.objects.get(entity_type='water sample', action='create',
                                    entity_id=str(sample.pk)).changes.get('Late result')

    def test_a_lab_critical_behind_the_fresh_analyser_is_said_on_the_page_and_in_the_log(self):
        self.live()
        lab = self.sample(self.t1, hours=24, source='lab', **BAD)
        reading = self.unit_water().get(NH3)
        self.assertTrue(reading.sample.live)
        self.assertEqual((reading.judged, reading.worse), ('ok', None))
        self.assertIn('Late result: critical 0.8924 at Middle on ', reading.note)
        self.assertIn(', superseded by ', reading.note)
        self.assertTrue(self.logged(lab)[1].startswith('Late result: critical 0.8924 at Middle on '), self.logged(lab))
        self.passes(1, 2, 60)
        self.assertEqual(self.outcome(NH3), {})                        # a note, never an alarm

    def test_without_the_analyser_the_lab_critical_stands(self):
        lab = self.sample(self.t1, hours=2, source='lab', **BAD)
        reading = self.unit_water().get(NH3)
        self.assertEqual((reading.judged, reading.point), ('critical', self.mid1))
        self.assertNotIn('Late result', reading.note)
        self.assertIsNone(self.logged(lab))

    def test_a_kit_sample_after_the_lab_one_keeps_both_on_the_page(self):
        """The point's verdict holds its samples and its live value together (`_verdicts` takes the live values out of
        the leftovers: review 8, the `live.get` mutant): the lab's late critical is said beside the analyser."""
        self.sample(self.t1, hours=2, **GOOD)
        self.sample(self.t1, hours=24, source='lab', **BAD)
        self.live()
        note = self.unit_water().get(NH3).note
        self.assertIn('Late result: critical 0.8924 at Middle on ', note)

    def test_the_analysers_fresh_ok_ends_a_level_the_units_own_sample_raised(self):
        """The unit's own lab critical raises; a day later it is no longer fresh and the analyser bound to the unit's
        own point reads OK: that is the unit's own evidence (sources.own), and the level ends."""
        self.sample(self.t1, hours=2, source='lab', **BAD)
        for each in (0, 1, 60):
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.passes(1800, 1801, 1860, 1920, 2400)
        self.assertEqual(self.outcome(NH3), {'critical': 'returned', 'warning': 'returned'})

    def test_a_result_entered_on_time_and_overtaken_by_the_analyser_is_an_earlier_result(self):
        """Review 9, P3 (decided): the lab's critical of yesterday was entered five minutes after it was measured, before
        the analyser sent anything; now the analyser reads OK. It was never late: "Earlier result … superseded by", and
        its log entry says nothing (it was on time)."""
        from farm.models import WaterMeasurement
        lab = self.sample(self.t1, hours=24, source='lab', **BAD)
        with rewriting(WaterMeasurement):
            WaterMeasurement.objects.filter(pk=lab.pk).update(created_at=lab.measured_at + timedelta(minutes=5))
        self.live()
        note = self.unit_water().get(NH3).note
        self.assertIn('Earlier result: critical 0.8924 at Middle on ', note)
        self.assertIn(', superseded by ', note)
        self.assertNotIn('Late result', note)
        self.assertIsNone(self.logged(lab))

    def test_a_result_entered_after_the_analysers_newer_reading_is_a_late_result(self):
        """The other entry: the analyser already read when the lab's result of yesterday was keyed in: "Late result",
        on the page and in the log alike."""
        self.live()
        lab = self.sample(self.t1, hours=24, source='lab', **BAD)
        note = self.unit_water().get(NH3).note
        self.assertIn('Late result: critical 0.8924 at Middle on ', note)
        self.assertNotIn('Earlier result', note)
        self.assertTrue(self.logged(lab)[1].startswith('Late result: critical 0.8924 at Middle on '), self.logged(lab))

    def test_an_unreadable_analyser_history_is_said_never_taken_for_on_time(self):
        """Review 10, F2: the analyser's history cannot be read: the superseded critical says so, never "Earlier"."""
        from farm.water import read as water_read, sources as water_sources
        self.live()
        self.sample(self.t1, hours=24, source='lab', **BAD)

        def failing(targets, code, moments):
            return [water_sources.Answer({}, True) for _moment in moments]

        with mock.patch.object(water_read.sources, 'values_at', side_effect=failing):
            note = self.unit_water().get(NH3).note
        self.assertIn('Superseded result: critical 0.8924 at Middle on ', note)
        self.assertIn('whether it was entered late could not be checked', note)
        self.assertNotIn('Earlier result', note)

    def test_one_providers_proof_is_never_hidden_by_anothers_failure(self):
        """Review 11, N4: the history answer says a provider failed, but a reading in it proves the result late: late."""
        from dataclasses import replace

        from farm.water import read as water_read
        real = water_read.sources.values_at
        self.live()
        self.sample(self.t1, hours=24, source='lab', **BAD)

        def partly_failed(targets, code, moments):
            return [replace(answer, failed=True) for answer in real(targets, code, moments)]

        with mock.patch.object(water_read.sources, 'values_at', side_effect=partly_failed):
            note = self.unit_water().get(NH3).note
        self.assertIn('Late result: critical 0.8924 at Middle on ', note)
        self.assertNotIn('could not be checked', note)

    def test_the_history_is_asked_only_where_the_words_need_it(self):
        """Review 10, F2: an OK result behind the analyser, and a critical still counted, never ask it."""
        from farm.water import read as water_read
        self.live()
        self.sample(self.t1, hours=24, source='lab', **GOOD)
        self.sample(self.t1, hours=1, source='lab', **BAD)
        with mock.patch.object(water_read.sources, 'values_at', wraps=water_read.sources.values_at) as asked:
            self.unit_water().get(NH3)
        asked.assert_not_called()

    def test_a_refused_critical_on_its_basis_behind_the_analyser_is_counted_and_said(self):
        """Review 9, P6: a critical the core refused on its basis, an hour old, behind the analyser's OK: the read counts
        it (the unit is critical) and the judge says it, still counted."""
        self.live()
        self.sample(self.t1, hours=1, source='lab', **BAD, conductivity_25_us_cm='40000')
        # The point's newest conductivity is what the analyser's NH₃ is worked out with (Context.ionic_inputs_for): a
        # kit's ordinary one after the lab's, so only the lab's sample is refused, never the analyser's value.
        self.sample(self.t1, hours=0.5, conductivity_25_us_cm='500')
        reading = self.unit_water().get(NH3)
        self.assertEqual(reading.judged, 'critical')
        self.assertIn('still counted until', reading.note)

    def test_review_3_n1_a_fresh_lab_critical_is_never_hidden_by_the_analysers_newer_ok(self):
        """REVIEW 3, N1 (farm/tests/test_water_review3.py DerivedWorstFreshTests): a fresh manual NH₃ critical counts
        beside a newer sensor OK at the same point. Behind the analyser bound to T-01's middle, the lab's critical of an
        hour ago keeps the unit critical, in the page and in the alarms. A change that lets the judge's late rule hide
        it fails here by name (82143de0 did, taken back in e71b72e5)."""
        self.live()
        self.sample(self.t1, hours=1, source='lab', **BAD)
        reading = self.unit_water().get(NH3)
        self.assertTrue(reading.sample.live)
        self.assertEqual(reading.judged, 'critical')
        self.passes(1, 2, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})

    def test_a_fresh_lab_critical_behind_the_analyser_is_said_as_still_counted_never_superseded(self):
        """The coordinator's decision on review 8: while it counts it is "still counted", on the page and in its log
        entry; never "superseded"."""
        self.live()
        lab = self.sample(self.t1, hours=1, source='lab', **BAD)
        note = self.unit_water().get(NH3).note
        self.assertIn(': critical 0.8924 at Middle, still counted until ', note)
        self.assertIn('; the analyser reads ', note)
        self.assertNotIn('superseded', note)
        self.assertTrue(self.logged(lab)[1].startswith('Result of '), self.logged(lab))
        self.assertIn('still counted until', self.logged(lab)[1])

    def test_a_lab_critical_no_longer_fresh_behind_the_analyser_is_said_as_superseded(self):
        """The other state: a day old, it no longer counts, so it is "Late result … superseded by" the analyser."""
        self.live()
        self.sample(self.t1, hours=24, source='lab', **BAD)
        note = self.unit_water().get(NH3).note
        self.assertIn('Late result: critical 0.8924 at Middle on ', note)
        self.assertNotIn('still counted', note)


class AnalyserWithLoopProbesTests(WaterTestCase):
    """Review 9, P6: the TAN analyser on T-01's middle, its pH and temperature probes on the system's loop point. The page
    works the analyser's NH₃ with the loop's pH and temperature (A9: own tier, else the system's); the entry works it
    the same way, so the log and the page say the same of a lab result keyed in behind it."""

    def setUp(self):
        super().setUp()
        from farm.tests.helpers import may_record
        from sensors import bindings
        from sensors.tests import make_channel, make_connection, make_device, make_format
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        may_record(self.user, 'add_binding')
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        self.channels = {}
        for quantity, value, point in (('tan_mg_l', 0.5, self.mid1), ('ph', 7.0, self.loop),
                                       ('temperature_c', 12.0, self.loop)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, point=point, at=self.now - timedelta(days=5))
            self.channels[channel] = value

    logged = AnalyserAtOwnPointTests.logged

    def test_the_log_and_the_page_say_the_same(self):
        self.live()
        lab = self.sample(self.t1, hours=24, source='lab', **BAD)
        reading = self.unit_water().get(NH3)
        self.assertTrue(reading.sample.live)
        self.assertIn('Late result: critical 0.8924 at Middle on ', reading.note)
        self.assertTrue(self.logged(lab)[1].startswith('Late result: critical 0.8924 at Middle on '), self.logged(lab))


class AnalyserAtTheOutletTests(WaterTestCase):
    """Review 10, F1: the TAN analyser on T-01's outlet, its pH and temperature probes on the loop. The unit's page works
    the analyser's NH₃ inside the unit's place (its own tier's newest TAN, the loop's pH and temperature) and files it at
    the outlet; the entry does the same for a sample at the outlet, so the log says what the page says."""

    def setUp(self):
        super().setUp()
        from farm.models import SamplingPoint
        from farm.tests.helpers import may_record
        from sensors import bindings
        from sensors.tests import make_channel, make_connection, make_device, make_format
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.outlet = SamplingPoint.objects.create(unit=self.t1, name='Outlet', kind='outlet')
        may_record(self.user, 'add_binding')
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        self.channels = {}
        for quantity, value, point in (('tan_mg_l', 0.5, self.outlet), ('ph', 7.0, self.loop),
                                       ('temperature_c', 12.0, self.loop)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, point=point, at=self.now - timedelta(days=5))
            self.channels[channel] = value

    logged = AnalyserAtOwnPointTests.logged

    def test_the_log_and_the_unit_page_say_the_same_of_an_outlet_sample(self):
        self.live()
        lab = self.sample(self.outlet, hours=24, source='lab', **BAD)
        note = self.unit_water().get(NH3).note
        self.assertIn('Late result: critical 0.8924 at Outlet on ', note)
        self.assertTrue(self.logged(lab)[1].startswith('Late result: critical 0.8924 at Outlet on '), self.logged(lab))


class AnalyserElsewhereInThePlaceTests(WaterTestCase):
    """Review 11, N1: the entry works an analyser's NH₃ out inside the unit's place, so its Context holds every point
    of that place (read.reading_places, as the pages build theirs). An analyser at the middle and a full lab sample at
    the outlet, and an analyser on the loop and a sample at the middle: the entry and the history pages read them
    without fault, and say nothing false ("could not be checked" is never written of a sample that was checked)."""

    def setUp(self):
        super().setUp()
        from farm.models import SamplingPoint
        from farm.tests.helpers import may_record
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.outlet = SamplingPoint.objects.create(unit=self.t1, name='Outlet', kind='outlet')
        may_record(self.user, 'add_binding')

    def bind(self, point):
        from sensors import bindings
        from sensors.tests import make_channel, make_connection, make_device, make_format
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        self.channels = {}
        for quantity, value in (('tan_mg_l', 0.5), ('ph', 7.0), ('temperature_c', 12.0)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, point=point, at=self.now - timedelta(days=5))
            self.channels[channel] = value

    logged = AnalyserAtOwnPointTests.logged

    def history(self, query):
        from django.urls import reverse
        page = self.client.get(reverse('farm:water'), {**query, 'view': 'history'})
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def test_an_analyser_at_the_middle_and_a_lab_sample_at_the_outlet(self):
        self.bind(self.mid1)
        self.live()
        lab = self.sample(self.outlet, hours=24, source='lab', **BAD)
        self.assertIsNone(self.logged(lab))                  # nothing newer at the outlet: nothing to say, nothing false
        self.assertNotIn('could not be checked', self.history({'point': self.outlet.pk}))
        self.assertNotIn('could not be checked', self.history({'unit': self.t1.pk}))

    def test_an_analyser_on_the_loop_and_a_lab_sample_at_the_middle(self):
        self.bind(self.loop)
        self.live()
        lab = self.sample(self.t1, hours=24, source='lab', **BAD)
        self.assertIsNone(self.logged(lab))
        self.assertNotIn('could not be checked', self.history({'unit': self.t1.pk}))
        self.assertNotIn('could not be checked', self.history({'point': self.mid1.pk}))


class OutletPageTests(WaterTestCase):
    """Review 11, N5 (decided): the outlet's own page reads its live worked-out NH₃ inside its unit's standing place,
    the same rule as the unit's page, the log and the history."""

    def setUp(self):
        super().setUp()
        from farm.models import SamplingPoint
        from farm.tests.helpers import may_record
        self.stock()
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        self.outlet = SamplingPoint.objects.create(unit=self.t1, name='Outlet', kind='outlet')
        may_record(self.user, 'add_binding')
        from sensors.tests import make_connection, make_device, make_format
        self.device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSERS')
        self.channels = {}

    def bind(self, quantity, value, point, code, **fields):
        from sensors import bindings
        from sensors.tests import make_channel
        channel = make_channel(self.device, quantity, code=f'{code}-{quantity.upper()}', **fields)
        bindings.move(self.user, channel, point=point, at=self.now - timedelta(days=5))
        self.channels[channel] = value

    def outlet_nh3(self):
        return read_water.latest([self.outlet])[self.outlet.pk].get(NH3)

    logged = AnalyserAtOwnPointTests.logged

    def test_the_page_and_the_log_work_the_analyser_out_with_one_temperature(self):
        """Review 13, R13-1: sea water, the outlet's TAN analyser, a total-scale pH probe on the middle, no temperature
        probe, the middle's fresh sample temperature. The pH is put on the NBS scale with the sample's temperature (no
        probe's is fresh: Context.sensor_ph) wherever the analyser is worked out, the page and the log (one source of a
        read's samples, `newest_manuals`), so both say the same of it: worked out without a temperature of its own
        (a live NH₃ takes a probe's, `Context.temperature_of`), never "the pH could not be converted" on one of them.
        (A live NH₃ with a value always has a fresh probe temperature, which the conversion then takes before any
        sample's: what the samples change is this value-less case, the reason and the state, review 13.)"""
        Tank.objects.filter(pk=self.t1.pk).update(water_type='saltwater', water_origin='seawater')
        self.t1.refresh_from_db()
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.6, self.mid1, 'P1', ph_scale='total')
        self.sample(self.mid1, hours=0.5, temperature_c='12.0', salinity_ppt='30.0')
        self.live()
        lab = self.sample(self.outlet, hours=24, source='lab', **{**BAD, 'salinity_ppt': '30.0'})
        worked = []
        real = read_water._standing_worked

        def seen(*args):
            found = real(*args)
            worked.append(found.get(self.outlet.pk, {}).get(NH3))
            return found

        with mock.patch.object(read_water, '_standing_worked', side_effect=seen):
            page = self.outlet_nh3()
            read_water.late_results_of([lab])
        self.assertEqual(len(worked), 2)
        self.assertTrue(all(each is not None for each in worked), worked)
        self.assertEqual([(each.note, bool(each.refused)) for each in worked],
                         [(worked[0].note, False)] * 2)
        # (The outlet shows its lab sample's NH₃, the newest it has with a value: the analyser's has none.)
        self.assertFalse(page.sample.live)

    def test_a_systems_own_probe_is_named_as_the_systems(self):
        """Review 13, R13-2: a system without a loop point, its pH and temperature probes on the system: the outlet's
        worked-out value names the system they belong to, never the middle point they are observed at."""
        from farm.models import SamplingPoint, System
        from farm.tests.helpers import point_of
        from farm.tests.test_stock import make_unit
        from sensors import bindings
        from sensors.tests import make_channel
        ras2 = System.objects.create(name='RAS 2', code='R2', site=self.bergen, production_department=self.hall)
        t3 = make_unit('T-03', self.hall, system=ras2)
        point_of(t3)
        self.stock(t3)
        outlet = SamplingPoint.objects.create(unit=t3, name='Outlet', kind='outlet')
        self.bind('tan_mg_l', 0.5, outlet, 'A3')
        for quantity, value in (('ph', 7.0), ('temperature_c', 12.0)):
            channel = make_channel(self.device, quantity, code=f'S2-{quantity.upper()}')
            bindings.move(self.user, channel, system=ras2, at=self.now - timedelta(days=5))
            self.channels[channel] = value
        self.live()
        nh3 = read_water.latest([outlet])[outlet.pk].get(NH3)
        self.assertIsNotNone(nh3.value)
        self.assertIn('Worked out with the pH and temperature of its system, RAS 2.', nh3.note)
        self.assertNotIn('of Middle', nh3.note)

    def test_the_outlets_analyser_with_its_ph_on_the_middle(self):
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        nh3 = self.outlet_nh3()
        self.assertTrue(nh3.sample.live)
        self.assertIsNotNone(nh3.value)
        self.sample(self.outlet, hours=24, source='lab', **BAD)
        said = 'Late result: critical 0.8924 at Outlet on '
        self.assertIn(said, self.outlet_nh3().note)
        self.assertIn(said, self.unit_water().get(NH3).note)

    def test_its_value_says_whose_ph_and_temperature_it_used(self):
        """Review 12, R12-3: a value worked out in the unit's place with the middle's pH and temperature says so."""
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        self.assertIn('Worked out with the pH and temperature of T-01 › Middle.', self.outlet_nh3().note)

    def test_two_points_of_one_name_are_said_apart(self):
        """Review 14, R14-3: the pH from T-01's "Middle", the temperature from its loop point, also named "Middle": two
        points, said as two, each with its owner (never "the pH and temperature of Middle")."""
        from farm.models import SamplingPoint
        SamplingPoint.objects.filter(pk=self.loop.pk).update(name='Middle')
        self.loop.refresh_from_db()
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.loop, 'T1')
        self.live()
        nh3 = self.outlet_nh3()
        self.assertIsNotNone(nh3.value)
        self.assertIn('Worked out with the pH of T-01 › Middle. Worked out with the temperature of R1 › Middle.',
                      nh3.note)
        self.assertNotIn('pH and temperature', nh3.note)

    def same_words_as_the_unit(self):
        """The outlet's TAN is the unit's only one and gets no value: the outlet says the unit's own words for it, never
        that the unit works out a TAN elsewhere (review 12, R12-1)."""
        outlet, unit = self.outlet_nh3(), self.unit_water().get(NH3)
        self.assertIsNone(outlet.value)
        self.assertNotIn('Not worked out here', outlet.note)
        self.assertIn(outlet.note, unit.note)
        self.assertEqual((outlet.status, bool(outlet.refused)), (unit.status, bool(unit.refused)))
        return outlet

    def test_the_outlets_analyser_without_a_ph(self):
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        self.same_words_as_the_unit()

    def test_the_outlets_analyser_with_a_ph_the_nbs_conversion_refuses(self):
        """A total-scale pH probe on a fresh-water unit is not put on the NBS scale: the NH₃ cannot be evaluated, on the
        outlet's page as on the unit's (it showed so before this round; never "not measured")."""
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1', ph_scale='total')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        outlet = self.same_words_as_the_unit()
        self.assertTrue(outlet.refused)
        self.assertEqual(outlet.status, 'unevaluated')

    def test_the_outlets_analyser_the_core_refuses_without_a_basis(self):
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        # past the Davies range, with a salinity of 0 measured (without one the conductivity proves salt: review 6, R6-1)
        self.sample(self.outlet, hours=0.5, conductivity_25_us_cm='40000', salinity_ppt='0')
        self.live()
        with mock.patch.object(read_water.Context, 'nh3_basis_share', return_value=None):
            outlet = self.same_words_as_the_unit()
        self.assertTrue(outlet.refused)
        self.assertEqual(outlet.status, 'unevaluated')

    def test_the_units_sensors_failing_are_said_on_the_value_never_as_the_outlets(self):
        """Review 12, R12-4: the outlet's own sensors are read; only the unit's (asked apart) fail: the outlet's
        `sensors_failed` stays False and its worked-out value says the unit's sensors could not be read."""
        from farm.water import sources as water_sources
        self.bind('tan_mg_l', 0.5, self.outlet, 'A1')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        real = read_water.sources.latest
        middle = (water_sources.POINT, self.mid1.pk)

        def unit_failing(targets, now):
            targets = list(targets)
            return water_sources.Answer({}, True) if middle in targets else real(targets, now)

        with mock.patch.object(read_water.sources, 'latest', side_effect=unit_failing):
            water = read_water.latest([self.outlet])[self.outlet.pk]
        self.assertFalse(water.sensors_failed)
        self.assertIn('Not known here: the unit’s sensors that work this value out could not be read.',
                      water.get(NH3).note)

    def test_the_unit_works_out_its_newest_tan_elsewhere(self):
        """Two analysers: the unit's place works out its tier's newest TAN, the middle's; the outlet's page says so."""
        self.bind('tan_mg_l', 0.5, self.mid1, 'A1')
        self.bind('tan_mg_l', 0.4, self.outlet, 'A2')
        self.bind('ph', 7.0, self.mid1, 'P1')
        self.bind('temperature_c', 12.0, self.mid1, 'T1')
        self.live()
        nh3 = self.outlet_nh3()
        self.assertIsNone(nh3.value)
        self.assertIn('Not worked out here: the unit works out its newest TAN at another point', nh3.note)


class SystemSensorTests(WaterTestCase):
    """Review 7, H1: a RAS with NO loop point, a TAN analyser with its pH and temperature probes bound to the SYSTEM; T-03's
    own lab NH₃ critical. The analyser's fresh OK is the system's value, never the unit's own point's: it is shown (A9),
    and it neither ends the hold of the unit's own critical nor clears its alarm."""

    def setUp(self):
        super().setUp()
        from farm.models import System
        from farm.tests.helpers import may_record, point_of
        from farm.tests.test_stock import make_unit
        from farm.water import read as water_read
        from sensors import bindings
        from sensors.tests import make_channel, make_connection, make_device, make_format
        self.ras2 = System.objects.create(name='RAS 2', code='R2', site=self.bergen, production_department=self.hall)
        self.t3 = make_unit('T-03', self.hall, system=self.ras2)
        self.mid3 = point_of(self.t3)
        self.assertEqual(water_read.middle_points([self.ras2]), {})        # the system has no loop point
        self.stock(self.t3)
        self.limit(NH3, critical_high='0.025', warning_high='0.0125')
        may_record(self.user, 'add_binding')
        device = make_device(make_connection(), make_format(), self.bergen, code='ANALYSER')
        self.channels = {}
        for quantity, value in (('tan_mg_l', 0.5), ('ph', 7.0), ('temperature_c', 12.0)):
            channel = make_channel(device, quantity, code=quantity.upper())
            bindings.move(self.user, channel, system=self.ras2, at=self.now - timedelta(days=5))
            self.channels[channel] = value

    def live(self, minutes=0):
        """The analyser and its probes send, 30 s before the pass of `minutes`."""
        from django.db import connection

        from sensors.models import ChannelState
        at = self.now + timedelta(minutes=minutes, seconds=-30)
        for channel, value in self.channels.items():
            ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults=dict(
                last_value=value, last_value_ts=at, last_good_at=at, last_seen_at=at))
            with connection.cursor() as cursor:
                cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)',
                               [channel.channel_no, at, value])

    def passes(self, *minutes):
        for each in minutes:
            self.live(each)
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))

    outcome = DerivedStaleAlarmTests.outcome

    def test_the_systems_analyser_never_ends_the_units_own_hold(self):
        """T-03's own lab critical 30 h ago (stale now), the system's analyser fresh and OK: the analyser's value is
        shown, the unit's own critical is held and said as its last own value, and its alarm raises."""
        self.sample(self.mid3, hours=30, source='lab', **BAD)
        self.live()
        reading = self.unit_water(self.t3).get(NH3)
        self.assertTrue(reading.sample.live)
        self.assertEqual((reading.judged, reading.worse.point, reading.last_own.point), ('critical', self.mid3, self.mid3))
        self.assertIn('no recent data: measure this unit', reading.note)
        self.assertNotIn('Last value at', reading.note)
        self.passes(1, 2, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})

    def test_the_systems_analyser_never_clears_the_units_own_alarm(self):
        """Raised by T-03's own fresh critical; a day later that value is stale and the system's analyser still reads OK:
        the alarm stays open (it ended "returned" on a value that is not the unit's)."""
        self.sample(self.mid3, hours=2, source='lab', **BAD)
        self.passes(0, 1, 60)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})
        self.passes(1800, 1801, 1860, 1920, 2400)
        self.assertEqual(self.outcome(NH3), {'critical': OPEN, 'warning': OPEN})


AnalyserAtOwnPointTests.live = SystemSensorTests.live
AnalyserWithLoopProbesTests.live = SystemSensorTests.live
AnalyserAtTheOutletTests.live = SystemSensorTests.live
AnalyserElsewhereInThePlaceTests.live = SystemSensorTests.live
OutletPageTests.live = SystemSensorTests.live
