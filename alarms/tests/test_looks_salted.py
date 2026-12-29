"""The owner's decision of 2026-12-02 (review 10 of water-salinity-followups, R10-2; reviews 11 and 12): a unit marked
fresh water, holding fish or active, whose conductivity proves salt on the proofs of a salted run within the calendar week
whose first and last are more than 24 h apart (typed at its own points, and the hours of the probe the read takes for
it, from the 1 h rollup), is a WARNING of the alarm system: "This unit looks continuously salted; if salt is added
continuously, set its water origin (a bath is a treatment and is not counted); a salt-free conductivity measured here
ends this warning." It never changes a value; it ends only on evidence: the water origin set ("The unit's water origin
was set"), or salt-free evidence after the run's last proof (a typed salt-free value, or 22 salt-free probe hours within
24); never on a probe gone quiet, nor on proofs that only left the week.

The class's clock starts at a fixed midday (UTC) and runs on, so no midnight falls between the rows a test types and the
pass that reads them, whenever the suite runs (review 11, R11-7)."""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core import audit
from core.audit import record
from core.models import AuditLog, PlatformSettings
from core.testing import FrozenClock
from farm.models import System, Tank, WaterLimit
from farm.models.water_point import local_time
from farm.tests.helpers import point_of, stock_fish
from farm.tests.test_stock import make_unit
from farm.water import messages as water_messages, services as water
from sensors import bindings
from sensors.models import ChannelState
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import engine, sources
from ..models import Alarm, ClearCause, Notification, Severity, Source
from . import AlarmsCase

D = Decimal
MIDDAY = datetime(2026, 11, 2, 12, tzinfo=dt_timezone.utc)      # a fixed midday: no midnight near any test's rows
SALT, FRESH = 17000.0, 300.0                  # µS/cm at 25 °C: 9.99 ‰ and 0.14 ‰ by PSS-78


def insert(channel_no, rows):
    with connection.cursor() as cursor:
        cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, %s)',
                           [(channel_no, at, value) for at, value in rows])


class LooksSaltedCase(FrozenClock, AlarmsCase):
    NOW = MIDDAY
    RUNS_ON = True

    def setUp(self):
        super().setUp()
        self.rule()                                  # the operators are told (a notification is queued)

    def typed(self, hours, conductivity, point=None):
        return water.record(self.keeper, point=point or self.mid1, measured_at=self.now - timedelta(hours=hours),
                            source='manual', values={'conductivity_25_us_cm': D(str(conductivity))})

    def alarms(self, code='T-01'):
        return Alarm.objects.filter(source=Source.SYSTEM, parameter='salinity_ppt', summary__startswith=f'{code}:')

    def passes(self, *seconds):
        for each in seconds:
            self.loop(seconds=each)

    def probe(self, values, bound=None, code='PROBE-1'):
        """A conductivity probe bound to T-01's middle point (or `bound`: {system: ...}), its readings `values`
        [(hours before now, µS/cm)], and its newest value as its live state now."""
        device = make_device(make_connection(name=f'Broker {code}'), make_format(name=f'Format {code}'), self.bergen,
                             code=code)
        channel = make_channel(device, 'conductivity_25_us_cm')
        bindings.move(self.keeper, channel, **(bound or {'point': self.mid1}), at=self.now - timedelta(days=8))
        insert(channel.channel_no, [(self.now - timedelta(hours=hours), value) for hours, value in values])
        _newest_hours, newest = min(values)
        at = self.now - timedelta(seconds=10)
        ChannelState.objects.create(channel_no=channel.channel_no, last_value=newest, last_value_ts=at, last_good_at=at,
                                    last_seen_at=at)
        return channel

    @staticmethod
    def hours(value, start, stop, gaps=(), dips=()):
        """[(hours before now, µS/cm)] of one reading an hour, in the middle of each hour from `start` down to `stop`."""
        return [(hour + 0.5, FRESH if hour in dips else value) for hour in range(stop, start) if hour not in gaps]


class TypedProofTests(LooksSaltedCase):
    def test_two_proofs_more_than_a_day_apart_open_one_warning_notified_once(self):
        self.typed(30, SALT)
        self.typed(2, SALT)
        self.passes(0, 31, 62, 93)
        [alarm] = self.alarms()
        self.assertEqual((alarm.severity, alarm.summary), (Severity.WARNING, f'T-01: {water_messages.LOOKS_SALTED}'))
        self.assertIn('a salt-free conductivity measured here ends this warning', alarm.summary)
        self.passes(124, 155)
        self.assertEqual((self.alarms().count(), Notification.objects.filter(alarm=alarm).count()), (1, 1))

    def test_setting_the_water_origin_ends_it_with_its_own_cause(self):
        self.typed(30, SALT)
        self.typed(2, SALT)
        self.passes(0, 31)
        [alarm] = self.alarms()
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.passes(62, 93, 400)
        alarm.refresh_from_db()
        self.assertEqual(alarm.clearance.cause, ClearCause.WATER_ORIGIN_SET)

    def test_a_typed_salt_free_value_ends_it(self):
        self.typed(30, SALT)
        self.typed(2, SALT)
        self.passes(0, 31)
        [alarm] = self.alarms()
        self.typed(0.01, FRESH)
        self.passes(62, 93, 400)
        alarm.refresh_from_db()
        self.assertEqual(alarm.clearance.cause, ClearCause.RESTORED)

    def test_one_bath_raises_nothing_even_across_midnight(self):
        """Two rows of one bath 2 h apart; and one bath measured at its start the evening before (23:00 local) and at its
        end today (review 12, R12-5): two local dates, 13 h apart: nothing."""
        self.typed(3, SALT)
        self.typed(1, SALT)
        self.passes(0, 31)
        self.assertFalse(self.alarms().exists())
        evening = self.typed(14, SALT)
        self.assertNotEqual(local_time(evening.measured_at, self.t1).date(), local_time(self.now, self.t1).date())
        self.passes(62, 93)
        self.assertFalse(self.alarms().exists())

    def test_the_calendar_week(self):
        """Two Mondays (7 days apart less a few minutes): the first is outside the week, nothing; the Friday before and
        Monday: a warning (review 11, R11-4; review 12, R12-5)."""
        self.typed(7 * 24 - 0.2, SALT)
        self.typed(0.1, SALT)
        self.passes(0, 31, 62)
        self.assertFalse(self.alarms().exists())
        self.typed(3 * 24, SALT)
        self.passes(93, 124)
        self.assertEqual(self.alarms().count(), 1)

    def test_exactly_a_day_apart_is_not_more_than_a_day(self):
        """Review 13, R13-5: proofs exactly 24 h apart: nothing; a minute more: a warning (more than a day)."""
        self.typed(26, SALT)
        self.typed(2, SALT)
        self.passes(0, 31, 62)
        self.assertFalse(self.alarms().exists())
        self.typed(26 + 1 / 60, SALT)
        self.passes(93, 124)
        self.assertEqual(self.alarms().count(), 1)

    def test_the_window_and_the_hours_apart_are_the_platform_owners(self):
        """XCK-10: 7 days and 24 h were constants of the code. Two proofs 20 h apart warn when 18 h is enough; two eight
        days apart when the window holds them."""
        self.typed(22, SALT)
        self.typed(2, SALT)
        self.passes(0, 31)
        self.assertFalse(self.alarms().exists())
        PlatformSettings.objects.update(salted_spread_hours=18)
        self.passes(62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_longer_window_holds_older_proofs(self):
        self.typed(8 * 24, SALT)
        self.typed(2, SALT)
        self.passes(0, 31)
        self.assertFalse(self.alarms().exists())
        PlatformSettings.objects.update(salted_window_days=10)
        self.passes(62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_unit_without_fish_and_not_active_raises_nothing(self):
        """R11-9: an empty tank prepared with salt."""
        from farm.models import Batch
        from farm.stock import services as stock
        from farm.stock.dates import local_today
        stock.record_mortality(self.keeper, unit=self.t1, batch=Batch.objects.get(),
                               day=local_today(self.t1) - timedelta(days=2), count=1000, cause='unknown')
        Tank.objects.filter(pk=self.t1.pk).update(status=Tank.Status.FALLOW)
        self.typed(30, SALT)
        self.typed(2, SALT)
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())

    def test_a_unit_switched_back_to_fresh_counts_from_the_switch(self):
        """R11-10: salted rows on two days while it was "salt added", then set back to fresh water: nothing yet."""
        self.typed(30, SALT)
        self.typed(2, SALT)
        record(self.keeper, AuditLog.Action.UPDATE, self.t1, {'Water origin': [{'msgid': 'Salt added'}, None]})
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())

    def test_another_records_log_entry_of_the_same_id_is_never_the_switch(self):
        """Review 12, R12-4: a water limit's entry with the unit's id and a "Water type" (every limit's snapshot has
        one) never moves the unit's switch: the warning opens."""
        self.typed(30, SALT)
        self.typed(2, SALT)
        AuditLog.objects.create(user=self.keeper, user_name='keeper', action=AuditLog.Action.CREATE,
                                entity_type=audit.english(audit.entity_type_of(WaterLimit)), entity_id=str(self.t1.pk),
                                entity_label='Atlantic salmon', changes={'Water type': [None, {'msgid': 'Any water'}]})
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)


class ProbeProofTests(LooksSaltedCase):
    def test_a_salted_run_through_a_gap_and_a_dip_opens_it(self):
        """26 salty hours (25 h from the first to the last), one without data and one dipping: opened (R11-1)."""
        self.probe(self.hours(SALT, 26, 0, gaps=(12,), dips=(6,)))
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_run_of_less_than_a_day_never_opens_it(self):
        """23 salty hours (22 h from the first to the last): not more than a day (review 12, R12-2)."""
        self.probe(self.hours(SALT, 23, 0))
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())

    def test_21_salt_free_hours_after_the_run_are_no_evidence_22_are(self):
        """The tolerance pinned (review 12, R12-5): a salted run of 26 hours, then 21 salt-free hours: still the run (a
        dip or two never ends it), the warning opens; then a 22nd salt-free hour within 24 h: the evidence, it ends."""
        channel = self.probe(self.hours(SALT, 48, 22) + self.hours(FRESH, 21, 0))
        self.passes(0, 31)
        [alarm] = self.alarms()
        insert(channel.channel_no, [(self.now + timedelta(minutes=30), FRESH)])
        self.loop(minutes=61)
        self.loop(minutes=62)
        alarm.refresh_from_db()
        self.assertEqual(alarm.clearance.cause, ClearCause.RESTORED)

    def test_it_stays_open_while_the_probe_is_quiet_and_a_day_of_salt_free_hours_ends_a_long_run(self):
        """A three-day salted run (review 12, R12-3): opened; six quiet hours (the probe stale, nothing says the salt
        is gone): it stays open (a blind clear would end it here); then a day of salt-free hours, the run's proofs still
        in the week: restored."""
        channel = self.probe(self.hours(SALT, 72, 0))
        self.passes(0, 31)
        [alarm] = self.alarms()
        ChannelState.objects.filter(channel_no=channel.channel_no).update(
            last_value_ts=self.now - timedelta(hours=3), last_good_at=self.now - timedelta(hours=3))
        self.loop(minutes=6 * 60)
        self.loop(minutes=6 * 60 + 1)
        alarm.refresh_from_db()
        self.assertFalse(hasattr(alarm, 'clearance'))
        insert(channel.channel_no, [(self.now + timedelta(hours=6 + hour, minutes=30), FRESH) for hour in range(24)])
        at = self.now + timedelta(hours=30)
        ChannelState.objects.filter(channel_no=channel.channel_no).update(
            last_value=FRESH, last_value_ts=at, last_good_at=at, last_seen_at=at)
        self.loop(minutes=30 * 60 + 1)
        self.loop(minutes=30 * 60 + 2)
        alarm.refresh_from_db()
        self.assertEqual(alarm.clearance.cause, ClearCause.RESTORED)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_typed_salt_free_value_while_the_probe_proves_salt_ends_nothing(self):
        """Review 13, R13-1: the alarm open on the probe's salted run, a salt-free conductivity typed this hour (the make-up
        water, or mS/cm typed as µS/cm) while the probe still proves salt: no evidence, it stays open."""
        self.probe(self.hours(SALT, 26, 0))
        self.passes(0, 31)
        [alarm] = self.alarms()
        self.typed(0.05, FRESH)                       # three minutes ago: the hour the probe's last salty reading is in
        self.loop(minutes=1)
        self.loop(minutes=2)
        alarm.refresh_from_db()
        self.assertFalse(hasattr(alarm, 'clearance'))

    def test_a_loop_probe_in_a_dosed_ras_counts(self):
        """R11-2: a recirculating RAS dosed in the loop, its one conductivity probe in the sump (on the system), the unit
        marked fresh: the probe the read takes for the unit is the loop's."""
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        self.probe(self.hours(9000.0, 26, 0), bound={'system': self.ras})
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def system_probe_counts(self, system_type):
        System.objects.filter(pk=self.ras.pk).update(type=system_type, water_flow='')
        self.probe(self.hours(9000.0, 26, 0), bound={'system': self.ras})
        self.passes(0, 31, 62, 93)
        return self.alarms().exists()

    def test_a_cage_lines_probe_never_counts(self):
        """Review 12, R12-5: a system probe whose salinity is not the unit's (a cage line: separate water bodies) never
        raises the unit's warning."""
        self.assertFalse(self.system_probe_counts(System.Type.CAGE))

    def test_a_probe_of_a_hatchery_whose_water_flow_is_not_stated_never_counts(self):
        self.assertFalse(self.system_probe_counts(System.Type.HATCHERY))


class CostAndIsolationTests(LooksSaltedCase):
    """Review 12, R12-1: the probe history is read once for every unit of a loop (a pass costs the same for 2 and for 6
    probed units), and a read that fails leaves every other alarm of the pass working."""

    def queries_of(self, units):
        for number in range(units):
            unit = make_unit(f'P{units}-{number}', self.hall, system=self.ras)
            point_of(unit)
            stock_fish(self.keeper, unit, 100, '50', 10, species=self.salmon)
        at = self.now + timedelta(minutes=units)
        with CaptureQueriesContext(connection) as queries:
            summary = engine.run_once(at)
        self.assertEqual(summary.failed_steps, [])
        return len(queries)

    def test_a_pass_costs_the_same_for_two_probed_units_and_for_six(self):
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        self.probe(self.hours(9000.0, 26, 0), bound={'system': self.ras})
        self.queries_of(1)                            # what a first pass reads once
        self.assertEqual(self.queries_of(2), self.queries_of(6))

    def test_a_failing_history_read_leaves_the_other_alarms_working(self):
        """Review 13, R13-2: a real database error inside the read (as a statement timeout during a compression job
        would be): its savepoint keeps the step's transaction usable, so every other alarm of the pass is raised: T-01's
        critical pH, and T-02's critical "no fresh oxygen" (it holds fish and has no oxygen at all)."""
        self.probe(self.hours(SALT, 26, 0))
        self.sample(5.5)                              # a critical pH
        t2 = make_unit('T-02', self.hall, system=self.ras)
        point_of(t2)
        stock_fish(self.keeper, t2, 100, '50', 10, species=self.salmon)

        def broken(*_args, **_kwargs):
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1/0')          # the database refuses: the transaction is aborted there
        with mock.patch.object(sources, '_probe_history', side_effect=broken):
            self.passes(0, 31, 62)
        self.assertTrue(Alarm.objects.filter(source=Source.WATER_LIMIT, parameter='ph', severity='critical').exists())
        self.assertTrue(Alarm.objects.filter(source=Source.SYSTEM, severity='critical',
                                             summary__startswith='T-02').exists())
        self.assertFalse(self.alarms().exists())
