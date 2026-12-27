"""What an alarm says of the water: the value that decided it, and where that value was measured (audit UI-V2)."""
from datetime import timedelta
from decimal import Decimal

from farm.models import WaterLimit
from farm.tests.helpers import point_of
from farm.water import services as water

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
