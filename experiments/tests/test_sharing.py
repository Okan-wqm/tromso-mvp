"""The Sharing page: what a refusal of the service says on it, and the days of a share on the site's clock."""
from datetime import timedelta

from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format

from core.models import AuditLog
from farm.models import Site
from farm.tests.helpers import role

from .. import sealing, services
from ..models import Experiment, ExperimentShare
from .test_pages import RESEARCHER, person
from .test_start import StartTestCase


class SealingAStartedOneTests(StartTestCase):
    """EXP-4: sealing a started open experiment whose day 0 has passed is for a person who holds Oversee
    (services._may_seal_past). A lead without it met a server error, not the reason."""

    days_ago = 5

    def test_the_reason_is_said_on_the_form_and_nothing_changes(self):
        self.user.groups.add(role('Researcher', *RESEARCHER))
        self.start()
        url = reverse('experiments:experiment_sharing', args=[self.trial.pk])
        for look in ('classic', 'next'):
            for audience in ('sealed', 'private'):
                with self.subTest(look=look, audience=audience), translation.override('en'):
                    response = self.client.post(f'{url}?ui={look}', {'audience': audience})
                    self.assertContains(response, 'Day 0 has passed', status_code=422)
                    self.assertContains(response, 'a person who holds Oversee does it', status_code=422)
        self.assertEqual(Experiment.objects.get(pk=self.trial.pk).audience, 'open')
