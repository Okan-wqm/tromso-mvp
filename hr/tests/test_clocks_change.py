"""Hours typed for the night the clocks change (HR-22): an hour that never was is refused in words, and one that came twice is
the first of the two, said."""
from datetime import datetime, timedelta, timezone as utc

from django.urls import reverse

from farm.models import Site

from ..models import AttendanceRecord
from .helpers_plan import PlanCase

UTC = utc.utc


class NightCase(PlanCase):
    TWICE = 'happened twice that night (the clocks go back). The first of the two was taken.'

    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.site.pk).update(timezone='Europe/Oslo')
        self.client.force_login(self.lead)

    def enter(self, clock_in, clock_out, url=None, **more):
        response = self.client.post(url or reverse('hr:production_attendancerecord_create'), {
            'employee': str(self.person.pk), 'clock_in': clock_in, 'clock_out': clock_out, 'note': 'Forgot the phone', **more},
            follow=True)
        form = response.context.get('form')
        return (form.errors if form is not None else {}), [str(message) for message in response.context['messages']]


class TheHourThatNeverWasTests(NightCase):
    NOW = datetime(2026, 3, 29, 12, 0, tzinfo=UTC)

    def test_the_hour_the_clocks_skipped_is_refused_on_its_field(self):
        for field, typed in (('clock_in', ('2026-03-29T02:30', '2026-03-29T06:00')),
                             ('clock_out', ('2026-03-28T22:00', '2026-03-29T02:30'))):
            with self.subTest(field=field):
                errors, _said = self.enter(*typed)
                self.assertEqual(list(errors), [field])
                self.assertIn('This time does not exist on the site’s clock', errors[field][0])
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_the_hours_either_side_are_taken_as_typed(self):
        errors, said = self.enter('2026-03-29T01:30', '2026-03-29T03:30')
        self.assertEqual(errors, {})
        record = AttendanceRecord.objects.get()
        self.assertEqual(record.clock_out - record.clock_in, timedelta(hours=1))
        self.assertNotIn(self.TWICE, ' '.join(said))


class TheHourThatComesTwiceTests(NightCase):
    NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)

    def test_it_is_the_first_and_said_and_an_edit_of_something_else_leaves_it(self):
        errors, said = self.enter('2026-10-24T22:00', '2026-10-25T02:30')
        self.assertEqual(errors, {})
        self.assertIn('25.10.2026 02:30 ' + self.TWICE, ' '.join(said))
        record = AttendanceRecord.objects.get()
        self.assertEqual(record.clock_out, datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
        second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)                      # clocked by phone in the second 02:30
        AttendanceRecord.objects.filter(pk=record.pk).update(clock_out=second)
        errors, said = self.enter('2026-10-24T21:00', '2026-10-25T02:30', version='1',
                                  url=reverse('hr:production_attendancerecord_edit', args=[record.pk]))
        record.refresh_from_db()
        self.assertEqual((errors, record.clock_in, record.clock_out),
                         ({}, datetime(2026, 10, 24, 19, 0, tzinfo=UTC), second))
        self.assertNotIn(self.TWICE, ' '.join(said))
