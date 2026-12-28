"""The Medicines pages say what holds fish treated with a medicine that has no withdrawal for their species (behaviour
catalogue REVIEW-04-05 F1, withdrawal rule 8): an unknown end that holds them for the days of the platform's
setting after the course's last day (180 unless changed) and at least its minimum in degree-days (500; LAW-4), then
frees them. Before, one sentence said they wait "until a
withdrawal is added" and two said "an unknown end" with no limit. Three places, in both looks and the three languages:
a medicine's "Not recorded" cell, the list's notice, and the help of its Withdrawal tab."""
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from farm.models import Medicine

CEILING = {
    'en': 'for the days and at least the degree-days set in Platform settings (180 days and 500 degree-days unless '
          'changed)',
    'nb': 'i det antall dager og minst de døgngradene som er satt i Plattforminnstillinger (180 dager og 500 døgngrader '
          'om det ikke er endret)',
    'tr': 'Platform ayarları’nda belirlenen gün sayısı kadar ve en az oradaki gün-derece kadar (değiştirilmediyse 180 '
          'gün ve 500 gün-derece)',
}


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


class WithdrawalCeilingSaidTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('test.vet', 'test.vet@example.com', 'x'))
        self.medicine = Medicine.objects.create(name='Test florfenicol', kind='antibacterial', administration='in_feed',
                                                active_substance='florfenicol')

    def speak(self, language):
        self.client.post(reverse('core:set_language'), {'language': language, 'next': reverse('farm:medicine_list')})

    def test_the_list_says_the_ceiling_in_its_notice_and_the_cell_of_a_medicine_without_a_withdrawal(self):
        for language, said in CEILING.items():
            with self.subTest(language=language):
                self.speak(language)
                self.assertContains(self.client.get(reverse('farm:medicine_list'), {'ui': 'classic'}), said, count=2)
                props = self.client.get(reverse('farm:medicine_list'), {'ui': 'next'}).context['props']
                self.assertEqual(str(props).count(said), 2)

    def test_the_withdrawal_tabs_help_says_the_ceiling(self):
        for language, said in CEILING.items():
            with self.subTest(language=language):
                self.speak(language)
                self.assertContains(self.client.get(reverse('farm:medicine_edit', args=[self.medicine.pk]),
                                                    {'ui': 'classic'}), said, count=1)
