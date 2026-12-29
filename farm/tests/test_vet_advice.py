"""What the vet advised is read where the fish are (XCK-5): it was in the edit form and on the record's own page only, so whoever
stood at the unit, or searched the list and got a hit on it, did not see it."""
from django.urls import reverse

from ..models import HealthEvent
from .helpers import role
from .test_health import HealthTestCase

ADVICE = 'Stop feeding for two days.\nMove no fish out of the unit <before> the lab has answered. ' + 'Look twice a day. ' * 20


class VetAdviceTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Sees units', 'view_tank'))
        self.event = HealthEvent.objects.create(
            site=self.bergen, date=self.day(1), kind='vet_visit', findings='Pale gills on eleven of twelve. ' * 8,
            recommendations=ADVICE, created_by=self.user)
        self.event.units.add(self.t1)

    def test_the_units_drawer_says_the_findings_and_the_advice_whole(self):
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(drawer, 'Findings: ' + self.event.findings.strip())
        self.assertContains(drawer, 'Recommendations: Stop feeding for two days.<br>Move no fish out of the unit &lt;before&gt; the lab')
        self.assertContains(drawer, 'Look twice a day. ' * 19)

    def test_the_list_says_the_start_of_the_advice_in_both_looks(self):
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = self.client.get(reverse('farm:healthevent_list'), {'ui': look, 'q': 'Stop feeding'})
                self.assertContains(page, 'Recommendations: Stop feeding for two days.')
                self.assertNotContains(page, 'Look twice a day. ' * 12)
