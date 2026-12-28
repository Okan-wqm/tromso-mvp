"""The health events a treatment's dialog offers (HLT-9): those open, and those closed since the first day a treatment may be
dated, as a mortality's and a cull's dialogs offer them. The vet's visit closed yesterday could not be named by the bath of
the day before."""
from django.urls import reverse

from ..models import HealthEvent
from .test_health import HealthTestCase


class EventChoiceTests(HealthTestCase):
    def event(self, days_ago, closed_ago=None, **fields):
        return HealthEvent.objects.create(site=self.bergen, date=self.day(days_ago), kind='vet_visit', diagnosis='pd',
                                          confirmation='confirmed',
                                          closed_on=None if closed_ago is None else self.day(closed_ago), **fields)

    def offered(self, name):
        address = f"{reverse(name)}?unit={self.t1.pk}" if name == 'farm:treatment_record' else reverse(
            name, args=[self.t1.pk])
        return set(self.client.get(address).context['form'].fields['health_event'].queryset)

    def test_an_event_closed_inside_the_window_is_offered(self):
        still, yesterday, long_ago = self.event(5), self.event(5, 1), self.event(60, 40)
        self.assertEqual(self.offered('farm:treatment_record'), {still, yesterday})
        self.assertNotIn(long_ago, self.offered('farm:treatment_record'))

    def test_the_treatment_names_it(self):
        closed = self.event(5, 1)
        treatment = self.treat(self.medicine(degree_days=5), 3, 3, health_event=closed)
        self.assertEqual(treatment.health_event, closed)

    def test_every_dialog_offers_the_same(self):
        self.event(5), self.event(5, 1), self.event(60, 40)
        self.assertEqual(self.offered('farm:treatment_record'), self.offered('farm:stock_mortality'))
