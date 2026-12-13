"""A measured temperature too old for the ration gives way to the temperature profile in force (REVIEW-06-08 L8; owner
amendment A11 of 2026-11-08 narrowed). Before, the newest measured temperature gave the ration however old it was, said
only as "(N days old)", and a profile assigned to the unit sat unused: a probe dead since the summer fed the winter's
rations at the summer's temperature.

The rule (farm/feeding/ration.py, Policy.basis): a measured temperature older than the platform owner's limit
(PlatformSettings.ration_temperature_max_age_hours, Company › Administration › Platform settings; 48 h until the owner
sets another) is read past when a temperature profile with points is in force for the fish: the ration is the
profile's, and every page that says the ration's temperature says the profile and that the measured one is too old.
Without a profile the old measured temperature stays (A11: never a stand-in, which would let feed above the ration grow
the fish). The Water column keeps showing what was measured, stale.

The fish (farm/tests/test_production_plan.py, PlanTestCase): 10,000 salmon in T-01 on a site that reads UTC, one band at
10 and 12 °C, the water measured at 10 °C; the profile Hall A gives 12 °C at every weight."""
from datetime import UTC, date, datetime
from decimal import Decimal

from django.urls import reverse

from core.models import PlatformSettings
from core.testing import FrozenClock, platform_settings_data

from ..feeding import read as feeding_read
from ..feeding.ration import PlannedTemperature
from ..models import WaterMeasurement
from ..water import services as water_services
from .helpers import may_record
from .test_production_plan import PlanTestCase
from .test_protocols import ProtocolTestCase

D = Decimal


class StaleTemperatureTests(PlanTestCase):
    def setUp(self):
        super().setUp()
        self.profile = self.profile_through_its_pages('Hall A', [('0', '12'), ('1000', '12')])

    def measured(self, hours):
        """T-01's one measurement, taken `hours` ago: the set-up's sample is voided and one of that age recorded, as a
        person would (a sample's time is never moved: the samples are a hypertable, and a row moved across its chunks
        is refused)."""
        may_record(self.user, 'delete_watermeasurement')
        for sample in WaterMeasurement.objects.all():
            water_services.void(self.user, sample, 'Test: replaced by an older sample')
        ProtocolTestCase.water(self, '10', hours=hours)
        return WaterMeasurement.objects.get().measured_at

    def basis(self):
        day = feeding_read.project([self.t1.pk], [(self.t1.pk, self.today)]).days[(self.t1.pk, self.today)]
        return day.production[0].end

    def test_the_limit_is_the_platform_owners_and_48_hours_until_they_set_another(self):
        self.assertEqual(PlatformSettings.get().ration_temperature_max_age_hours, 48)

    def test_within_the_limit_the_measured_temperature_gives_the_ration(self):
        self.assign_profile(self.profile, unit=self.t1)
        self.measured(47)
        basis = self.basis()
        self.assertEqual((basis.temperature.value_c, basis.temperature_said), (D('10'), 'at 10.0 °C, measured'))
        self.assertFalse(basis.temperature.fresh)          # stale for the water (24 h), still the ration's

    def test_past_the_limit_the_profile_gives_the_ration_and_the_pages_say_why(self):
        self.assign_profile(self.profile, unit=self.t1)
        at = self.measured(49)
        basis = self.basis()
        self.assertIsInstance(basis.temperature, PlannedTemperature)
        said = (f'at 12.0 °C, temperature profile Hall A; the measured 10.0 °C of {at.astimezone(UTC):%d.%m.%Y %H:%M} '
                f'is older than 48 h')
        self.assertEqual((basis.temperature.value_c, basis.temperature_said), (D('12'), said))
        self.assertTrue(basis.caps_growth)                 # a profile's ration caps growth (Q4)
        # the Water column still shows what was measured, stale
        self.assertEqual(basis.measured_temperature.value_c, D('10'))
        board = self.client.get(reverse('farm:meal_board'))
        row = next(row for row in board.context['rows'] if row['unit'] == self.t1)
        self.assertEqual(row['temperature'].value_c, D('10'))
        self.assertContains(board, said)
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(drawer, said)

    def test_without_a_profile_the_old_measured_temperature_stays(self):
        self.measured(24 * 30)
        basis = self.basis()
        self.assertEqual((basis.temperature.value_c, basis.temperature_said, basis.stand_in_note),
                         (D('10'), 'at 10.0 °C, measured', ''))

    def test_the_platform_owner_sets_the_limit_on_the_settings_page(self):
        self.assign_profile(self.profile, unit=self.t1)
        self.measured(25)
        self.assertEqual(self.basis().temperature.value_c, D('10'))
        saved = self.client.post(reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk]),
                                 platform_settings_data(ration_temperature_max_age_hours='24'))
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(self.basis().temperature.value_c, D('12'))
        refused = self.client.post(reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk]),
                                   platform_settings_data(ration_temperature_max_age_hours='0'))
        self.assertIn('ration_temperature_max_age_hours', refused.context['form'].errors)


class PastDaysReadAgainTests(FrozenClock, PlanTestCase):
    """A past day is read under the rule at its own end (REVIEW-1 of core-fixes-5, L6; the coordinator's call of
    2026-12-12: past days are read again for derived figures only). 12:00 on 10.12.2026; T-01's one measurement, 10 °C,
    was taken 72 h ago, at 12:00 on 07.12; the profile Hall A gives 12 °C. At the end of 08.12 that measurement was 36 h
    old, so the ration of 08.12 is read at it; at the end of 09.12 it was 60 h old, so the ration of 09.12 is the
    profile's."""
    NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.profile = self.profile_through_its_pages('Hall A', [('0', '12'), ('1000', '12')])
        self.assign_profile(self.profile, unit=self.t1)
        StaleTemperatureTests.measured(self, 72)

    def test_each_past_day_by_the_age_of_the_measurement_at_its_end(self):
        days = [(self.t1.pk, date(2026, 12, 8)), (self.t1.pk, date(2026, 12, 9))]
        walked = feeding_read.project([self.t1.pk], days)
        on_8th, on_9th = (walked.days[key].production[0].end for key in days)
        self.assertEqual((on_8th.temperature.value_c, on_8th.temperature_said), (D('10'), 'at 10.0 °C, measured'))
        self.assertIsInstance(on_9th.temperature, PlannedTemperature)
        self.assertEqual(on_9th.temperature.value_c, D('12'))
        self.assertIn('the measured 10.0 °C of 07.12.2026 12:00 is older than 48 h', on_9th.temperature_said)


class TheLimitItselfTests(FrozenClock, PlanTestCase):
    """REVIEW-2 NIT 1: the limit is "older than" (ration.Policy.basis: `age > limit`). At 12:00 on 10.12.2026, frozen: a
    measurement exactly 48 hours old still gives today's ration; one a minute older gives way to the profile."""
    NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.profile = self.profile_through_its_pages('Hall A', [('0', '12'), ('1000', '12')])
        self.assign_profile(self.profile, unit=self.t1)

    def test_exactly_48_hours_old_still_gives_the_ration(self):
        StaleTemperatureTests.measured(self, 48)
        basis = StaleTemperatureTests.basis(self)
        self.assertEqual((basis.temperature.value_c, basis.temperature_said), (D('10'), 'at 10.0 °C, measured'))

    def test_a_minute_older_gives_way_to_the_profile(self):
        StaleTemperatureTests.measured(self, 48 + 1 / 60)
        basis = StaleTemperatureTests.basis(self)
        self.assertIsInstance(basis.temperature, PlannedTemperature)
        self.assertEqual(basis.temperature.value_c, D('12'))
