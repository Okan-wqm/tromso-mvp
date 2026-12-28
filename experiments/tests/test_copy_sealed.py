"""A copy of a confidential experiment, opened to everyone by its lead (EXP-5): the copy's page named the source ("Copied from
E-… · its name") and the copy's log showed the source's hypothesis, notes and design word for word to people for whom the
source does not exist."""
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation

from core.models import AuditLog

from .. import design, services
from ..models import Experiment, Member
from . import world

NOT_SHARED = 'It was copied from an experiment that is not shared with you.'


class OpenCopyOfASealedExperimentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        with world.as_person(cls.lead):
            cls.copy = services.copy(cls.lead, cls.experiment, 'A public copy')
            Member.objects.create(experiment=cls.copy, user=cls.lead, role='lead')

    def as_(self, user):
        client = Client()
        client.force_login(user)
        return client

    def rewritten_and_opened(self):
        """The lead writes the copy's own words over the source's, through the form and the design's service, and opens it."""
        client = self.as_(self.lead)
        url = reverse('experiments:experiment_edit', args=[self.copy.pk])
        form = client.get(url).context['form']
        data = {name: '' if form[name].value() is None else getattr(form[name].value(), 'pk', form[name].value())
                for name in form.fields}
        self.assertRedirects(client.post(url, {**data, 'hypothesis': 'Ours', 'notes': 'Ours too',
                                               'version': str(self.copy.version)}),
                             reverse('experiments:experiment_list'), fetch_redirect_response=False)
        with world.as_person(self.lead):
            copy = Experiment.objects.get(pk=self.copy.pk)
            loaded = design.load(copy)
            services.save_design(self.lead, copy, [services.FactorRow('Diet', 'other', '', loaded.factors[0].pk)],
                                 [services.GroupRow('A', 'test', 2, [services.Cell(label='Low')], loaded.groups[0].pk)],
                                 copy.version)
            services.set_audience(self.lead, Experiment.objects.get(pk=self.copy.pk), 'open')

    def test_the_page_leaves_the_source_out_for_who_may_not_read_it(self):
        self.rewritten_and_opened()
        url = reverse('experiments:experiment_detail', args=[self.copy.pk])
        for look in ('classic', 'next'):
            with self.subTest(look=look), translation.override('en'):
                self.assertContains(self.as_(self.lead).get(url, {'ui': look}), 'XQZ diet trial SQZ')
                page = self.as_(self.researcher).get(url, {'ui': look})
                self.assertContains(page, 'A public copy')
                self.assertNotContains(page, 'Copied from')
                self.assertNotContains(page, 'XQZ')

    def test_the_log_tells_none_of_the_sources_words_and_keeps_them_for_who_may_read_it(self):
        self.rewritten_and_opened()
        with translation.override('en'):
            self.assertNotContains(self.as_(self.researcher).get(reverse('core:activity_log')), 'XQZ')

        def read(user):
            with world.as_person(user), translation.override('en'):
                return [{label: (old, new) for label, old, new in entry.shown_changes()}
                        for entry in AuditLog.objects.filter(entity_type='experiment', entity_id=str(self.copy.pk))
                        .order_by('created_at', 'pk')]
        outside, inside = read(self.researcher), read(self.lead)
        created = outside[0]
        for label in ('Copied from', 'Hypothesis', 'Notes', 'Design'):
            self.assertEqual(created[label][1], NOT_SHARED, label)
            self.assertIn('XQZ', inside[0][label][1], label)
        self.assertNotIn('XQZ', str(outside))
        changed = {label: pair for entry in outside[1:] for label, pair in entry.items()}
        self.assertEqual(changed['Hypothesis'], (NOT_SHARED, 'Ours'))
        self.assertEqual(changed['Notes'], (NOT_SHARED, 'Ours too'))
        self.assertEqual(changed['Design'][0], NOT_SHARED)
        self.assertIn('Low', changed['Design'][1])
