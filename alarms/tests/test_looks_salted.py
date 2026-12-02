"""The owner's decision of 2026-12-02 (review 10 of water-salinity-followups, R10-2): a unit marked fresh water whose own
conductivity proves salt on 2 or more distinct days within 7 days, or on its own probe continuously for more than 24 h,
is a WARNING of the alarm system: "This unit looks continuously salted; if salt is added continuously, set its water
origin (a bath is a treatment and is not counted)." It never changes a value; it clears once the unit's water origin
is set, or the condition no longer holds over the window."""
from datetime import timedelta

from farm.models import Tank
from farm.tests.test_water import WaterTestCase
from farm.water import messages as water_messages

from .. import engine
from ..models import Alarm, Severity, Source
from . import ran_clean


class LooksSaltedTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()

    def passes(self, *seconds):
        for each in seconds:
            ran_clean(self, engine.run_once(self.now + timedelta(seconds=each)))

    def alarms(self):
        return Alarm.objects.filter(source=Source.SYSTEM, parameter='salinity_ppt', summary__startswith='T-01')

    def test_two_days_of_salt_open_one_warning_and_setting_the_origin_clears_it(self):
        self.sample(self.t1, hours=49, conductivity_25_us_cm='17000')
        self.sample(self.t1, hours=1, conductivity_25_us_cm='16000')
        self.passes(0, 31, 62, 93)
        [alarm] = self.alarms()
        self.assertEqual((alarm.severity, alarm.summary), (Severity.WARNING, f'T-01: {water_messages.LOOKS_SALTED}'))
        self.assertFalse(hasattr(alarm, 'clearance'))
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.passes(124, 155, 400, 1000)
        alarm.refresh_from_db()
        self.assertTrue(hasattr(alarm, 'clearance'))
        self.assertEqual(self.alarms().count(), 1)                    # one alarm, never raised again

    def test_a_single_bath_day_raises_nothing(self):
        self.sample(self.t1, hours=3, conductivity_25_us_cm='17000')
        self.sample(self.t1, hours=1, conductivity_25_us_cm='16000')
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())

    def test_a_unit_marked_salted_raises_nothing(self):
        Tank.objects.filter(pk=self.t1.pk).update(water_origin=Tank.WaterOrigin.SALT_ADDED)
        self.sample(self.t1, hours=49, conductivity_25_us_cm='17000')
        self.sample(self.t1, hours=1, conductivity_25_us_cm='16000')
        self.passes(0, 31, 62, 93)
        self.assertFalse(self.alarms().exists())
