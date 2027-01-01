"""What an alarm says of the water: the value that decided it, and where that value was measured (audit UI-V2)."""
from datetime import timedelta
from decimal import Decimal

from farm.models import WaterLimit
from farm.tests.helpers import point_of
from farm.water import services as water
from sensors.models import AlarmRule
from sensors.tests.test_alarms import AlarmCase

from .. import engine
from ..models import Alarm
from . import AlarmsCase

OXYGEN = 'Dissolved oxygen (mg/L O₂)'


class DecidingValueTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        WaterLimit.objects.create(species=self.salmon, parameter='oxygen_mg_l', water_type='any',
                                  critical_low=Decimal(6), warning_low=Decimal(7))
        self.rule()

    def oxygen(self, value, point, hours=1):
        return water.record(self.keeper, point=point, measured_at=self.now - timedelta(hours=hours), source='manual',
                            values={'oxygen_mg_l': Decimal(value), 'ph': Decimal('7.2')})

    def said(self):
        return Alarm.objects.get(severity='critical', source='water_limit', unit=self.t1).summary

    def test_another_point_of_the_unit_that_reads_worse_is_the_one_named(self):
        """The drain reads 4.30, the middle 8.60 an hour later: the page and the alarm are critical by the drain's."""
        self.oxygen('4.3', point_of(self.t1, 'bottom_drain'), hours=2)
        self.oxygen('8.6', self.mid1)
        self.loop()
        self.assertEqual(self.said(), f'T-01 · Bottom drain: {OXYGEN} 4.30 (critical)')

    def test_the_loop_that_reads_worse_is_named_after_its_unit(self):
        self.oxygen('4.3', point_of(self.ras), hours=2)
        self.oxygen('8.6', self.mid1)
        self.loop()
        self.assertEqual(self.said(), f'T-01, from R1 · Loop: {OXYGEN} 4.30 (critical)')

    def test_the_value_shown_that_decides_is_named_as_before(self):
        self.oxygen('8.6', point_of(self.t1, 'bottom_drain'), hours=2)
        self.oxygen('4.3', self.mid1)
        self.loop()
        self.assertEqual(self.said(), f'T-01 · Middle: {OXYGEN} 4.30 (critical)')


class RuleWordsTests(AlarmCase):
    """A sensor rule's message says what is wrong, where and since when by its words alone (field use, point 10): it said
    "PROBE-1 › FLOW: Below · PROBE-1 › FLOW: Test Loop 1", no quantity, no value, no threshold, no site."""

    def said(self, value, seconds=5, **rule):
        AlarmRule.objects.create(channel=self.flow, severity='critical', **rule)
        self.state(self.flow, value, seconds)
        engine.run_once()
        return Alarm.objects.get(source='sensor_rule', sensor_event__channel_no=self.flow.channel_no).summary

    def test_a_value_past_a_threshold_says_the_quantity_the_value_the_threshold_and_the_place(self):
        self.assertEqual(self.said(49.96, kind='low', threshold=50),
                         f'{self.ras}, {self.site.name} · Flow (m³/h): 49.96, below 50 · {self.flow}')

    def test_no_fresh_value_says_the_quantity(self):
        self.assertEqual(self.said(60, 7200, kind='no_data'),
                         f'{self.ras}, {self.site.name} · Flow (m³/h): No fresh value · {self.flow}')
