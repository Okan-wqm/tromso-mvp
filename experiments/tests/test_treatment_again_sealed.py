"""Entering a treatment again in its place (`?replaces=`; the owner's suggestions, C5) and a confidential trial's treatment: to whoever
may not read it, its address says nothing and nothing is written over it; its team corrects it."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from farm.health import services
from farm.models import Treatment

from ..models import Member
from . import world


class SealedAgainTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def dialog(self, user):
        client = Client()
        client.force_login(user)
        return client.get(reverse('farm:treatment_record'), {'replaces': str(self.treatment.pk)})

    def test_the_address_of_the_trials_treatment_says_nothing_outside_it(self):
        told = self.dialog(self.outsider)
        self.assertEqual(told.status_code, 200)
        self.assertNotIn('XQZ', world.page_text(told))
        self.assertNotIn('replaces', told.context['form'].initial)
        self.assertContains(self.dialog(self.member), 'XQZ treatment')

    def test_it_is_not_voided_by_a_write_that_names_it(self):
        with sealing.as_viewer(self.outsider), self.assertRaises(ValidationError) as refused:
            services.record_treatment(self.outsider, units=[self.open_tank], method='thermal', reason='sea_lice',
                                      start_date=self.today - timedelta(days=1), end_date=self.today - timedelta(days=1),
                                      replaces=self.treatment, void_reason='Not theirs')
        self.assertIn(str(services.WITHHELD), str(refused.exception))
        self.assertFalse(Treatment.all_objects.get(pk=self.treatment.pk).is_deleted)
