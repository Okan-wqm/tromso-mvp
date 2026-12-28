"""A sample's typed time in the two nights the clocks change (the audit's WAT-7, 26.12.2026): on 25.10.2026 the second
02:10 was stored an hour early, so an older value could show as the newest, and on 29.03.2026 a 02:45 that never was became
03:45, both without a word. Now a skipped time is refused, and one that comes twice is the later of the two, or the
earlier while the later is still to come, and the page says which. The sample's dialog and the round alike."""
import uuid
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.urls import reverse

from ..models import WaterMeasurement
from .test_water import WaterTestCase


def utc(*parts):
    return datetime(*parts, tzinfo=dt_timezone.utc)


class SampleClockTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.bergen.timezone = 'Europe/Oslo'
        self.bergen.save(update_fields=['timezone'])

    def sent(self, form, typed, now):
        """The answer to the sample's dialog or the round with `typed` as its time, sent at `now`."""
        data = {'token': str(uuid.uuid4()), 'measured_at': typed, 'source': 'manual'}
        if form == 'sample':
            url, data = reverse('farm:water_record'), {**data, 'point': str(self.mid1.pk), 'ph': '7.1'}
        else:
            url = f'{reverse("farm:water_round")}?site={self.bergen.pk}&columns=ph'
            data[f'point-{self.mid1.pk}-ph'] = '7.1'
        with mock.patch('django.utils.timezone.now', return_value=now):
            self.client.force_login(self.user)
            response = self.client.post(url, data, headers={'X-Modal': '1'})
            page = self.client.get(reverse('farm:water')) if response.status_code != 422 else None
        return response, page

    def test_a_time_that_comes_twice_is_the_last_one_that_was_and_says_so(self):
        for form in ('sample', 'round'):
            for now, stored, said in (
                    (utc(2026, 10, 25, 1, 35), utc(2026, 10, 25, 1, 10),
                     '02:10 came twice that night (the clocks went back): it was taken as the second, winter time.'),
                    (utc(2026, 10, 25, 0, 35), utc(2026, 10, 25, 0, 10),
                     '02:10 comes twice this night (the clocks go back): it was taken as the first, summer time.')):
                with self.subTest(form=form, now=now):
                    before = list(WaterMeasurement.objects.values_list('pk', flat=True))
                    _response, page = self.sent(form, '2026-10-25T02:10', now)
                    self.assertEqual(WaterMeasurement.objects.exclude(pk__in=before).get().measured_at, stored)
                    self.assertContains(page, said)

    def test_a_time_that_never_was_is_refused_and_any_other_says_nothing(self):
        now = utc(2026, 3, 29, 8, 0)
        for form in ('sample', 'round'):
            with self.subTest(form=form):
                response, _page = self.sent(form, '2026-03-29T02:45', now)
                self.assertContains(response, 'This time does not exist on the site’s clock', status_code=422)
                self.assertFalse(WaterMeasurement.objects.exists())
        _response, page = self.sent('sample', '2026-03-29T03:45', now)
        self.assertEqual(WaterMeasurement.objects.get().measured_at, utc(2026, 3, 29, 1, 45))
        self.assertNotContains(page, 'that night')
