"""An open critical about the oxygen of a unit with fish never ends, and is never without another in its place, while that
oxygen is still not known (audit of 2026-12-26, ALM-1 and ALM-V1). One table (`CHANGES`) of everything a person or a
failure can do to the probe, its rule, its device or its place while the probe is silent: after each, pass by pass, the
unit still reads "no recent data" and a critical alarm about it is open. A way added to end one belongs in the table."""
from datetime import timedelta
from unittest import mock

from django.db import transaction

from alarms import engine
from alarms.models import OPEN, Alarm, AlarmClearance
from farm.tests.helpers import point_of
from farm.water import read as water_read
from monitoring.tests.test_silent_oxygen import SilentOxygenCase
from sensors import alarms as sensor_alarms, bindings
from sensors.models import AlarmEvent, AlarmRule, Channel, Device
from sensors.tests import make_channel, make_device

CODE = 'oxygen_mg_l'
RULES = {'quantity': CODE, 'kind': 'no_data', 'is_default': False}


class OpenCriticalCase(SilentOxygenCase):
    def setUp(self):
        super().setUp()
        self.typed(self.t1, 1, oxygen_mg_l='9.0', temperature_c='12.0')      # T-01 is measured: only T-02 is silent
        self.probe = self.sensors(self.t2, 'PROBE-T')['oxygen']
        self.default = AlarmRule.objects.filter(quantity=CODE, is_default=True)

    def at(self, seconds):
        return self.now + timedelta(seconds=seconds)

    def pass_at(self, seconds, failing=()):
        self.assertEqual(engine.run_once(self.at(seconds)).failed_steps, list(failing))

    def open(self):
        """[(source, severity)] of the open alarms that say T-02's oxygen is silent."""
        found = Alarm.objects.filter(OPEN, unit=self.t2).select_related('sensor_event__rule')
        return sorted((alarm.source, alarm.severity) for alarm in found if alarm.parameter == CODE
                      or alarm.sensor_event_id and alarm.sensor_event.rule.quantity_code == CODE)

    def silent(self, seconds):
        return water_read.unit_water([self.t2], self.at(seconds))[self.t2.pk].silent_oxygen is not None

    # ---- the changes, each made at +40 s
    def nothing(self):
        pass

    def set_rule(self, **fields):
        self.default.update(**fields)

    def own_rule(self, **fields):
        AlarmRule.objects.create(**{**RULES, **fields})

    def rule_of_the_channel(self):
        AlarmRule.objects.create(channel=self.probe, kind='no_data', severity='critical')

    def channel(self, **fields):
        Channel.objects.filter(pk=self.probe.pk).update(**fields)

    def device_off(self):
        Device.objects.filter(pk=self.probe.device_id).update(is_active=False)

    def take_out(self, seconds=40):
        bindings.unbind(self.user, self.probe, self.at(seconds))

    def never_sending(self, code='PROBE-X', seconds=40, role='primary', **fields):
        """A probe bound at T-02 that never sends a value."""
        device = make_device(self.connection, self.format, self.bergen, code=code)
        bindings.move(self.user, make_channel(device, CODE, code='O2', **fields), point=point_of(self.t2),
                      at=self.at(seconds), role=role)

    def replace(self, **fields):
        self.take_out()
        self.never_sending(**fields)

    def lowered(self):
        """The rule was a warning when the probe stopped, so its open alarm is one; the system's critical is beside it."""
        AlarmEvent.objects.filter(closed_at__isnull=True).update(closed_at=self.now)
        self.set_rule(severity='warning')


# (its name, what was so before the first pass, what is done at +40 s)
CHANGES = [
    ('nothing', None, OpenCriticalCase.nothing),
    ('the default rule lowered to a warning', None, lambda case: case.set_rule(severity='warning')),
    ('the default rule lowered, then raised back to critical', OpenCriticalCase.lowered,
     lambda case: case.set_rule(severity='critical')),
    ('the default rule switched off', None, lambda case: case.set_rule(is_active=False, off_reason='x')),
    ('a rule of the farm: warning, after 1 h', None, lambda case: case.own_rule(severity='warning', for_s=3600)),
    ('a rule of the farm: critical, after 1 h', None, lambda case: case.own_rule(severity='critical', for_s=3600)),
    ('a rule of the farm: critical, at once', None, lambda case: case.own_rule(severity='critical', for_s=0)),
    ('the channel put in maintenance', None, lambda case: case.channel(state='maintenance')),
    ('the channel back from maintenance', lambda case: case.channel(state='maintenance'),
     lambda case: case.channel(state='active')),
    ('the channel retired', None, lambda case: case.channel(state='retired')),
    ('the device deactivated', None, OpenCriticalCase.device_off),
    ('the device deactivated, its channel under a rule of its own', OpenCriticalCase.rule_of_the_channel,
     OpenCriticalCase.device_off),
    ('the probe taken out', None, OpenCriticalCase.take_out),
    ('replaced by a probe that never sends', None, OpenCriticalCase.replace),
    ('replaced by a probe that never sends, one message an hour', None,
     lambda case: case.replace(heartbeat_s=3600)),
    ('a probe that never sends bound where none was', lambda case: case.take_out(-1),
     OpenCriticalCase.never_sending),
    ('a probe that never sends bound beside the silent one', None, lambda case: case.never_sending(role='backup')),
    ('the freshness made longer than the silence', None, lambda case: case.channel(heartbeat_s=86400)),
]


class CriticalStaysTests(OpenCriticalCase):
    def scene(self, before, change, passes=(41, 80, 960, 4000, 14400), failing=()):
        """The scene in a savepoint of its own; [(seconds, open alarms, whether the unit reads silent)] of its passes."""
        with transaction.atomic():
            if before is not None:
                before(self)
            self.pass_at(0)
            self.pass_at(39)                           # past the warning's on-delay
            self.assertIn('critical', {severity for _source, severity in self.open()}, 'no critical to begin with')
            change(self)
            seen = []
            for seconds in passes:
                self.pass_at(seconds, failing)
                seen.append((seconds, self.open(), self.silent(seconds)))
            restored = AlarmClearance.objects.filter(alarm__parameter=CODE, alarm__source='system').count()
            transaction.set_rollback(True)
        return seen, restored

    def test_a_critical_is_open_as_long_as_the_oxygen_is_not_known(self):
        for name, before, change in CHANGES:
            with self.subTest(name):
                seen, restored = self.scene(before, change)
                for seconds, found, silent in seen:
                    if silent:
                        self.assertIn('critical', {severity for _source, severity in found}, f'+{seconds} s: {found}')
                if all(silent for _seconds, _found, silent in seen):
                    self.assertEqual(restored, 0, '"Restored" said of a tank whose oxygen is still not known')
                else:                                    # the one change that makes the old value count again
                    self.assertEqual(name, 'the freshness made longer than the silence')

    def test_a_failing_step_of_the_sensor_rules_ends_nothing(self):
        with mock.patch.object(sensor_alarms, 'evaluate', side_effect=RuntimeError('the rules cannot be read')), \
                self.assertLogs('alarms.engine', 'ERROR'):
            before = Alarm.objects.filter(OPEN).count()
            self.assertEqual(before, 0)
            self.pass_at(0, ['sensor rules'])
            self.assertEqual(self.open(), [('system', 'critical')])          # the rule cannot say it: the system does

    def test_the_passes_around_the_moment_the_probe_grows_old_raise_one_alarm(self):
        """The probe's rule and the unit's own reading grow old at the same second: one alarm, the probe's."""
        self.send(self.probe, 9.0, self.now)
        fresh = self.probe.fresh_s
        for seconds in (fresh - 1, fresh, fresh + 1, fresh + 2, fresh + 60):
            self.pass_at(seconds)
            self.assertEqual(self.open(), [('sensor_rule', 'critical')] if self.silent(seconds) else [], seconds)
        self.assertEqual(Alarm.objects.filter(unit=self.t2, parameter=CODE).count(), 0)

    def test_the_systems_critical_ends_when_the_oxygen_is_known_again(self):
        self.device_off()
        self.pass_at(0)
        self.assertEqual(self.open(), [('system', 'critical')])
        Device.objects.filter(pk=self.probe.device_id).update(is_active=True)
        self.send(self.probe, 9.0, self.at(60))
        for seconds in (61, 400):
            self.pass_at(seconds)
        self.assertEqual(self.open(), [])
        self.assertEqual(Alarm.objects.get(parameter=CODE, source='system').clearance.cause, 'restored')


class RaisedRuleTests(OpenCriticalCase):
    """A rule raised to critical while its event is open as a warning (ALM-1, part 3): the critical opens in the next pass
    and is told; lowering a rule leaves the open critical alone."""

    def test_raised_opens_the_critical_and_ends_the_warning(self):
        self.set_rule(severity='warning')
        self.pass_at(0)
        self.assertEqual(self.open(), [('sensor_rule', 'warning'), ('system', 'critical')])
        self.set_rule(severity='critical')
        self.pass_at(2)
        self.assertEqual(self.open(), [('sensor_rule', 'critical'), ('system', 'critical')])
        first, second = AlarmEvent.objects.filter(channel_no=self.probe.channel_no).order_by('opened_at')
        self.assertEqual((first.closed_at, second.opened_at, second.closed_at), (self.at(2), self.at(2), None))
        self.pass_at(4)
        self.assertEqual(AlarmEvent.objects.filter(channel_no=self.probe.channel_no).count(), 2)     # once, not each pass

    def test_lowered_keeps_the_open_critical_until_it_is_over(self):
        self.pass_at(0)
        self.set_rule(severity='warning')
        self.pass_at(2)
        self.assertEqual(self.open(), [('sensor_rule', 'critical')])
        self.send(self.probe, 9.0, self.at(3))
        self.pass_at(4)
        self.assertEqual(self.open(), [('sensor_rule', 'critical')])
        self.pass_at(34)                                                # over for the warning's off-delay (30 s)
        self.assertEqual(self.open(), [])
