"""A listed disease found in confidential work still stops the fish of its site (LAW-3), whoever moves them, and its words
name neither the disease, the event nor its day to a person outside the work: in the dialog, in the refusal and in the log."""
import uuid

from django.urls import reverse

from core.testing import NoMidnightInside
from farm.models import HealthEvent, StockOperation

from .test_withdrawal_words_stored import StoredWordsWorld


class ListedDiseaseSealedTests(NoMidnightInside, StoredWordsWorld):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        site = cls.cell_tank.production_department.site
        cls.event = HealthEvent.objects.create(site=site, date=cls.today, kind='vet_visit', diagnosis='isa',
                                               confirmation='suspected')
        cls.event.units.set([cls.cell_tank])
        cls.site = site

    def posted(self, user, **more):
        client = self.client_of(user)
        url = reverse('farm:stock_delivery', args=[self.open_tank.pk])
        first = client.get(url)
        return first, client.post(url, {
            'token': str(uuid.uuid4()), 'batch': str(self.open_batch.pk), 'date': self.today.isoformat(), 'count': '1',
            'measured_weight_kg': '', 'destination': 'Fjord Laks AS', 'destination_site_number': '', 'notes': '',
            'handling_ack': first.context['form'].handling.fingerprint, **more})

    def test_it_is_said_without_the_disease_to_who_may_not_read_it(self):
        self.assertEqual(self.open_tank.production_department.site_id, self.site.pk)
        named = 'Infectious salmon anaemia (ISA) is suspected'
        neutral = f'A listed disease is suspected or confirmed at {self.site.name}.'
        for user, there, away in ((self.outsider, neutral, named), (self.member, named, neutral)):
            with self.subTest(user=user.username):
                first, asked = self.posted(user)
                self.assertEqual(asked.status_code, 422)
                for page in (first, asked):
                    self.assertIn(there, page.content.decode())
                    self.assertNotIn(away, page.content.decode())

    def test_the_log_keeps_both_wordings(self):
        _first, saved = self.posted(self.member, listed_disease_ack='on', mattilsynet_permission='2026/77')
        self.assertEqual(saved.status_code, 302, saved.context and saved.context['form'].errors)
        self.assertTrue(StockOperation.objects.filter(kind='delivery', listed_disease_ack=True).exists())
        outside, inside = self.activity_log(self.outsider), self.activity_log(self.member)
        self.assertIn('Infectious salmon anaemia (ISA) is suspected', inside)
        self.assertNotIn('Infectious salmon anaemia', outside)
        self.assertIn('A listed disease is suspected or confirmed at', outside)
