"""The two assessments of an unexplained mortality on the event itself (LAW-13; dyrehelseforskriften § 7 second paragraph):
typed on its form, and said where the event is read until its cause is known."""
from django.db import IntegrityError, transaction
from django.urls import reverse

from ..models import HealthEvent
from ..stock.dates import shown_date
from .test_health_event_held import EventEditTests
from .test_health import HealthTestCase


class AssessmentTests(HealthTestCase):
    event, edit, errors = EventEditTests.event, EventEditTests.edit, EventEditTests.errors

    def said(self, sentence, count=1):
        """The sentence stands in the event list of both looks and in the unit's drawer."""
        for name, look, query in (('farm:healthevent_list', 'classic', {}), ('farm:healthevent_list', 'next', {}),
                                  ('farm:production_units', 'classic', {'unit': str(self.t1.pk)})):
            with self.subTest(page=name, look=look):
                self.assertContains(self.client.get(reverse(name), {**query, 'ui': look}), sentence, count=count)

    def test_the_event_says_what_is_asked_until_its_cause_is_known(self):
        event = self.event(5)
        by = shown_date(self.day(-9))
        self.said(f'is asked for as soon as possible, and a second one by {by}.')
        self.assertEqual(self.edit(event, assessed_on=self.day(4).isoformat()).status_code, 302)
        self.said(f'Assessed on {shown_date(self.day(4))}. Still unclear? A second assessment is due by {by}.')
        self.assertEqual(self.edit(event, assessed_on=self.day(4).isoformat(),
                                   reassessed_on=self.day(1).isoformat()).status_code, 302)
        self.said(f'Assessed again on {shown_date(self.day(1))} and the cause is still unclear: notify Mattilsynet at once.')
        event.refresh_from_db()
        self.assertEqual((event.assessed_on, event.reassessed_on), (self.day(4), self.day(1)))
        self.assertEqual(self.edit(event, assessed_on=self.day(4).isoformat(), reassessed_on=self.day(1).isoformat(),
                                   diagnosis='gill_disease', confirmation='confirmed').status_code, 302)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:healthevent_list'), {'ui': look})
            self.assertContains(page, f'Assessed on {shown_date(self.day(4))} and again on {shown_date(self.day(1))}')
            self.assertNotContains(page, 'still unclear')

    def test_a_day_out_of_order_or_still_to_come_is_refused_on_the_form_and_by_the_database(self):
        event = self.event(5)
        for days, field in (({'assessed_on': self.day(6)}, 'assessed_on'), ({'assessed_on': self.day(-1)}, 'assessed_on'),
                            ({'reassessed_on': self.day(1)}, 'reassessed_on'),
                            ({'assessed_on': self.day(2), 'reassessed_on': self.day(3)}, 'reassessed_on'),
                            ({'assessed_on': self.day(2), 'reassessed_on': self.day(-1)}, 'reassessed_on')):
            with self.subTest(**days):
                answer = self.edit(event, **{name: day.isoformat() for name, day in days.items()})
                self.assertEqual((answer.status_code, list(self.errors(answer))), (200, [field]))
        for days in ({'assessed_on': self.day(6)}, {'reassessed_on': self.day(1)},
                     {'assessed_on': self.day(2), 'reassessed_on': self.day(3)}):
            with self.subTest(stored=days), self.assertRaises(IntegrityError), transaction.atomic():
                HealthEvent.objects.filter(pk=event.pk).update(**days)

    def test_nothing_is_asked_of_another_event_nor_of_one_that_is_closed(self):
        self.event(5, kind='observation')
        self.event(5, closed_on=self.day(1), outcome='A blower fault; fixed')
        self.said('assessment', count=0)
