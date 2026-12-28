"""Who notifies, for which fish a disease is listed, and a new disease (LAW-21; dyrehelseforskriften § 6 and § 7): "Other
diagnosis" of a new infectious disease asked nothing, and francisellosis was "listed" without a word that it is for cod."""
from django.urls import reverse

from ..forms.health import HealthEventForm
from ..health import diseases
from ..models import HealthEvent
from .helpers import role
from .test_health import HealthTestCase

ASKS = 'Could it be a new infectious disease? Then notify Mattilsynet at once.'


class DiseaseListingTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Sees sites and units', 'view_site', 'view_tank'))

    def event(self, diagnosis, **fields):
        return HealthEvent.objects.create(site=self.bergen, date=self.day(1), kind='lab_result', diagnosis=diagnosis,
                                          confirmation='suspected', created_by=self.user, **fields)

    def pages(self):
        return [self.client.get(reverse('farm:healthevent_list'), {'ui': look}) for look in ('classic', 'next')]

    def test_every_nationally_listed_disease_says_for_which_fish(self):
        for disease in diseases.CATALOGUE:
            with self.subTest(disease.code):
                self.assertEqual(bool(disease.fish), disease.listing in (diseases.NATIONAL_F, diseases.NATIONAL_G))
        self.assertEqual(diseases.get('isa').listing_label, 'EU-listed, categories C, D and E')

    def test_the_fish_stand_beside_the_listing_and_the_notice_is_still_asked_for(self):
        self.event('francisellosis')
        for page in self.pages():
            self.assertContains(page, 'Norwegian list, category F, listed for cod')
            self.assertContains(page, 'Notify at once')
        for look in ('classic', 'next'):
            form = self.client.get(reverse('farm:healthevent_create'), {'ui': look})
            self.assertContains(form, 'Norwegian list, category F, listed for cod')
            self.assertContains(form, 'by whoever suspects it, not the manager alone')
        self.assertIn(('francisellosis', 'Francisellosis · Norwegian list, category F, listed for cod'),
                      HealthEventForm().fields['diagnosis'].choices)

    def test_another_diagnosis_asks_whether_it_is_a_new_disease_until_the_event_is_closed(self):
        event = self.event('other')
        self.event('ipn')
        for page in self.pages():
            self.assertContains(page, ASKS, count=1)
        self.assertContains(self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk}), ASKS, count=1)
        HealthEvent.objects.filter(pk=event.pk).update(closed_on=self.day(0), outcome='A known one')
        for page in self.pages():
            self.assertNotContains(page, ASKS)
        self.assertNotContains(self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk}), ASKS)
