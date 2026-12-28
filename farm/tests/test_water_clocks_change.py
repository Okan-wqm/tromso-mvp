"""A water sample's time in the night the clocks change (HR-22's rule, core.dates): an hour that never was is refused on its
field, and one that came twice is the first of the two, said on the page."""
import uuid
from datetime import datetime, timezone as utc
from unittest import mock

from django.urls import reverse

from ..forms.water import RoundForm, WaterSampleForm
from ..models import Site, WaterMeasurement
from ..water import parameters
from .test_water import WaterTestCase

SKIPPED, TWICE = '2026-03-29T02:30', '2026-10-25T02:30'
FIRST = datetime(2026, 10, 25, 0, 30, tzinfo=utc.utc)


class ClocksChangeTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.bergen.pk).update(timezone='Europe/Oslo')
        self.bergen.refresh_from_db()

    def data(self, typed):
        return {'token': str(uuid.uuid4()), 'point': str(self.mid1.pk), 'measured_at': typed, 'source': 'manual', 'notes': '',
                **{code: '' for code in parameters.COLUMNS}, 'ph': '7'}

    def test_the_skipped_hour_is_refused_and_the_repeated_one_is_the_first(self):
        for form in (lambda typed: WaterSampleForm(self.data(typed)), lambda typed: RoundForm(self.data(typed), site=self.bergen)):
            refused = form(SKIPPED)
            self.assertIn('This time does not exist on the site’s clock', refused.errors['measured_at'][0])
            taken = form(TWICE)
            self.assertNotIn('measured_at', taken.errors)
            self.assertEqual(taken.cleaned_data['measured_at'], FIRST)
            self.assertIn('happened twice that night', taken.told)

    def test_the_page_says_which_was_taken(self):
        with mock.patch('django.utils.timezone.now', return_value=datetime(2026, 10, 25, 12, tzinfo=utc.utc)):
            response = self.client.post(reverse('farm:water_record'), self.data(TWICE), follow=True)
        self.assertEqual(WaterMeasurement.objects.get().measured_at, FIRST)
        self.assertIn('happened twice that night', ' '.join(str(message) for message in response.context['messages']))
