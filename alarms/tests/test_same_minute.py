"""The alarm of two samples taken at one point in the same minute (UI-V1 of the audit of 26.12.2026): the worst of the
minute raises it, whichever was entered last (farm/water/read.py `worst_of_minute`; farm/tests/test_same_minute.py)."""
from datetime import timedelta
from decimal import Decimal

from farm.tests.test_water import WaterTestCase
from farm.water import services as water_services

from .. import engine
from ..models import Alarm
from . import ran_clean

O2 = 'oxygen_mg_l'


class SameMinuteAlarmTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.limit(O2, critical_low='6')

    def passes(self, *minutes):
        for each in minutes:
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=each)))

    def open(self):
        return [alarm for alarm in Alarm.objects.filter(source='water_limit', point=self.mid1)
                if not hasattr(alarm, 'clearance')]

    def enter(self, value, minutes=30):
        return water_services.record(self.user, point=self.mid1, measured_at=self.now - timedelta(minutes=minutes),
                                     source='manual', notes='',
                                     values={O2: Decimal(value), 'temperature_c': Decimal('8.0')})

    def test_the_critical_entered_first_raises_it(self):
        self.enter('4.3')
        self.enter('8.6')
        self.passes(0, 1, 60)
        self.assertEqual([alarm.severity for alarm in self.open()], ['critical'])

    def test_an_ok_value_of_the_same_minute_never_ends_it_and_voiding_the_wrong_one_does(self):
        wrong = self.enter('4.3', minutes=600)
        self.passes(-590, -589, -530)
        self.assertEqual(len(self.open()), 1)
        self.enter('8.6', minutes=600)
        self.passes(-520, -519, -460)
        self.assertEqual(len(self.open()), 1)
        water_services.void(self.user, wrong, 'typed 4.3 for 8.6')
        self.enter('8.6', minutes=400)
        self.passes(-390, -389, -300)
        self.assertEqual(self.open(), [])
