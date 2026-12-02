"""The owner's decision of 2026-12-02 (review 10 of water-salinity-followups, R10-2; review 11): a unit marked fresh water,
holding fish or active, whose conductivity proves salt on proofs within the calendar week whose first and last are at
least 24 h apart, or on its probe in at least 22 of the last 24 hours (the 1 h rollup), is a WARNING of the alarm system:
"This unit looks continuously salted; if salt is added continuously, set its water origin (a bath is a treatment and is
not counted)." It never changes a value; it ends only on evidence: the water origin set ("The unit's water origin was
set"), or the salt gone by a measurement (typed, or the probe's hours); never on a probe gone quiet.

The class's clock stands at midday (UTC) of the day before the run and runs on, so no midnight falls between the rows a
test types and the pass that reads them, whenever the suite runs (review 11, R11-7)."""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.db import connection

from core.audit import record
from core.models import AuditLog
from core.testing import FrozenClock
from farm.models import System, Tank
from farm.water import messages as water_messages, services as water
from sensors import bindings
from sensors.models import ChannelState
from sensors.tests import make_channel, make_connection, make_device, make_format

from ..models import Alarm, ClearCause, Notification, Severity, Source
from . import AlarmsCase

D = Decimal
MIDDAY = datetime.combine(datetime.now(dt_timezone.utc).date() - timedelta(days=1), time(12), tzinfo=dt_timezone.utc)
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

    def typed(self, hours, conductivity):
        return water.record(self.keeper, point=self.mid1, measured_at=self.now - timedelta(hours=hours),
                            source='manual', values={'conductivity_25_us_cm': D(str(conductivity))})

    def alarms(self):
        return Alarm.objects.filter(source=Source.SYSTEM, parameter='salinity_ppt', summary__startswith='T-01')

    def passes(self, *seconds):
        for each in seconds:
            self.loop(seconds=each)

    def probe(self, values, bound=None):
        """A conductivity probe bound to T-01's middle point (or `bound`: {system: ...}), its readings `values`
        [(hours before now, µS/cm)], and its newest value as the live state."""
        device = make_device(make_connection(), make_format(), self.bergen)
        channel = make_channel(device, 'conductivity_25_us_cm')
        bindings.move(self.keeper, channel, **(bound or {'point': self.mid1}), at=self.now - timedelta(days=8))
        insert(channel.channel_no, [(self.now - timedelta(hours=hours), value) for hours, value in values])
        _newest_hours, newest = min(values)
        at = self.now - timedelta(seconds=10)        # its live value now: the probe is fresh
        ChannelState.objects.create(channel_no=channel.channel_no, last_value=newest, last_value_ts=at, last_good_at=at,
                                    last_seen_at=at)
        return channel


class TypedProofTests(LooksSaltedCase):
    def test_two_proofs_a_day_apart_open_one_warning_notified_once(self):
        self.typed(30, SALT)
        self.typed(2, SALT)
        self.passes(0, 31, 62, 93)
        [alarm] = self.alarms()
        self.assertEqual((alarm.severity, alarm.summary), (Severity.WARNING, f'T-01: {water_messages.LOOKS_SALTED}'))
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

    def test_one_bath_raises_nothing(self):
        """Two rows of one bath, 2 h apart; and one bath measured at its start and its end across midnight (R11-4)."""
        self.typed(3, SALT)
        self.typed(1, SALT)
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())
        self.typed(13, SALT)                         # the bath's start, the night before: still under 24 h apart
        self.passes(124, 155)
        self.assertFalse(self.alarms().exists())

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


class ProbeProofTests(LooksSaltedCase):
    def hours(self, value, gaps=(), dips=(), start=26):
        return [(hours + 0.5, FRESH if hours in dips else value) for hours in range(start) if hours not in gaps]

    def test_a_probe_proving_salt_through_a_gap_opens_it(self):
        """One hour without data a day (a gateway reconnecting) never resets it (R11-1)."""
        self.probe(self.hours(SALT, gaps=(12,)))
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_single_dip_never_resets_it(self):
        self.probe(self.hours(SALT, dips=(6,)))
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)

    def test_it_stays_open_while_the_probe_is_quiet_and_ends_on_salt_free_hours(self):
        """23 proving hours (22 h from the first to the last: the probe's half alone holds it); then six quiet hours
        (18 of the last 24 prove salt, nothing says otherwise): it stays open; then a day of salt-free hours: restored."""
        channel = self.probe(self.hours(SALT, start=23))
        self.passes(0, 31)
        [alarm] = self.alarms()
        ChannelState.objects.filter(channel_no=channel.channel_no).update(
            last_value_ts=self.now - timedelta(hours=3), last_good_at=self.now - timedelta(hours=3))
        self.loop(minutes=6 * 60)
        self.loop(minutes=6 * 60 + 1)
        alarm.refresh_from_db()
        self.assertFalse(hasattr(alarm, 'clearance'))
        insert(channel.channel_no, [(self.now + timedelta(hours=6 + hours, minutes=30), FRESH) for hours in range(26)])
        at = self.now + timedelta(hours=32)
        ChannelState.objects.filter(channel_no=channel.channel_no).update(
            last_value=FRESH, last_value_ts=at, last_good_at=at, last_seen_at=at)
        self.loop(minutes=32 * 60 + 1)
        self.loop(minutes=32 * 60 + 2)
        alarm.refresh_from_db()
        self.assertEqual(alarm.clearance.cause, ClearCause.RESTORED)
        self.assertEqual(self.alarms().count(), 1)

    def test_a_loop_probe_in_a_dosed_ras_counts(self):
        """R11-2: a recirculating RAS dosed in the loop, its one conductivity probe in the sump (on the system), the unit
        marked fresh: the probe the read takes for the unit is the loop's."""
        System.objects.filter(pk=self.ras.pk).update(type=System.Type.RAS)
        self.probe(self.hours(9000.0), bound={'system': self.ras})
        self.passes(0, 31, 62, 93)
        self.assertEqual(self.alarms().count(), 1)
